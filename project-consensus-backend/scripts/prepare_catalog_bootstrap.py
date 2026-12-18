#!/usr/bin/env python3
"""Create a private catalog-only baseline asset from a verified local restore.

This is a versioned baseline restore, not a correction of legacy 0002 matching.
Only schema, six named catalog/reference tables and their owned sequences are
exported. All other source tables must already be empty. Nothing is deleted.
"""
from __future__ import annotations
from pathlib import Path
import argparse
import os
import tempfile

try:
    from .catalog_bootstrap_common import (
        BOOTSTRAP_KIND, DATA_TABLES, BootstrapError, DockerPostgres,
        assert_catalog_only, assert_catalog_user_fields_empty, check_data_toc, digest, finish_snapshot, identifier,
        inventory, migration_files, private_directory, read_json, relative_file,
        write_json,
    )
except ImportError:
    from catalog_bootstrap_common import (
        BOOTSTRAP_KIND, DATA_TABLES, BootstrapError, DockerPostgres,
        assert_catalog_only, assert_catalog_user_fields_empty, check_data_toc, digest, finish_snapshot, identifier,
        inventory, migration_files, private_directory, read_json, relative_file,
        write_json,
    )


def verified_baseline(contract, database, baseline_database):
    if contract.get('completed') is not True:
        raise BootstrapError('Baseline protection checkpoint is incomplete')
    backups = [item for item in contract.get('backups', []) if item.get('database') == baseline_database]
    receipts = [item for item in contract.get('restore_checks', []) if item.get('database') == baseline_database]
    if len(backups) != 1 or len(receipts) != 1:
        raise BootstrapError('Baseline must identify one actually verified backup/restore')
    receipt = receipts[0]
    if (receipt.get('row_schema_constraint_index_sequence_inventory_equal') is not True
            or receipt.get('source_unchanged') is not True
            or database not in {baseline_database, receipt.get('restore_database')}):
        raise BootstrapError('Source is not the declared verified baseline database')
    return backups[0]['snapshot_inventory']


def prepare(args, *, db=None):
    os.umask(0o077)
    identifier(args.source_database)
    output = Path(args.output).expanduser().absolute()
    if output.exists():
        raise BootstrapError('Output exists; never replace an earlier asset')
    private_directory(output.parent)
    contract_path = Path(args.baseline_contract)
    if digest(contract_path) != args.expected_contract_sha256:
        raise BootstrapError('Baseline contract hash differs')
    expected = verified_baseline(read_json(contract_path), args.source_database, args.baseline_database)
    seed_manifest_path = Path(args.seed_manifest)
    seed = read_json(seed_manifest_path)
    seed_root = Path(args.seed_directory).resolve()
    actual_seed = {str(path.relative_to(seed_root)) for path in seed_root.rglob('*.json')}
    if actual_seed != set(seed['file_sha256']):
        raise BootstrapError('Fixed seed file inventory differs')
    for name, expected_hash in seed['file_sha256'].items():
        if digest(relative_file(seed_root, name)) != expected_hash:
            raise BootstrapError('Fixed seed content hash differs: ' + name)
    with tempfile.TemporaryDirectory(prefix='.catalog-bootstrap-', dir=output.parent) as temporary:
        work = private_directory(temporary)
        db = db or DockerPostgres(args.docker_container, args.username, work)
        current = inventory(db, args.source_database)
        if current != expected:
            raise BootstrapError('Source differs from the verified old baseline')
        tables = assert_catalog_only(current)
        user_fields = assert_catalog_user_fields_empty(db, args.source_database)
        migration_rows = read_json_text(db.read(args.source_database,
            "SELECT json_agg(row_to_json(t) ORDER BY app,name) FROM (SELECT app,name FROM django_migrations) t"))
        code_files = migration_files(args.backend, migration_rows)
        sequences = read_json_text(db.read(args.source_database, """SELECT coalesce(json_agg(row_to_json(t)),'[]'::json) FROM (
SELECT sn.nspname||'.'||s.relname AS sequence,tn.nspname||'.'||t.relname AS owned_table
FROM pg_class s JOIN pg_namespace sn ON sn.oid=s.relnamespace
JOIN pg_depend d ON d.objid=s.oid AND d.deptype IN ('a','i')
JOIN pg_class t ON t.oid=d.refobjid JOIN pg_namespace tn ON tn.oid=t.relnamespace
WHERE s.relkind='S' AND sn.nspname='public' ORDER BY s.relname) t"""))
        data_sequences = sorted(row['sequence'] for row in sequences if row['owned_table'] in DATA_TABLES)
        selected = sorted(DATA_TABLES) + data_sequences
        holder, snapshot = db.snapshot(args.source_database)
        try:
            snapshot_inventory = inventory(db, args.source_database, snapshot)
            if snapshot_inventory != expected:
                raise BootstrapError('Source changed before export')
            shared = ['-U', db.username, '--dbname', args.source_database, '-Fc',
                      '--snapshot=' + snapshot, '--no-owner', '--no-privileges',
                      '--no-security-labels', '--no-comments']
            with (work / 'schema.dump').open('xb') as stream:
                db.run('pg_dump', *shared, '--schema-only', stdout=stream)
            with (work / 'catalog-data.dump').open('xb') as stream:
                db.run('pg_dump', *shared, '--data-only',
                       *['--table=' + name for name in selected], stdout=stream)
        finally:
            finish_snapshot(holder)
        files = {}
        for name in ['schema.dump', 'catalog-data.dump']:
            path = work / name
            with path.open('rb') as stream:
                toc = db.run('pg_restore', '--list', stdin=stream,
                             capture_output=True).stdout.decode()
            if name == 'catalog-data.dump':
                check_data_toc(toc, data_sequences)
            elif any(' TABLE DATA ' in line or ' SEQUENCE SET ' in line or ' ACL ' in line
                     for line in toc.splitlines() if not line.startswith(';')):
                raise BootstrapError('Schema archive unexpectedly contains data or privileges')
            toc_path = work / (name + '.toc.txt')
            toc_path.write_text(toc)
            files[name] = {'sha256': digest(path), 'bytes': path.stat().st_size,
                           'toc': toc_path.name, 'toc_sha256': digest(toc_path)}
        if inventory(db, args.source_database) != expected:
            raise BootstrapError('Source changed while preparing asset')
        manifest = {'version': 1, 'kind': BOOTSTRAP_KIND,
            'purpose': 'Private local empty-database compatibility baseline; production incrementals do not use this entry.',
            'legacy_algorithm_fixed': False, 'official_course_identity_accuracy_claimed': False,
            'source': {'database': args.source_database, 'baseline_database': args.baseline_database,
                       'baseline_contract_sha256': digest(contract_path),
                       'source_unchanged': True, 'pg_version': db.read(args.source_database, 'SHOW server_version')},
            'files': files, 'data_tables': sorted(DATA_TABLES),
            'owned_data_sequences': data_sequences, 'empty_other_tables': sorted(set(tables) - DATA_TABLES),
            'rows': tables, 'inventory': expected, 'migration_files': code_files,
            'catalog_user_fields': user_fields,
            'historical_seed_manifest_sha256': digest(seed_manifest_path), 'historical_seed': seed,
            'contains_user_content': False, 'contains_credentials_or_globals': False,
            'method': 'Shared exported READ ONLY snapshot; schema-only plus explicit catalog/reference data-only archives, without owners/ACL/globals.',
            'restore_verified_by_this_prepare': False}
        write_json(work / 'manifest.json', manifest)
        (work / 'README.txt').write_text('Private catalog baseline asset. It includes Teacher/Course/M2M public directory data and real migration history, with empty schemas for other apps. It contains no account/session/review/forum/vote data or role/global configuration. Keep this asset outside Git. This freezes compatibility identity and known legacy course associations; it does not prove legacy fuzzy matches are official truth. Restore only to an explicitly empty local database with a new realm, then run normal forward Django migrations and freshly compiled teacher sync plans.\n')
        for path in work.iterdir():
            if path.is_file():
                path.chmod(0o600)
        if output.exists():
            raise BootstrapError('Output appeared during export')
        work.rename(output)
    return {'asset': str(output), 'manifest_sha256': digest(output / 'manifest.json'),
            'teachers': tables['public.teachers_teacher'], 'courses': tables['public.courses_course'],
            'course_teacher_relations': tables['public.courses_course_teachers'],
            'source_unchanged': True, 'legacy_algorithm_fixed': False}


def read_json_text(value):
    import json
    return json.loads(value)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--docker-container', required=True)
    parser.add_argument('--username', default='postgres')
    parser.add_argument('--source-database', required=True)
    parser.add_argument('--baseline-database', required=True)
    parser.add_argument('--baseline-contract', required=True, type=Path)
    parser.add_argument('--expected-contract-sha256', required=True)
    parser.add_argument('--seed-directory', required=True, type=Path)
    parser.add_argument('--seed-manifest', required=True, type=Path)
    parser.add_argument('--backend', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    import json
    print(json.dumps(prepare(args), ensure_ascii=False))


if __name__ == '__main__':
    main()
