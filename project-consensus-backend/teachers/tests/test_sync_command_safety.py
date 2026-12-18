import json
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TransactionTestCase

from core.catalog_sync import apply_compensation, compensation_plan
from core.models import CatalogDatabaseIdentity, CatalogSyncRun
from courses.services.course_stats import COURSE_STATS_CACHE_KEY
from teachers.models import Teacher
from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers
from teachers.services.teachers_stats import TEACHER_STATS_CACHE_KEY, TEACHER_SEARCH_VERSION_KEY
from teachers.tests.test_teacher_departments import DepartmentSourceMixin
from teachers.tests.test_teacher_sync import SourceMixin


class PlanInputTests(SimpleTestCase):
    def test_apply_rejects_null_and_malformed_plans_before_reading_sources(self):
        commands = (
            ("sync_teachers", "--source", "unused"),
            ("sync_teacher_departments", "--source", "unused"),
            ("sync_teacher_identity_supplement", "--package", "unused", "--baseline-run", "unused",
             "--baseline-manifest", "unused"),
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plan.json"
            for plan in (None, [], {}, {"payload": None}, {"payload": {"identity_state": []}},
                         {"payload": {"identity_state": {"invalid-uuid": {}}}}):
                path.write_text(json.dumps(plan))
                for cmd in commands:
                    with self.subTest(command=cmd[0], plan=plan):
                        with self.assertRaisesRegex(CommandError, "Reviewed teacher plan"):
                            call_command(*cmd, "--apply", "--apply-plan", str(path), stdout=StringIO())


class ProfileCommandTests(SourceMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org",
                                              department="Science", title="Original")
        self.fixed_source = self.source([{"name": self.teacher.name, "email": self.teacher.email,
                                          "department": "Science", "title": "Updated"}])

    def test_profile_commit_invalidates_search_without_losing_verification(self):
        sentinel = "test:verification"
        keys = [TEACHER_STATS_CACHE_KEY, TEACHER_SEARCH_VERSION_KEY]
        cache.set_many({**dict.fromkeys(keys, "old"), sentinel: "keep"})
        self.addCleanup(cache.delete_many, [*keys, sentinel])
        synchronize_teachers(self.fixed_source, reviewed_plan=build_teacher_plan(self.fixed_source))
        self.assertEqual(cache.get_many([*keys, sentinel]), {sentinel: "keep"})

    def test_compensation_preserves_other_cache_entries_and_noop_skips_cache(self):
        run_id = synchronize_teachers(self.fixed_source, reviewed_plan=build_teacher_plan(self.fixed_source))["run_id"]
        sentinel = "test:pending-password-reset"
        entries = {sentinel: "session", COURSE_STATS_CACHE_KEY: 11, TEACHER_STATS_CACHE_KEY: 2}
        cache.set_many(entries)
        self.addCleanup(cache.delete_many, list(entries))
        result = apply_compensation(run_id, compensation_plan(run_id))
        self.assertEqual(result.postprocess_status, "completed")
        self.assertEqual(cache.get(sentinel), "session")
        self.assertEqual(cache.get(COURSE_STATS_CACHE_KEY), 11)
        self.assertIsNone(cache.get(TEACHER_STATS_CACHE_KEY))
        cache.set(TEACHER_STATS_CACHE_KEY, 3)
        repeat = apply_compensation(run_id, compensation_plan(run_id))
        self.assertEqual(repeat.postprocess_status, "not_required")
        self.assertEqual(cache.get(TEACHER_STATS_CACHE_KEY), 3)

    def test_failed_cache_reports_committed_profile_and_compensation_as_json(self):
        plan = Path(self.directory.name) / "plan.json"
        plan.write_text(json.dumps(build_teacher_plan(self.fixed_source)))
        output = StringIO()
        with mock.patch.object(cache, "delete_many", side_effect=RuntimeError("cache unavailable")):
            with self.assertRaisesRegex(CommandError, "Database changes committed") as error:
                call_command("sync_teachers", "--source", str(plan.parent / "manifest.json"),
                             "--apply", "--apply-plan", str(plan), "--json", stdout=output)
        report = json.loads(output.getvalue())
        self.assertIn(report["run_id"], str(error.exception))
        self.assertEqual(report["postprocess_status"], "failed")
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "Updated")
        plan.write_text(json.dumps(compensation_plan(report["run_id"])))
        output = StringIO()
        with mock.patch.object(cache, "delete_many", side_effect=RuntimeError("cache unavailable")):
            with self.assertRaisesRegex(CommandError, "Database changes committed"):
                call_command("compensate_catalog", "--run", report["run_id"],
                             "--apply", "--apply-plan", str(plan), "--json", stdout=output)
        compensation = json.loads(output.getvalue())
        self.assertEqual(compensation["postprocess_error"], "RuntimeError")
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "Original")


class DepartmentCommandTests(DepartmentSourceMixin, TransactionTestCase):
    def test_text_output_distinguishes_committed_department_from_cache_failure(self):
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org", department="Original")
        source = self.department_source()
        plan = source.path.parent / "approved.json"
        call_command("sync_teacher_departments", "--source", str(source.path),
                     "--dry-run", "--plan-out", str(plan), stdout=StringIO())
        with mock.patch.object(cache, "delete_many", side_effect=RuntimeError("cache unavailable")):
            with self.assertRaisesRegex(CommandError, "Database changes committed") as error:
                call_command("sync_teacher_departments", "--source", str(source.path),
                             "--apply", "--apply-plan", str(plan), stdout=StringIO())
        run = CatalogSyncRun.objects.get()
        self.assertIn(str(run.pk), str(error.exception))
        self.assertIn("RuntimeError", str(error.exception))
        self.assertEqual((run.status, run.postprocess_status), ("applied", "failed"))
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.department, "Current official department")
