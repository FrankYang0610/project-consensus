import threading
import uuid
import json
import os
import tempfile
from io import StringIO
from pathlib import Path
from unittest import mock

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import close_old_connections, connection, models, transaction
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.db.models import F
from django.db.models.signals import pre_migrate
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings

from core.catalog_sync import (
    apply_compensation, assert_reviewed_plan, begin_run, catalog_transaction,
    code_version, commit_cache, compensation_plan, ensure_catalog_ready, finalize_run,
    record_change, seal_plan,
)
from core.management.commands.catalog_preflight import course_statistics
from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from courses.models import Course, CourseReview
from teachers.models import Teacher


class CatalogCommandTests(SimpleTestCase):
    def test_invalid_plan_options_fail_before_loading_inputs_or_querying(self):
        source = ("--source", "unused")
        release = (*source, "--expected-sha256", "0" * 64)
        commands = (
            ("sync_teachers", *source),
            ("sync_teacher_departments", *source),
            ("sync_teacher_release", *release),
            ("repair_course_history", *release),
            ("sync_courses", *release, "--term", "20262", "--expected-records", "1"),
            ("compensate_catalog", "--run", "unused"),
        )
        for command in commands:
            with self.subTest(command=command[0]), self.assertRaisesRegex(CommandError, "requires --apply"):
                call_command(*command, "--dry-run", "--apply-plan", "unused", stdout=StringIO())
            counts = ()
            if command[0] == "sync_courses":
                counts = ("--expect-course-created", "0", "--expect-course-updated", "0", "--expect-teacher-created", "0")
            with self.subTest(command=command[0]), self.assertRaisesRegex(CommandError, "requires --apply-plan"):
                call_command(*command, "--apply", *counts, stdout=StringIO())
            with self.subTest(command=command[0]), self.assertRaisesRegex(CommandError, "cannot write"):
                call_command(*command, "--apply", *counts, "--apply-plan", "unused", "--plan-out", "unused", stdout=StringIO())


class LegacyImportTests(TestCase):
    def pending_seed(self, label, name):
        loader = MigrationLoader(connection)
        state = loader.project_state([(label, "0001_initial")])
        migration = loader.disk_migrations[label, name]
        pre_migrate.send(
            sender=apps.get_app_config("core"), using=connection.alias,
            apps=state.apps, plan=[(migration, False)], verbosity=0, interactive=False,
        )

    def test_direct_migrate_rejects_populated_teacher_seed(self):
        Teacher.objects.create(name="Already in use")
        with self.assertRaisesRegex(CommandError, r"teachers\.0002_import_teachers"):
            self.pending_seed("teachers", "0002_import_teachers_from_database")

    def test_direct_migrate_rejects_populated_course_seed(self):
        Course.objects.create(subject_code="TEST1", title="Existing", term_year=2025, term_semester="fall")
        with self.assertRaisesRegex(CommandError, r"courses\.0002_import_courses"):
            self.pending_seed("courses", "0002_import_courses_from_database")

    def test_pending_course_seed_allows_teachers_in_an_empty_course_catalog(self):
        Teacher.objects.create(name="Imported teacher")
        self.pending_seed("courses", "0002_import_courses_from_database")


class CatalogSafetyTests(TransactionTestCase):
    def setUp(self):
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Safety Person", department="Safety Unit", title="Before")
        self.course = Course.objects.create(subject_code="SAFETY1", title="Before", term_year=2024, term_semester="spring")
        self.course.teachers.add(self.teacher)

    def sealed(self, payload=None):
        return seal_plan("test", "default", {"sha256": "fixed"}, payload or {"teacher": str(self.teacher.pk), "before": "Before", "after": "After"})

    def test_plan_integrity_database_and_catalog_drift(self):
        reviewed = self.sealed()
        assert_reviewed_plan(reviewed, self.sealed())
        tampered = dict(reviewed, payload={"after": "Tampered"})
        with self.assertRaisesRegex(CommandError, "fingerprint"):
            assert_reviewed_plan(tampered, reviewed)
        with self.assertRaisesRegex(CommandError, "drift"):
            assert_reviewed_plan(reviewed, self.sealed({"before": "Administrator change"}))
        CatalogDatabaseIdentity.objects.filter(singleton=1).update(identity=uuid.uuid4())
        with self.assertRaisesRegex(CommandError, "database_identity"):
            assert_reviewed_plan(reviewed, self.sealed())

    def test_restored_uuid_same_endpoint_still_requires_distinct_target_realm(self):
        with mock.patch.dict(os.environ, {"CATALOG_TARGET_REALM": "production"}):
            reviewed = self.sealed()
        with mock.patch.dict(os.environ, {"CATALOG_TARGET_REALM": "local-rehearsal"}):
            with self.assertRaisesRegex(CommandError, "database_identity"):
                assert_reviewed_plan(reviewed, self.sealed())
        with override_settings(DEBUG=False), mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(CommandError, "CATALOG_TARGET_REALM"):
                self.sealed()

    def test_code_fingerprint_is_independent_of_checkout_parent(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "tests" / "backend"
            source = root / "core" / "catalog_sync.py"
            source.parent.mkdir(parents=True)
            with mock.patch("core.catalog_sync.__file__", str(source)):
                source.write_text("first")
                first = code_version()
                source.write_text("second")
                self.assertNotEqual(first, code_version())
                tests = root / "core" / "tests"
                tests.mkdir()
                source.write_text("first")
                (tests / "example.py").write_text("excluded")
                self.assertEqual(first, code_version())

    def test_applied_catalog_migration_missing_from_release_blocks_sync_and_preflight(self):
        recorder = MigrationRecorder(connection)
        missing = ("teachers", "0004_other_release")
        recorder.record_applied(*missing)
        self.addCleanup(recorder.record_unapplied, *missing)
        for check in (ensure_catalog_ready, lambda: call_command("catalog_preflight", stdout=StringIO())):
            with self.subTest(check=check), self.assertRaisesRegex(CommandError, "teachers.0004_other_release"):
                check()

    def test_schema_check_rejects_missing_binding_unique_constraint(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL deployment constraint verification")
        from teachers.models import TeacherSourceBinding
        constraint = next(c for c in TeacherSourceBinding._meta.constraints if c.name == "teacher_source_context_unique")
        with connection.schema_editor() as editor:
            editor.remove_constraint(TeacherSourceBinding, constraint)
        try:
            with self.assertRaisesRegex(CommandError, "missing unique"):
                ensure_catalog_ready()
        finally:
            with connection.schema_editor() as editor:
                editor.add_constraint(TeacherSourceBinding, constraint)

    def test_preflight_verifies_single_field_identity_uniqueness(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL deployed-schema verification")
        field = CatalogDatabaseIdentity._meta.get_field("identity")
        unconstrained = models.UUIDField()
        unconstrained.set_attributes_from_name(field.name)
        unconstrained.model = CatalogDatabaseIdentity
        with connection.schema_editor() as editor:
            editor.alter_field(CatalogDatabaseIdentity, field, unconstrained)
        try:
            with self.assertRaisesRegex(CommandError, r"missing unique core_catalogdatabaseidentity\(identity\)"):
                ensure_catalog_ready()
        finally:
            with connection.schema_editor() as editor:
                editor.alter_field(CatalogDatabaseIdentity, unconstrained, field)

    def test_preflight_groups_by_complete_teacher_set_including_empty_sets(self):
        other = Teacher.objects.create(name="Second Teacher")

        def add_course(*teachers):
            course = Course.objects.create(
                subject_code=" safety1 ", title="Other term", term_year=2025, term_semester="fall",
            )
            course.teachers.add(*teachers)
            return str(course.pk)

        pair = [add_course(other, self.teacher), add_course(self.teacher, other)]
        empty = [add_course(), add_course()]
        add_course(other)
        single = [str(self.course.pk), add_course(self.teacher)]
        out = StringIO()
        with self.assertRaisesRegex(CommandError, "preflight failed"):
            call_command("catalog_preflight", stdout=out)
        stats = json.loads(out.getvalue())["statistics"]
        self.assertCountEqual([sorted(ids) for ids in stats["duplicate_course_identities"]],
                              [sorted(pair), sorted(empty), sorted(single)])
        self.assertEqual(stats["course_teacher_links"], 7)
        with self.assertNumQueries(1):
            summary = course_statistics("default")
        self.assertEqual(summary, {key: stats[key] for key in summary})

    def test_preflight_pending_migration_does_not_hide_existing_schema_damage(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL deployed-schema verification")
        from teachers.models import TeacherSourceBinding
        recorder = MigrationRecorder(connection)
        applied = recorder.applied_migrations()
        # This shared protection must also run in the teacher-only release,
        # before the optional course choices migration has been published.
        migrations = [("core", "0003_catalog_database_identity")]
        course_choices = ("courses", "0003_allow_official_level_zero")
        if course_choices in applied:
            migrations.append(course_choices)
        constraint = next(c for c in TeacherSourceBinding._meta.constraints if c.name == "teacher_source_context_unique")
        for migration in migrations:
            with self.subTest(pending_migration=migration):
                self.assertIn(migration, recorder.applied_migrations())
                recorder.record_unapplied(*migration)
                removed = False
                try:
                    intact = StringIO()
                    call_command("catalog_preflight", "--allow-pending", ".".join(migration), "--json", stdout=intact)
                    self.assertTrue(json.loads(intact.getvalue())["passed"])
                    with connection.schema_editor() as editor:
                        editor.remove_constraint(TeacherSourceBinding, constraint)
                    removed = True
                    damaged = StringIO()
                    with self.assertRaises(CommandError):
                        call_command("catalog_preflight", "--allow-pending", ".".join(migration), "--json", stdout=damaged)
                    report = json.loads(damaged.getvalue())
                    self.assertEqual(report["pending_migrations"], [".".join(migration)])
                    self.assertTrue(any("missing unique teachers_teachersourcebinding" in error for error in report["errors"]))
                    self.assertTrue(any("missing unique" in error for error in report["required_applied_schema_errors"]))
                    self.assertFalse(report["passed"])
                finally:
                    if removed:
                        with connection.schema_editor() as editor:
                            editor.add_constraint(TeacherSourceBinding, constraint)
                    recorder.record_applied(*migration)
                ensure_catalog_ready()

    def test_preflight_accepts_interrupted_identity_setup_only_before_first_run(self):

        recorder = MigrationRecorder(connection)
        key = ("core", "0003_catalog_database_identity")
        recorder.record_unapplied(*key)
        CatalogDatabaseIdentity.objects.all().delete()
        try:
            output = StringIO()
            call_command("catalog_preflight", "--allow-pending", ".".join(key), stdout=output)
            self.assertIsNone(json.loads(output.getvalue())["database_identity"])
            self.assertFalse(CatalogDatabaseIdentity.objects.exists())
            CatalogSyncRun.objects.create(kind="teachers", plan={})
            with self.assertRaises(CommandError):
                call_command("catalog_preflight", "--allow-pending", ".".join(key), stdout=StringIO())
        finally:
            recorder.record_applied(*key)
        with self.assertRaisesRegex(CommandError, "Missing catalog database identity"):
            call_command("catalog_preflight", stdout=StringIO())

    def test_verifier_requires_an_applied_department_ledger_for_a_department_change(self):
        from core.management.commands.catalog_verify import snapshot

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "before.json"
            path.write_text(json.dumps(snapshot("default")))
            run = begin_run("teacher_departments", self.sealed())
            Teacher.objects.filter(pk=self.teacher.pk).update(department="New unit")
            record_change(run, "teachers.Teacher", self.teacher.pk,
                          {"department": "Safety Unit"}, {"department": "New unit"}, {})
            finalize_run(run, {"teacher_updated": 1}, postprocess_status="completed")
            args = ["catalog_verify", "--api-base", "http://localhost/api", "--baseline", str(path)]
            with mock.patch("core.management.commands.catalog_verify.urlopen", side_effect=AssertionError("HTTP reached")):
                with self.assertRaisesRegex(CommandError, "SQL reconciliation"):
                    call_command(*args, stdout=StringIO())
                with self.assertRaisesRegex(AssertionError, "HTTP reached"):
                    call_command(*args, "--run", str(run.pk), stdout=StringIO())
                CatalogSyncRun.objects.filter(pk=run.pk).update(kind="teachers")
                with self.assertRaisesRegex(CommandError, "SQL reconciliation"):
                    call_command(*args, "--run", str(run.pk), stdout=StringIO())

    def test_reconciliation_preserves_login_change_detection_without_exporting_credentials(self):
        from core.management.commands.catalog_verify import snapshot

        user = get_user_model().objects.create_user(username="local-login", email="login@example.org", password="private")
        data = snapshot("default")
        pk = str(user.pk)
        self.assertNotIn(user.password, json.dumps(data))
        self.assertNotIn(user.username, json.dumps(data))
        self.assertNotIn(user.email, json.dumps(data))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "protected.json"
            args = ["catalog_verify", "--api-base", "http://localhost/api", "--baseline", str(path)]
            with mock.patch("core.management.commands.catalog_verify.urlopen", side_effect=AssertionError("HTTP reached")):
                for baseline in (data["auth.User"][pk]["password"], user.password):
                    data["auth.User"][pk]["password"] = baseline
                    path.write_text(json.dumps(data))
                    with self.assertRaisesRegex(AssertionError, "HTTP reached"):
                        call_command(*args, stdout=StringIO())
                user.set_unusable_password()
                user.save(update_fields=["password"])
                with self.assertRaisesRegex(CommandError, "SQL reconciliation"):
                    call_command(*args, stdout=StringIO())

    def test_http_verifier_rejects_redirected_responses(self):
        from core.management.commands.catalog_verify import NoRedirect

        with self.assertRaisesRegex(CommandError, "redirect"):
            NoRedirect().redirect_request(None, None, 302, "Found", {}, "https://example.org/")

    def test_http_verifier_requires_nullable_fields_and_exact_sample(self):
        from core.management.commands.catalog_verify import compare_fields, check_sample

        errors = []
        sample = {"id": "1", "profileUrl": None}
        other = {"id": "2"}
        expected = {"1": sample, "2": other}
        compare_fields({"id": "1"}, sample, "teacher detail", errors)
        self.assertIn("profileUrl", errors.pop())
        for rows in ([], [other]):
            fetch = mock.Mock(return_value={"results": rows, "next": None})
            check_sample(fetch, "/teachers/", {"search": "A"}, "id", "1", expected, errors)
            self.assertIn("Missing known sample", errors.pop())

    def test_sql_http_verifier_refuses_unlogged_whitelist_change(self):
        from core.management.commands.catalog_verify import snapshot
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "before.json"
            path.write_text(json.dumps(snapshot("default")))
            run = self.create_change_run()
            Teacher.objects.create(name="Unplanned new person")
            # Teacher-stage insertion and an unlogged biography must both fail.
            self.teacher.biography = "Unlogged corruption"
            self.teacher.save(update_fields=["biography"])
            output = StringIO()
            with mock.patch("core.management.commands.catalog_verify.urlopen", side_effect=AssertionError("verification should block before HTTP")):
                with self.assertRaises(CommandError):
                    call_command("catalog_verify", "--api-base", "http://127.0.0.1:8003/api", "--baseline", str(path), "--run", str(run.pk), "--stage", "teachers", stdout=output)

    def test_created_course_ledger_verifies_real_teacher_set(self):
        from core.management.commands.catalog_verify import ledger_value
        self.assertEqual(ledger_value(self.course, "teachers"), [str(self.teacher.pk)])

    def test_failure_rolls_back_object_and_same_transaction_ledger(self):
        with self.assertRaisesRegex(RuntimeError, "injected"):
            with catalog_transaction():
                run = begin_run("teachers", self.sealed())
                Teacher.objects.filter(pk=self.teacher.pk).update(title="After")
                record_change(run, "teachers.Teacher", self.teacher.pk, {"title": "Before"}, {"title": "After"}, {})
                raise RuntimeError("injected")
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "Before")
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertFalse(CatalogSyncChange.objects.exists())
        with catalog_transaction():
            run = begin_run("teachers", self.sealed())
            Teacher.objects.filter(pk=self.teacher.pk).update(title="After")
            record_change(run, "teachers.Teacher", self.teacher.pk, {"title": "Before"}, {"title": "After"}, {})
            finalize_run(run, {"updated": 1}, postprocess_status="not_required")
        self.assertEqual(CatalogSyncChange.objects.count(), 1)

    def test_cache_failure_is_committed_with_postprocess_failure(self):
        with catalog_transaction():
            run = begin_run("teachers", self.sealed())
            Teacher.objects.filter(pk=self.teacher.pk).update(title="After")
            finalize_run(run, {"updated": 1})
            def failing_cache():
                raise RuntimeError("sensitive details must not be logged")
            commit_cache(run, failing_cache)
        run.refresh_from_db()
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "After")
        self.assertEqual(run.status, "applied")
        self.assertEqual(run.postprocess_status, "failed")
        self.assertEqual(run.postprocess_error, "RuntimeError")

    def create_change_run(self):
        with catalog_transaction():
            run = begin_run("teachers", self.sealed())
            Teacher.objects.filter(pk=self.teacher.pk).update(title="After", office="Sync office")
            record_change(run, "teachers.Teacher", self.teacher.pk, {"title": "Before", "office": ""}, {"title": "After", "office": "Sync office"}, {})
            finalize_run(run, {"updated": 1}, postprocess_status="not_required")
        return run

    def test_compensation_preserves_later_admin_edits_and_ratings(self):
        run = self.create_change_run()
        Teacher.objects.filter(pk=self.teacher.pk).update(office="Admin office", rating_overall=8.5, rating_reviews_count=2)
        reviewed = compensation_plan(run.pk)
        self.assertEqual(reviewed["payload"]["actions"][0]["after"], {"title": "Before"})
        apply_compensation(run.pk, reviewed)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.title, self.teacher.office), ("Before", "Admin office"))
        self.assertEqual((self.teacher.rating_overall, self.teacher.rating_reviews_count), (8.5, 2))
        repeated = compensation_plan(run.pk)
        self.assertEqual(repeated["payload"]["actions"], [])

    def test_compensation_refuses_plan_drift(self):
        run = self.create_change_run()
        reviewed = compensation_plan(run.pk)
        Teacher.objects.filter(pk=self.teacher.pk).update(title="Later")
        with self.assertRaisesRegex(CommandError, "drift"):
            apply_compensation(run.pk, reviewed)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "Later")

    def test_compensation_preview_preserves_reviewed_file_and_is_private(self):
        run = self.create_change_run()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "reviewed.json"
            call_command("compensate_catalog", "--run", str(run.pk), "--dry-run", "--plan-out", str(path), stdout=StringIO())
            reviewed = path.read_bytes()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaisesRegex(CommandError, "never replaced"):
                call_command("compensate_catalog", "--run", str(run.pk), "--dry-run", "--plan-out", str(path), stdout=StringIO())
            self.assertEqual(path.read_bytes(), reviewed)
            self.teacher.refresh_from_db()
            self.assertEqual(self.teacher.title, "After")

    def test_compensation_plan_option_cannot_silently_be_previewed(self):
        run = self.create_change_run()
        with self.assertRaisesRegex(CommandError, "requires --apply"):
            call_command("compensate_catalog", "--run", str(run.pk), "--apply-plan", "unused.json", stdout=StringIO())
        with self.assertRaisesRegex(CommandError, "cannot write"):
            call_command("compensate_catalog", "--run", str(run.pk), "--apply", "--plan-out", "unused.json", stdout=StringIO())

    def test_compensation_does_not_reclaim_later_run_owned_field(self):
        run = self.create_change_run()
        with catalog_transaction():
            later = begin_run("teachers", self.sealed())
            record_change(later, "teachers.Teacher", self.teacher.pk, {"title": "Intermediate"}, {"title": "After"}, {})
            finalize_run(later, {}, postprocess_status="not_required")
        plan = compensation_plan(run.pk)
        self.assertNotIn("title", plan["payload"]["actions"][0]["after"])

    def test_http_pagination_uses_stable_ties_without_changing_filters(self):
        from rest_framework.test import APIClient
        Teacher.objects.bulk_create([Teacher(name="Same Name", department="Tie Unit") for _ in range(105)])
        client = APIClient()
        for ordering in ("name", "-rating_overall", "department"):
            results = []
            for page in (1, 2):
                response = client.get("/api/teachers/", {"q": "Tie Unit", "page_size": 100, "page": page, "ordering": ordering})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["count"], 105)
                results.extend(row["id"] for row in response.data["results"])
            self.assertEqual(len(set(results)), 105)

    def test_preflight_rejects_seed_history_missing_with_data(self):
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM django_migrations WHERE app='teachers' AND name='0002_import_teachers_from_database'")
        try:
            with self.assertRaises(CommandError):
                ensure_catalog_ready()
        finally:
            MigrationRecorder(connection).record_applied("teachers", "0002_import_teachers_from_database")

    def test_postgresql_no_key_lock_allows_new_user_foreign_keys(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL locks and independent connections")
        user = get_user_model().objects.create_user(username="concurrent", password="test-only")
        inserted, errors = threading.Event(), []
        def user_write():
            close_old_connections()
            try:
                with transaction.atomic():
                    CourseReview.objects.bulk_create([CourseReview(course_id=self.course.pk, author_id=user.pk, content="Created during sync", only_text=True, term_year=2024, term_semester="spring")])
                inserted.set()
                Course.objects.filter(pk=self.course.pk).update(rating_reviews_count=F("rating_reviews_count") + 1)
            except Exception as exc:
                errors.append(exc)
            finally:
                close_old_connections()
        with catalog_transaction():
            locked = Course.objects.select_for_update(no_key=True).get(pk=self.course.pk)
            worker = threading.Thread(target=user_write)
            worker.start()
            self.assertTrue(inserted.wait(5), f"User write failed or blocked: {errors}")
            locked.title = "Directory changed"
            locked.save(update_fields=["title"])
        worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.course.refresh_from_db()
        self.assertEqual(self.course.title, "Directory changed")
        self.assertEqual(self.course.rating_reviews_count, 1)
        self.assertEqual(CourseReview.objects.filter(course=self.course).count(), 1)
