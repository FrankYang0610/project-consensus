#!/usr/bin/env python3
"""Explicit local empty-database restore of a frozen compatibility catalog.

No drop/clean/fake/history rewrite is performed. Existing production updates
must use normal forward migrate and teacher synchronization, not this entry.
"""
from __future__ import annotations
from pathlib import Path
import argparse
import json
import os
import subprocess

try:
    from .catalog_bootstrap_common import (
        BOOTSTRAP_KIND, DATA_TABLES, CATALOG_USER_DEFAULTS, BootstrapError, DockerPostgres,
        assert_catalog_only, canonical_hash, check_data_toc, digest,
        empty_target_guard, identifier, inventory, migration_files,
        private_directory, read_json, relative_file, write_json,
    )
except ImportError:
    from catalog_bootstrap_common import (
        BOOTSTRAP_KIND, DATA_TABLES, CATALOG_USER_DEFAULTS, BootstrapError, DockerPostgres,
        assert_catalog_only, canonical_hash, check_data_toc, digest,
        empty_target_guard, identifier, inventory, migration_files,
        private_directory, read_json, relative_file, write_json,
    )


def validate_asset(path, expected_sha256, backend):
    path = Path(path).expanduser().absolute()
    manifest_path = relative_file(path, 'manifest.json')
    if digest(manifest_path) != expected_sha256:
        raise BootstrapError('Explicitly approved asset manifest hash differs')
    manifest = read_json(manifest_path)
    if (type(manifest.get('version')) is not int or manifest['version'] != 1
            or manifest.get('kind') != BOOTSTRAP_KIND
            or manifest.get('data_tables') != sorted(DATA_TABLES)
            or manifest.get('contains_user_content') is not False
            or manifest.get('contains_credentials_or_globals') is not False
            or manifest.get('catalog_user_fields') != {
                'expected_empty_values': CATALOG_USER_DEFAULTS,
                'nondefault_rows': {table: 0 for table in CATALOG_USER_DEFAULTS}}
            or set(manifest.get('files', {})) != {'schema.dump', 'catalog-data.dump'}):
        raise BootstrapError('Unsupported catalog-only bootstrap asset')
    assert_catalog_only(manifest['inventory'])
    if {x['name']: x['rows'] for x in manifest['inventory'] if x['kind'] == 'table'} != manifest['rows']:
        raise BootstrapError('Manifest inventory and row-count declarations differ')
    for name, metadata in manifest['files'].items():
        file = relative_file(path, name)
        toc = relative_file(path, metadata['toc'])
        if digest(file) != metadata['sha256'] or file.stat().st_size != metadata['bytes'] or digest(toc) != metadata['toc_sha256']:
            raise BootstrapError('Bootstrap archive or TOC content differs')
    check_data_toc(relative_file(path, manifest['files']['catalog-data.dump']['toc']).read_text(), manifest['owned_data_sequences'])
    actual_files = migration_files(backend, manifest['migration_files'])
    if actual_files != manifest['migration_files']:
        raise BootstrapError('Applied migration files differ from the actual baseline history')
    return manifest


def restore(args, *, db=None):
    os.umask(0o077)
    target = identifier(args.target_database)
    if not args.realm or args.realm.strip() != args.realm or len(args.realm) > 500:
        raise BootstrapError('An explicit independent target realm is required')
    manifest = validate_asset(args.asset, args.expected_manifest_sha256, args.backend)
    if target in {'postgres', 'template0', 'template1', manifest['source']['database'], manifest['source']['baseline_database']}:
        raise BootstrapError('Target cannot be a source or system database')
    receipts = private_directory(args.receipt_directory, new=True)
    db = db or DockerPostgres(args.docker_container, args.username, receipts)
    exists = json.loads(db.read('postgres', "SELECT coalesce(json_agg(json_build_object('name',datname,'template',datistemplate)),'[]'::json) FROM pg_database WHERE datname='" + target + "'"))
    if len(exists) != 1 or exists[0]['template']:
        raise BootstrapError('Create a new empty local target database first')
    before = inventory(db, target)
    if before:
        raise BootstrapError('Bootstrap target is not empty; no existing objects may be overwritten')
    extra = db.read(target, """SELECT count(*) FROM (
SELECT nspname FROM pg_namespace WHERE nspname NOT IN ('pg_catalog','information_schema','public') AND nspname NOT LIKE 'pg_toast%' AND nspname NOT LIKE 'pg_temp_%'
UNION ALL SELECT p.proname FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%'
UNION ALL SELECT extname FROM pg_extension WHERE extname <> 'plpgsql') t""")
    if extra != '0':
        raise BootstrapError('Bootstrap target has nondefault schemas, routines or extensions')
    current_version = db.read(target, 'SHOW server_version')
    if current_version.split('.', 1)[0] != manifest['source']['pg_version'].split('.', 1)[0]:
        raise BootstrapError('PostgreSQL major version differs from the verified baseline asset')
    for name, metadata in manifest['files'].items():
        with relative_file(args.asset, name).open('rb') as stream:
            toc = db.run('pg_restore', '--list', stdin=stream, capture_output=True).stdout
        if toc != relative_file(args.asset, metadata['toc']).read_bytes():
            raise BootstrapError('Actual archive TOC differs from the approved package')
    report = {'version': 1, 'mode': 'apply' if args.apply else 'validate-only',
              'target_database': target, 'realm': args.realm,
              'target_endpoint_realm_sha256': canonical_hash({'container': db.container, 'database': target, 'realm': args.realm}),
              'asset_manifest_sha256': args.expected_manifest_sha256,
              'target_was_empty': True, 'baseline_history_restored_without_fake': False,
              'legacy_matching_algorithm_fixed': False, 'official_course_mapping_accuracy_claimed': False,
              'user_content_in_asset': False, 'production_incremental_update': False}
    if not args.apply:
        report['database_written'] = False
        write_json(receipts / 'receipt.json', report)
        return report
    pieces = [empty_target_guard(target).encode()]
    for name in ['schema.dump', 'catalog-data.dump']:
        with relative_file(args.asset, name).open('rb') as stream:
            sql = db.run('pg_restore', '--no-owner', '--no-privileges', '--file=-',
                         stdin=stream, capture_output=True).stdout
        pieces.append(sql + b'\n')
    try:
        db.run('psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '--single-transaction',
               '-U', db.username, '-d', target, '-f', '-',
               input=b'\n'.join(pieces), capture_output=True)
    except subprocess.CalledProcessError as exc:
        error = receipts / 'restore-error.log'
        error.write_bytes(exc.stderr or b'')
        error.chmod(0o600)
        write_json(receipts / 'failure.json', {'target_database': target,
                   'transaction_failed': True, 'target_still_empty': inventory(db, target) == before})
        raise BootstrapError('Restore transaction failed; inspect private failure receipt') from exc
    after = inventory(db, target)
    if after != manifest['inventory']:
        write_json(receipts / 'inventory-mismatch.json', {'expected': manifest['inventory'], 'actual': after})
        raise BootstrapError('Restored catalog differs from its baseline; preserve target for diagnosis')
    report.update(database_written=True, baseline_history_restored_without_fake=True,
                  all_rows_schema_constraints_indexes_views_sequences_equal=True,
                  rows=manifest['rows'], migration_records=len(manifest['migration_files']),
                  next_step='Run normal forward Django migrate, then freshly compile target-bound teacher A/B/C inputs. Never reuse plans from the source database.')
    write_json(receipts / 'receipt.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--docker-container', required=True)
    parser.add_argument('--username', default='postgres')
    parser.add_argument('--target-database', required=True)
    parser.add_argument('--realm', required=True)
    parser.add_argument('--asset', required=True, type=Path)
    parser.add_argument('--expected-manifest-sha256', required=True)
    parser.add_argument('--backend', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--receipt-directory', required=True, type=Path)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--apply', action='store_true')
    modes.add_argument('--validate-only', action='store_true')
    args = parser.parse_args()
    print(json.dumps(restore(args), ensure_ascii=False))


if __name__ == '__main__':
    main()
