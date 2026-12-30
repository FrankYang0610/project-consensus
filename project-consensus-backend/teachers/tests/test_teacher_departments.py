"""Department-only updates use the same reviewed, transactional catalog path."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
from io import StringIO
import json
from pathlib import Path
import tempfile
from threading import Event
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import TestCase, TransactionTestCase

from core.catalog_sync import (
    apply_compensation, begin_run, catalog_transaction, compensation_plan,
    finalize_run, record_change, seal_plan,
)
from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from courses.models import Course
from teachers.models import Teacher, TeacherSourceBinding
from teachers.services import teacher_sync
from teachers.services.teacher_source import TeacherSyncError
from teachers.services.teacher_departments import (
    DepartmentSyncError, build_department_plan, load_department_source,
    synchronize_departments,
)
from teachers.tests import test_teacher_content_concurrency as content_concurrency


class DepartmentSourceMixin:
    def setUp(self):
        super().setUp()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.source_number = 0

    def department_source(self, teachers=None, **changes):
        teachers = teachers or [self.teacher]
        root = Path(self.directory.name)
        authority = root / "fixed-authority.json"
        if not authority.exists():
            authority.write_text('{"official_evidence":"Synthetic unit-test fixture"}\n')
        decisions = []
        for teacher in teachers:
            binding, _ = TeacherSourceBinding.objects.get_or_create(
                namespace="department-tests", relation_key=f"email:{teacher.email}",
                context_digest=hashlib.sha256(str(teacher.pk).encode()).hexdigest(),
                binding_kind="profile", defaults={"teacher": teacher, "evidence": {"fixture": True}})
            decisions.append({
                "teacher_id": str(teacher.pk), "expected_name": teacher.name,
                "expected_email": teacher.email, "before_department": teacher.department,
                "selected_department": "Current official department",
                "candidate_departments": ["Current official department", "Additional research centre"],
                "reason": "Fixture: explicit current department selected over additional centre",
                "binding_refs": [{"namespace": binding.namespace, "relation_key": binding.relation_key,
                                  "context_digest": binding.context_digest}],
                "evidence": {"source_url": "https://www.polyu.edu.hk/science/people/ada", "fixture": True},
            })
        raw = {"version": 1, "release": "department-unit-tests", "source_commit": "a" * 40,
               "authority_files": [{"path": str(authority.resolve()), "sha256": hashlib.sha256(authority.read_bytes()).hexdigest()}],
               "decisions": decisions}
        raw.update(changes)
        self.source_number += 1
        path = root / f"source-{self.source_number}.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        return load_department_source(path)

    def rewritten(self, source, edit):
        raw = json.loads(source.path.read_text())
        edit(raw)
        self.source_number += 1
        path = Path(self.directory.name) / f"source-{self.source_number}.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        return load_department_source(path)


class TeacherDepartmentTests(DepartmentSourceMixin, TestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org", department="Old department",
                                              title="Preserved title", rating_reviews_count=3, rating_overall=8.5)
        self.course = Course.objects.create(subject_code="DEPT1", title="Protected course", term_year=2024,
                                             term_semester="spring", terms=[{"year": 2024, "semester": "spring"}], curriculum=[{"id": "kept"}])
        self.course.teachers.add(self.teacher)

    def test_shared_writer_rejects_non_department_changes_before_starting_a_run(self):
        plan = build_department_plan(self.department_source())
        for extra in ({"changes": [{"after": {"title": "Unexpected"}}]}, {"bindings": [{}]}, {"observations": [{}]}):
            invalid = {**plan, "payload": {**plan["payload"], **extra}}
            with self.subTest(extra=extra), self.assertRaisesRegex(TeacherSyncError, "department field"):
                teacher_sync.write_teacher_plan(invalid, {}, {}, "default")
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_dry_run_and_only_department_application_preserve_all_other_data(self):
        source = self.department_source()
        before_teacher = Teacher.objects.filter(pk=self.teacher.pk).values().get()
        before_course = Course.objects.filter(pk=self.course.pk).values().get()
        before_bindings = list(TeacherSourceBinding.objects.order_by("pk").values())
        report = synchronize_departments(source)
        self.assertEqual(report["mode"], "dry-run")
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertEqual(Teacher.objects.filter(pk=self.teacher.pk).values().get(), before_teacher)
        synchronize_departments(source, reviewed_plan=report["plan"])
        after_teacher = Teacher.objects.filter(pk=self.teacher.pk).values().get()
        self.assertEqual(after_teacher.pop("department"), "Current official department")
        after_teacher.pop("updated_at"); before_teacher.pop("department"); before_teacher.pop("updated_at")
        self.assertEqual(after_teacher, before_teacher)
        self.assertEqual(Course.objects.filter(pk=self.course.pk).values().get(), before_course)
        self.assertEqual(list(self.course.teachers.values_list("pk", flat=True)), [self.teacher.pk])
        self.assertEqual(list(TeacherSourceBinding.objects.order_by("pk").values()), before_bindings)
        change = CatalogSyncChange.objects.get()
        self.assertEqual((change.before, change.after), ({"department": "Old department"}, {"department": "Current official department"}))

    def test_same_source_replans_to_noop_without_duplicate_change(self):
        source = self.department_source()
        first = build_department_plan(source)
        synchronize_departments(source, reviewed_plan=first)
        with self.assertRaisesRegex(CommandError, "drift"):
            synchronize_departments(source, reviewed_plan=first)
        next_plan = build_department_plan(source)
        self.assertEqual(next_plan["payload"]["counts"]["teacher_updated"], 0)
        synchronize_departments(source, reviewed_plan=next_plan)
        self.assertEqual(CatalogSyncChange.objects.count(), 1)

    def test_explicit_personal_department_can_select_outside_roster_candidates(self):
        original = self.department_source()
        source = self.rewritten(original, lambda raw: raw["decisions"][0].update(
            selected_department="Verified personal-page department",
            evidence={"explicit_selected_department": "Verified personal-page department", "source_url": "https://www.polyu.edu.hk/cee/people/ada"}))
        self.assertEqual(build_department_plan(source)["payload"]["changes"][0]["after"], {"department": "Verified personal-page department"})

    def test_invalid_source_and_selection_are_rejected(self):
        source = self.department_source()
        edits = [
            lambda raw: raw.update(version=True),
            lambda raw: raw["decisions"].append(deepcopy(raw["decisions"][0])),
            lambda raw: raw["decisions"][0].update(selected_department=""),
            lambda raw: raw["decisions"][0].update(selected_department="x" * 201),
            lambda raw: raw["decisions"][0].update(selected_department="Unreviewed other department"),
            lambda raw: raw["decisions"][0].update(name="Forbidden identity write"),
            lambda raw: raw["decisions"][0].update(binding_refs=[]),
            lambda raw: raw["decisions"][0].update(evidence={}),
            lambda raw: raw["authority_files"][0].update(path="relative-evidence.json"),
        ]
        for edit in edits:
            with self.subTest(edit=edit), self.assertRaises(DepartmentSyncError):
                self.rewritten(source, edit)

    def test_authority_and_source_mutation_after_loading_are_rejected(self):
        source = self.department_source()
        authority = Path(source.authority_files[0]["path"])
        original = authority.read_bytes()
        authority.write_bytes(b"corrupt")
        with self.assertRaisesRegex(DepartmentSyncError, "authority hash"):
            build_department_plan(source)
        authority.write_bytes(original)
        source.path.write_bytes(source.path.read_bytes() + b" ")
        with self.assertRaisesRegex(DepartmentSyncError, "changed after loading"):
            build_department_plan(source)

    def test_missing_uuid_wrong_binding_and_core_drift_are_rejected(self):
        source = self.department_source()
        wrong = self.rewritten(source, lambda raw: raw["decisions"][0].update(teacher_id="00000000-0000-0000-0000-000000000001"))
        with self.assertRaisesRegex(DepartmentSyncError, "do not exist"):
            build_department_plan(wrong)
        wrong = self.rewritten(source, lambda raw: raw["decisions"][0]["binding_refs"][0].update(relation_key="wrong-binding"))
        with self.assertRaisesRegex(DepartmentSyncError, "binding differs"):
            build_department_plan(wrong)
        for field, new, old in (("name", "Administrator name", self.teacher.name), ("email", "changed@example.org", self.teacher.email), ("department", "Administrator department", self.teacher.department)):
            with self.subTest(field=field):
                Teacher.objects.filter(pk=self.teacher.pk).update(**{field: new})
                with self.assertRaisesRegex(DepartmentSyncError, "drift"):
                    build_department_plan(source)
                Teacher.objects.filter(pk=self.teacher.pk).update(**{field: old})

    def test_rating_change_does_not_invalidate_plan_or_get_overwritten(self):
        source = self.department_source()
        plan = build_department_plan(source)
        Teacher.objects.filter(pk=self.teacher.pk).update(rating_reviews_count=17, rating_overall=9.0)
        synchronize_departments(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.rating_reviews_count, self.teacher.rating_overall), (17, 9.0))

    def test_failed_change_ledger_rolls_back_and_allows_safe_retry(self):
        other = Teacher.objects.create(name="Grace Example", email="grace@example.org", department="Other old department")
        source = self.department_source([self.teacher, other])
        plan = build_department_plan(source)
        original = teacher_sync.record_change
        completed = []

        def fail_second_change(*args, **kwargs):
            if completed:
                raise RuntimeError("injected ledger failure")
            completed.append(True)
            return original(*args, **kwargs)

        with mock.patch("teachers.services.teacher_sync.record_change", side_effect=fail_second_change):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                synchronize_departments(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.department, "Old department")
        other.refresh_from_db()
        self.assertEqual(other.department, "Other old department")
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertFalse(CatalogSyncChange.objects.exists())
        synchronize_departments(source, reviewed_plan=plan)
        self.assertEqual(CatalogSyncChange.objects.count(), 2)

    def test_department_compensation_is_conditional_and_profile_boundary_stays_protected(self):
        source = self.department_source()
        result = synchronize_departments(source, reviewed_plan=build_department_plan(source))
        plan = compensation_plan(result["run_id"])
        self.assertEqual(plan["payload"]["actions"][0]["after"], {"department": "Old department"})
        apply_compensation(result["run_id"], plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.department, "Old department")
        self.assertEqual(compensation_plan(result["run_id"])["payload"]["actions"], [])
        with catalog_transaction():
            run = begin_run("teachers", seal_plan("teachers", "default", {}, {}))
            record_change(run, "teachers.Teacher", str(self.teacher.pk), {"department": "Old department"}, {"department": "Other"}, {})
            finalize_run(run, {}, postprocess_status="not_required")
        protected = compensation_plan(run.pk)
        self.assertEqual(protected["payload"]["actions"], [])
        self.assertEqual(protected["payload"]["deferred"][0]["field"], "department")

    def test_compensation_retains_administrator_and_later_run_owned_departments(self):
        source = self.department_source()
        first = synchronize_departments(source, reviewed_plan=build_department_plan(source))
        Teacher.objects.filter(pk=self.teacher.pk).update(department="Administrator department")
        self.assertEqual(compensation_plan(first["run_id"])["payload"]["actions"], [])
        Teacher.objects.filter(pk=self.teacher.pk).update(department="Current official department")
        with catalog_transaction():
            run = begin_run("teacher_departments", seal_plan("teacher_departments", "default", {}, {}))
            record_change(run, "teachers.Teacher", str(self.teacher.pk), {"department": "Intermediate"}, {"department": "Current official department"}, {})
            finalize_run(run, {}, postprocess_status="not_required")
        self.assertEqual(compensation_plan(first["run_id"])["payload"]["actions"], [])

    def test_department_ledger_cannot_compensate_other_fields(self):
        with catalog_transaction():
            run = begin_run("teacher_departments", seal_plan("teacher_departments", "default", {}, {}))
            record_change(run, "teachers.Teacher", str(self.teacher.pk), {"department": "Old", "name": "Old"}, {"department": "New", "name": "New"}, {})
            finalize_run(run, {}, postprocess_status="not_required")
        with self.assertRaisesRegex(CommandError, "Invalid department-only"):
            compensation_plan(run.pk)

    def test_command_plan_is_private_never_overwrites_and_invalid_apply_options_fail(self):
        source = self.department_source()
        path = Path(self.directory.name) / "reviewed-plan.json"
        call_command("sync_teacher_departments", "--source", str(source.path), "--plan-out", str(path), "--json", stdout=StringIO())
        original = path.read_bytes()
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(CommandError):
            call_command("sync_teacher_departments", "--source", str(source.path), "--plan-out", str(path), stdout=StringIO())
        self.assertEqual(path.read_bytes(), original)
        with self.assertRaisesRegex(CommandError, "requires --apply"):
            call_command("sync_teacher_departments", "--source", str(source.path), "--apply-plan", str(path), stdout=StringIO())
        with self.assertRaisesRegex(CommandError, "requires --apply-plan"):
            call_command("sync_teacher_departments", "--source", str(source.path), "--apply", stdout=StringIO())


class TeacherDepartmentTransactionTests(DepartmentSourceMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org", department="Old department", rating_reviews_count=3)

    def test_cache_failure_reports_committed_department(self):
        source = self.department_source()
        with mock.patch("teachers.services.teachers_stats.cache.delete_many", side_effect=RuntimeError("cache unavailable")):
            result = synchronize_departments(source, reviewed_plan=build_department_plan(source))
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.department, "Current official department")
        self.assertEqual((result["postprocess_status"], result["postprocess_error"]), ("failed", "RuntimeError"))
        self.assertEqual(CatalogSyncRun.objects.get(pk=result["run_id"]).status, "applied")

    def test_postgresql_concurrent_rating_update_survives(self):
        if connections["default"].vendor != "postgresql":
            self.skipTest("Requires actual PostgreSQL row locking")
        source = self.department_source()
        plan = build_department_plan(source)
        started = Event()
        original = teacher_sync.record_change
        futures = []

        def update_rating():
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SET statement_timeout = '10s'")
                started.set()
                Teacher.objects.filter(pk=self.teacher.pk).update(rating_reviews_count=17, rating_overall=9.0)
            finally:
                connections["default"].close()

        with ThreadPoolExecutor(max_workers=1) as executor:
            def during_change(*args, **kwargs):
                if not futures:
                    futures.append(executor.submit(update_rating))
                    self.assertTrue(started.wait(timeout=5))
                return original(*args, **kwargs)
            with mock.patch("teachers.services.teacher_sync.record_change", side_effect=during_change):
                synchronize_departments(source, reviewed_plan=plan)
            futures[0].result(timeout=12)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.department, self.teacher.rating_reviews_count, self.teacher.rating_overall), ("Current official department", 17, 9.0))


class TeacherDepartmentContentConcurrencyTests(DepartmentSourceMixin, content_concurrency.TeacherContentConcurrencyTests):
    def test_actual_review_vote_and_aggregate_services_survive_teacher_sync(self):
        source = self.department_source()
        plan = build_department_plan(source)
        self.perform_with_concurrent_web_writes(lambda: synchronize_departments(source, reviewed_plan=plan),
            "teachers.services.teacher_sync.record_change", teacher_sync.record_change)
        self.assertEqual(self.teacher.department, "Current official department")

    def test_actual_review_vote_and_aggregate_services_survive_teacher_compensation(self):
        source = self.department_source()
        result = synchronize_departments(source, reviewed_plan=build_department_plan(source))
        plan = compensation_plan(result["run_id"])
        from core import catalog_sync
        self.perform_with_concurrent_web_writes(lambda: apply_compensation(result["run_id"], plan),
            "core.catalog_sync.record_change", catalog_sync.record_change)
        self.assertEqual(self.teacher.department, "Science")
