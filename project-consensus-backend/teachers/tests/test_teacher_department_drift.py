"""A compiled department review must fail closed after evidence-set drift."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time
from unittest import mock

from django.core.management.base import CommandError
from django.db import close_old_connections, connection, transaction
from django.test import TestCase, TransactionTestCase

from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services import teacher_departments
from teachers.services.teacher_department_review import prepare_reviewed_teacher_departments
from teachers.services.teacher_departments import DepartmentSyncError, build_department_plan, load_department_source, synchronize_departments
from teachers.services.teacher_source import digest
from teachers.tests.test_teacher_sync import SourceMixin


class CompiledDepartmentFixture(SourceMixin):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@polyu.edu.hk", department="Old unit")
        self.source_data = self.source([
            {"name": self.teacher.name, "email": self.teacher.email, "department": "New unit"},
            {"name": self.teacher.name, "email": self.teacher.email, "department": "Joint unit"},
        ])
        self.binding, self.observation = self.adopt(self.source_data.records[0])
        self.root = Path(self.directory.name)
        proof = self.root / "proof.json"
        proof.write_text('{"fixture":true}\n')
        self.review = {
            "version": 1, "release": "drift-tests", "source_commit": "a" * 40,
            "source_manifest_sha256": self.source_data.manifest_sha256,
            "authority_files": [{"path": "proof.json", "sha256": hashlib.sha256(proof.read_bytes()).hexdigest()}],
            "decisions": [{
                "decision_id": "ada", "source_selectors": [self.selector(0)],
                "binding_refs": [self.ref(0)], "expected_name": self.teacher.name,
                "expected_email": self.teacher.email, "before_department": "Old unit",
                "selected_department": "New unit", "candidate_departments": ["New unit"],
                "reason": "Exact synthetic adopted context", "evidence": {"fixture": True},
            }],
        }
        self.counter = 0

    def selector(self, index):
        record = self.source_data.records[index]
        return {k: getattr(record, k) for k in ("file", "row", "source_key", "raw_digest", "name", "department")}

    def ref(self, index):
        record = self.source_data.records[index]
        return {"namespace": self.source_data.namespace, "relation_key": record.relation_key, "context_digest": record.context_digest}

    def adopt(self, record):
        binding = TeacherSourceBinding.objects.create(namespace=self.source_data.namespace,
            relation_key=record.relation_key, context_digest=record.context_digest, teacher=self.teacher)
        observation = TeacherAppointmentEvidence.objects.create(binding=binding,
            source_sha256=self.source_data.manifest_sha256,
            observation_digest=digest(record.observation), observation=record.observation)
        return binding, observation

    def prepare(self):
        self.counter += 1
        review_path = self.root / "review-input.json"
        review_path.write_text(json.dumps(self.review))
        result = prepare_reviewed_teacher_departments(self.root / "manifest.json", review_path,
            self.root / f"prepared-{self.counter}")
        return load_department_source(result["manifest"])

    def assert_no_application(self):
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.department, "Old unit")
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertFalse(CatalogSyncChange.objects.exists())


class CompiledDepartmentDriftTests(CompiledDepartmentFixture, TestCase):
    def test_new_adopted_unit_after_compilation_requires_complete_new_review(self):
        compiled = self.prepare()
        plan = build_department_plan(compiled)
        self.adopt(self.source_data.records[1])
        with self.assertRaisesRegex(DepartmentSyncError, "adoption state drift"):
            synchronize_departments(compiled, reviewed_plan=plan)
        self.assert_no_application()
        with self.assertRaisesRegex(DepartmentSyncError, "every adopted physical"):
            self.prepare()
        self.review["decisions"][0]["source_selectors"].append(self.selector(1))
        self.review["decisions"][0]["binding_refs"].append(self.ref(1))
        self.review["decisions"][0]["candidate_departments"].append("Joint unit")
        rebuilt = self.prepare()
        synchronize_departments(rebuilt, reviewed_plan=build_department_plan(rebuilt))
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.department, "New unit")
        self.assertEqual(CatalogSyncChange.objects.count(), 1)

    def test_removed_observation_after_preview_refuses_application(self):
        compiled = self.prepare()
        plan = build_department_plan(compiled)
        self.observation.delete()
        with self.assertRaisesRegex(DepartmentSyncError, "adoption state drift"):
            synchronize_departments(compiled, reviewed_plan=plan)
        self.assert_no_application()

    def test_observation_content_and_source_hash_edits_are_not_silently_accepted(self):
        compiled = self.prepare()
        plan = build_department_plan(compiled)
        for changes in ({"observation": {"tampered": True}}, {"source_sha256": "f" * 64}):
            before = TeacherAppointmentEvidence.objects.filter(pk=self.observation.pk).values().get()
            TeacherAppointmentEvidence.objects.filter(pk=self.observation.pk).update(**changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(DepartmentSyncError, "adoption state drift"):
                synchronize_departments(compiled, reviewed_plan=plan)
            TeacherAppointmentEvidence.objects.filter(pk=self.observation.pk).update(**before)
        self.assert_no_application()

    def test_related_binding_added_in_another_namespace_is_also_drift(self):
        compiled = self.prepare()
        TeacherSourceBinding.objects.create(namespace="other-reviewed-source", relation_key="ada",
            context_digest="e" * 64, teacher=self.teacher)
        with self.assertRaisesRegex(DepartmentSyncError, "adoption state drift"):
            build_department_plan(compiled)
        self.assert_no_application()

    def test_binding_edit_or_reassignment_refuses_before_any_run(self):
        compiled = self.prepare()
        other = Teacher.objects.create(name="Other", email="other@polyu.edu.hk")
        for changes in ({"evidence": {"admin": "changed"}}, {"teacher_id": other.pk}):
            before = TeacherSourceBinding.objects.filter(pk=self.binding.pk).values().get()
            TeacherSourceBinding.objects.filter(pk=self.binding.pk).update(**changes)
            with self.subTest(changes=changes), self.assertRaisesRegex(DepartmentSyncError, "adoption state drift"):
                build_department_plan(compiled)
            TeacherSourceBinding.objects.filter(pk=self.binding.pk).update(**before)
        self.assert_no_application()

    def test_repeat_and_user_aggregate_changes_leave_evidence_contract_valid(self):
        compiled = self.prepare()
        plan = build_department_plan(compiled)
        Teacher.objects.filter(pk=self.teacher.pk).update(rating_reviews_count=19, rating_overall=8.0)
        synchronize_departments(compiled, reviewed_plan=plan)
        repeat = build_department_plan(compiled)
        self.assertEqual(repeat["payload"]["counts"]["teacher_updated"], 0)
        synchronize_departments(compiled, reviewed_plan=repeat)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.rating_reviews_count, self.teacher.rating_overall), (19, 8.0))
        self.assertEqual((TeacherSourceBinding.objects.count(), TeacherAppointmentEvidence.objects.count()), (1, 1))
        self.assertEqual(CatalogSyncChange.objects.count(), 1)

    def test_legacy_v2_new_preview_still_seals_complete_evidence_state(self):
        compiled = self.prepare()
        raw = json.loads(compiled.path.read_bytes())
        raw["version"] = 2
        raw.pop("adoption_state")
        raw.pop("portable_review_sha256")
        raw["authority_files"] = list(compiled.authority_files)
        path = compiled.path.parent / "legacy-v2.json"
        path.write_text(json.dumps(raw))
        legacy = load_department_source(path)
        plan = build_department_plan(legacy)
        self.adopt(self.source_data.records[1])
        with self.assertRaisesRegex(CommandError, "Reviewed plan drift"):
            synchronize_departments(legacy, reviewed_plan=plan)
        self.assert_no_application()

    def test_invalid_compiled_snapshot_is_rejected_by_loader(self):
        compiled = self.prepare()
        raw = json.loads(compiled.path.read_bytes())
        mutations = (
            lambda r: r.pop("adoption_state"),
            lambda r: r["adoption_state"].update(bindings=[]),
            lambda r: r["adoption_state"]["bindings"][0].update(teacher_id="invalid"),
            lambda r: r["adoption_state"]["observations"][0].update(observation={"tampered": True}),
            lambda r: r["adoption_state"]["bindings"].append(deepcopy(r["adoption_state"]["bindings"][0])),
        )
        for mutation in mutations:
            modified = deepcopy(raw)
            mutation(modified)
            path = compiled.path.parent / "malformed.json"
            path.write_text(json.dumps(modified))
            with self.subTest(mutation=mutation), self.assertRaises(DepartmentSyncError):
                load_department_source(path)
        self.assert_no_application()


class CompiledDepartmentConcurrencyTests(CompiledDepartmentFixture, TransactionTestCase):
    def test_new_context_writer_waits_until_the_approved_department_commit(self):
        self.assertEqual(connection.vendor, "postgresql")
        compiled = self.prepare()
        plan = build_department_plan(compiled)
        attempted, completed = Event(), Event()
        writer_pid = []

        def write_context():
            close_old_connections()
            try:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '5s'")
                        cursor.execute("SELECT pg_backend_pid()")
                        writer_pid.append(cursor.fetchone()[0])
                    attempted.set()
                    self.adopt(self.source_data.records[1])
                completed.set()
            finally:
                close_old_connections()

        original = teacher_departments.record_change
        future = None
        with ThreadPoolExecutor(max_workers=1) as pool:
            def inspect_lock(*args, **kwargs):
                nonlocal future
                future = pool.submit(write_context)
                self.assertTrue(attempted.wait(2))
                # Observe a real PostgreSQL lock wait on this transaction,
                # rather than inferring it from a short thread scheduling delay.
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_backend_pid()")
                    our_pid = cursor.fetchone()[0]
                    deadline = time.monotonic() + 2
                    blocked = False
                    while time.monotonic() < deadline:
                        cursor.execute("SELECT pg_blocking_pids(%s)", [writer_pid[0]])
                        if our_pid in cursor.fetchone()[0]:
                            blocked = True
                            break
                        time.sleep(0.01)
                self.assertTrue(blocked, "Evidence writer did not wait on the approved transaction")
                self.assertFalse(completed.is_set(), "New evidence committed inside the reviewed transaction")
                return original(*args, **kwargs)
            with mock.patch("teachers.services.teacher_departments.record_change", side_effect=inspect_lock):
                synchronize_departments(compiled, reviewed_plan=plan)
            future.result(timeout=5)
        self.assertTrue(completed.is_set())
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.department, "New unit")
        with self.assertRaisesRegex(DepartmentSyncError, "adoption state drift"):
            build_department_plan(compiled)
