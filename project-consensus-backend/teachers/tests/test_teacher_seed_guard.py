import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

from django.apps import apps
from django.core.management.base import CommandError
from django.db.migrations import Migration, RunPython
from django.db.migrations.state import ProjectState
from django.db.models.signals import pre_migrate
from django.test import SimpleTestCase

from teachers import seed_guard


class TeacherSeedGuardTests(SimpleTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backend = Path(temp.name)
        self.database = self.backend / "database"
        self.roster = self.database / "teachers" / "unit.json"
        self.roster.parent.mkdir(parents=True)
        self.enterContext(patch.object(seed_guard, "DATABASE", self.database))
        self.seed = Migration("0002_import_teachers_from_database", "teachers")
        self.seed.operations = [RunPython(lambda apps, schema_editor: None)]

    def pre_migrate(self, plan):
        config = apps.get_app_config("core")
        pre_migrate.send(sender=config, app_config=config, plan=plan, using="default",
                         apps=ProjectState().apps, verbosity=0, interactive=False)

    def test_block_reviewed_sources_even_when_deployed_as_json_only(self):
        for metadata in [
            {"role_label": "Staff", "dept_abbr": "UNIT", "source_url": "https://example.org"},
            {"audit_status": "reviewed", "people_pages": []},
        ]:
            with self.subTest(metadata=metadata):
                self.roster.write_text(json.dumps({**metadata, "teachers": [{"name": "Ada"}]}))
                with self.assertRaisesRegex(CommandError, "incremental sync"):
                    self.pre_migrate([(self.seed, False)])

    def test_manifest_blocks_forward_seed_only(self):
        (self.database / "teacher-source-manifest.json").write_text("{}")
        with self.assertRaisesRegex(CommandError, "prepare_catalog_initialization"):
            self.pre_migrate([(self.seed, False)])
        self.pre_migrate([])
        self.pre_migrate([(self.seed, True)])
        self.pre_migrate([(Migration("0003_incremental_teacher_sources", "teachers"), False)])
        self.seed.operations = [RunPython(RunPython.noop)]
        self.pre_migrate([(self.seed, False)])

    def test_empty_ci_and_compatible_legacy_rosters(self):
        self.pre_migrate([(self.seed, False)])
        self.roster.write_text('{"teachers": [{"name": "Ada", "dept_name": "Unit"}]}')
        self.pre_migrate([(self.seed, False)])

    def test_malformed_input_cannot_be_silently_skipped(self):
        for raw in ["{", "[]", '{"teachers": {}}', '{"teachers": [null]}']:
            with self.subTest(raw=raw):
                self.roster.write_text(raw)
                with self.assertRaisesRegex(CommandError, "unit.json"):
                    self.pre_migrate([(self.seed, False)])

    def test_reset_stops_before_environment_setup_or_docker(self):
        source = Path(seed_guard.__file__).resolve().parents[1]
        for name in ["teachers/seed_guard.py", "scripts/dev-reset.sh"]:
            destination = self.backend / name
            destination.parent.mkdir()
            shutil.copyfile(source / name, destination)
        (self.database / "teacher-source-manifest.json").write_text("{}")
        # The isolated PATH also prevents the test from reaching the Docker daemon.
        (self.backend / "python3").symlink_to(sys.executable)
        (self.backend / "dirname").symlink_to(shutil.which("dirname"))
        result = subprocess.run(
            ["/bin/bash", str(self.backend / "scripts/dev-reset.sh")],
            env={"PATH": str(self.backend)}, capture_output=True, text=True, timeout=10,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("prepare_catalog_initialization", result.stderr)
        self.assertFalse((self.backend / ".venv").exists())
