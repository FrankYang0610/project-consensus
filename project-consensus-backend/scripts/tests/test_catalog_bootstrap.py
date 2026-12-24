from pathlib import Path
from types import SimpleNamespace
import json
import subprocess
import tempfile
import unittest
from unittest import mock

from scripts import catalog_bootstrap_common as common
from scripts import prepare_catalog_bootstrap as prepare
from scripts import restore_catalog_bootstrap as restore


class BootstrapGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.asset = self.root / 'asset'
        self.asset.mkdir()
        self.toc = ''.join(f'{i}; 0 {100+i} TABLE DATA {name.replace(".", " ")} postgres\n'
                           for i, name in enumerate(sorted(common.DATA_TABLES), 1))
        self.inventory = [{'kind': 'table', 'name': name, 'rows': 1, 'md5_multiset': 'x'}
                          for name in sorted(common.DATA_TABLES)]
        self.files = {}
        for name in ['schema.dump', 'catalog-data.dump']:
            path = self.asset / name
            path.write_bytes(b'unit-archive-' + name.encode())
            toc = self.asset / (name + '.toc.txt')
            toc.write_text(self.toc if name == 'catalog-data.dump' else '; schema-only\n')
            self.files[name] = {'sha256': common.digest(path), 'bytes': path.stat().st_size,
                               'toc': toc.name, 'toc_sha256': common.digest(toc)}
        self.manifest = {'version': 1, 'kind': common.BOOTSTRAP_KIND,
            'data_tables': sorted(common.DATA_TABLES), 'contains_user_content': False,
            'contains_credentials_or_globals': False, 'files': self.files,
            'catalog_user_fields': {
                'expected_empty_values': common.CATALOG_USER_DEFAULTS,
                'nondefault_rows': {table: 0 for table in common.CATALOG_USER_DEFAULTS}},
            'inventory': self.inventory, 'rows': {x['name']: x['rows'] for x in self.inventory},
            'owned_data_sequences': [], 'migration_files': [],
            'source': {'database': 'verified_source', 'baseline_database': 'appdb', 'pg_version': '17.6'}}
        self.save_manifest()
        self.db = mock.Mock(container='dj_db17', username='postgres')
        self.db.read.side_effect = lambda db, sql: json.dumps([{'name': 'completion_unit', 'template': False}]) if db == 'postgres' else '17.6' if sql.startswith('SHOW') else '0'
        self.db.run.side_effect = lambda program, *args, **kwargs: subprocess.CompletedProcess([], 0, stdout=(self.toc if kwargs.get('stdin') and kwargs['stdin'].name.endswith('catalog-data.dump') else '; schema-only\n').encode() if '--list' in args else b'-- unit SQL\n')
        self.args = SimpleNamespace(asset=self.asset, expected_manifest_sha256=common.digest(self.asset/'manifest.json'),
            backend=self.root, target_database='completion_unit', realm='unit-independent',
            receipt_directory=self.root/'receipt', docker_container='dj_db17', username='postgres', apply=False)

    def save_manifest(self):
        common.write_json(self.asset / 'manifest.json', self.manifest)

    def test_catalog_only_rejects_user_content(self):
        with self.assertRaisesRegex(common.BootstrapError, 'user'):
            common.assert_catalog_only(self.inventory + [{'kind': 'table', 'name': 'public.auth_user', 'rows': 1}])

    def test_catalog_user_fields_reject_nonempty_metrics_without_clearing(self):
        db = mock.Mock()
        db.read.return_value = json.dumps({table: 0 for table in common.CATALOG_USER_DEFAULTS})
        self.assertEqual(common.assert_catalog_user_fields_empty(db, 'source')['nondefault_rows'],
                         {table: 0 for table in common.CATALOG_USER_DEFAULTS})
        db.read.return_value = json.dumps({'public.teachers_teacher': 0, 'public.courses_course': 1})
        with self.assertRaisesRegex(common.BootstrapError, 'user-derived'):
            common.assert_catalog_user_fields_empty(db, 'source')
        self.assertNotIn('UPDATE', db.read.call_args.args[1])
        self.assertNotIn('DELETE', db.read.call_args.args[1])

    def test_old_baseline_rejects_modern_sync_history(self):
        with self.assertRaisesRegex(common.BootstrapError, 'old baseline'):
            common.assert_catalog_only(self.inventory + [{'kind': 'table', 'name': 'public.core_catalogsyncrun', 'rows': 0}])

    def test_verified_source_must_be_the_recorded_restore(self):
        contract = {'completed': True, 'backups': [{'database': 'appdb', 'snapshot_inventory': self.inventory}],
                    'restore_checks': [{'database': 'appdb', 'restore_database': 'verified_source',
                        'row_schema_constraint_index_sequence_inventory_equal': True, 'source_unchanged': True}]}
        self.assertEqual(prepare.verified_baseline(contract, 'verified_source', 'appdb'), self.inventory)
        with self.assertRaises(common.BootstrapError):
            prepare.verified_baseline(contract, 'other_source', 'appdb')

    def test_relative_file_rejects_escape_and_symlink(self):
        with self.assertRaises(common.BootstrapError):
            common.relative_file(self.asset, '../manifest.json')
        (self.asset / 'link').symlink_to(self.asset / 'manifest.json')
        with self.assertRaises(common.BootstrapError):
            common.relative_file(self.asset, 'link')

    def test_data_toc_rejects_account_data_and_missing_catalog_table(self):
        with self.assertRaises(common.BootstrapError):
            common.check_data_toc(self.toc + '99; 0 100 TABLE DATA public auth_user postgres\n', [])
        with self.assertRaises(common.BootstrapError):
            common.check_data_toc('\n'.join(self.toc.splitlines()[1:]), [])

    def test_data_toc_rejects_unapproved_sequence_and_executable_object(self):
        for line in ['99; 0 100 SEQUENCE SET public auth_user_id_seq postgres\n',
                     '99; 0 100 FUNCTION public arbitrary() postgres\n']:
            with self.assertRaises(common.BootstrapError):
                common.check_data_toc(self.toc + line, [])

    def test_explicit_manifest_hash_and_archive_hash_are_required(self):
        with self.assertRaises(common.BootstrapError):
            restore.validate_asset(self.asset, '0'*64, self.root)
        (self.asset / 'schema.dump').write_bytes(b'tampered')
        with self.assertRaises(common.BootstrapError):
            restore.validate_asset(self.asset, self.args.expected_manifest_sha256, self.root)

    def test_migration_hash_drift_rejected(self):
        with mock.patch.object(restore, 'migration_files', return_value=[{'different': True}]):
            with self.assertRaisesRegex(common.BootstrapError, 'migration'):
                restore.validate_asset(self.asset, self.args.expected_manifest_sha256, self.root)

    def test_source_target_reuse_rejected_before_database_access(self):
        self.args.target_database = 'verified_source'
        with self.assertRaises(common.BootstrapError):
            restore.restore(self.args, db=self.db)
        self.db.read.assert_not_called()

    def test_nonempty_target_refused_without_restore(self):
        with mock.patch.object(restore, 'inventory', return_value=self.inventory):
            with self.assertRaisesRegex(common.BootstrapError, 'not empty'):
                restore.restore(self.args, db=self.db)
        self.db.run.assert_not_called()

    def test_validation_does_not_execute_sql_writes(self):
        with mock.patch.object(restore, 'inventory', return_value=[]):
            result = restore.restore(self.args, db=self.db)
        self.assertFalse(result['database_written'])
        self.assertFalse(result['baseline_history_restored_without_fake'])
        self.assertIn('target_endpoint_realm_sha256', result)
        self.assertNotIn('target_identity', result)
        self.assertTrue(all(call.args[0] == 'pg_restore' for call in self.db.run.call_args_list))

    def test_apply_verifies_exact_inventory_and_one_transaction(self):
        self.args.apply = True
        with mock.patch.object(restore, 'inventory', side_effect=[[], self.inventory]):
            result = restore.restore(self.args, db=self.db)
        self.assertTrue(result['all_rows_schema_constraints_indexes_views_sequences_equal'])
        self.assertTrue(result['baseline_history_restored_without_fake'])
        self.assertIn('target_endpoint_realm_sha256', result)
        self.assertNotIn('target_identity', result)
        psql = [call for call in self.db.run.call_args_list if call.args[0] == 'psql']
        self.assertEqual(len(psql), 1)
        self.assertIn('--single-transaction', psql[0].args)
        self.assertIn(b'Bootstrap target is not empty', psql[0].kwargs['input'])

    def test_restore_failure_records_rollback_and_never_claims_success(self):
        self.args.apply = True
        original = self.db.run.side_effect
        def failing(program, *args, **kwargs):
            if program == 'psql':
                raise subprocess.CalledProcessError(1, ['psql'], stderr=b'injected restore failure')
            return original(program, *args, **kwargs)
        self.db.run.side_effect = failing
        with mock.patch.object(restore, 'inventory', side_effect=[[], []]):
            with self.assertRaisesRegex(common.BootstrapError, 'transaction failed'):
                restore.restore(self.args, db=self.db)
        receipt = common.read_json(self.root / 'receipt/failure.json')
        self.assertTrue(receipt['target_still_empty'])
        self.assertFalse((self.root/'receipt/receipt.json').exists())

    def test_private_output_cannot_replace_existing_directory(self):
        with self.assertRaises(FileExistsError):
            common.private_directory(self.asset, new=True)

    def test_empty_target_guard_has_no_drop_or_fake(self):
        guard = common.empty_target_guard('completion_unit')
        self.assertIn('pg_try_advisory_xact_lock', guard)
        self.assertNotIn('DROP ', guard)
        self.assertNotIn('django_migrations', guard)


if __name__ == '__main__':
    unittest.main()
