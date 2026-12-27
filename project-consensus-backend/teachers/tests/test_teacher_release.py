import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import StringIO
from pathlib import Path
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import TransactionTestCase

from core.catalog_sync import apply_compensation, compensation_plan, content_hash
from core.models import CatalogDatabaseIdentity, CatalogSyncRun
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_release import (
    SCHEMA, catalog_guard, context, owner_index, owner_key, read_release, write_release,
)
from teachers.services.teacher_release_export import build_release
from teachers.services.teacher_release_sync import sync_release
from teachers.services.teacher_source import TeacherSyncError
from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers, write_teacher_plan
from teachers.tests.test_teacher_sync import SourceMixin


class TeacherReleaseTests(SourceMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        t = self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org", department="Old")
        self.binding = {
            "relation_key": "ada", "context_digest": content_hash("context"),
            "evidence": {"source_name": t.name, "identifiers": {"email": t.email}},
            "observations": [{"department": "New"}],
        }
        self.row = {
            "identity": context(t), "key": owner_key(t), "origin": "directory",
            "before": {"title": "", "department": "Old"}, "after": {"title": "Dr", "department": "New"},
            "bindings": [self.binding],
        }
        self.release = {
            "schema": SCHEMA, "release": "test", "namespace": "school", "teachers": [self.row],
            "owners": owner_index([t], [content_hash(["email", t.email])]),
            "source_inventories": [content_hash("files")],
        }
        self.path = Path(self.directory.name) / "update.json"

    def sync(self, plan=None):
        return sync_release(self.release, content_hash(self.release), reviewed=plan)

    def test_export_real_run_is_portable_and_checks_the_ledger(self):
        teacher = self.teacher
        baseline = {"teachers.Teacher": {str(teacher.pk): Teacher.objects.values().get()}}
        source = self.source([{**context(teacher), "title": "Dr"}])
        run = synchronize_teachers(source, reviewed_plan=build_teacher_plan(source))
        args = (baseline, [run["run_id"]], "rehearsal")
        data = build_release(*args)
        sha = write_release(data, self.path)
        self.assertNotIn(str(teacher.pk), self.path.read_text())
        self.assertEqual(read_release(self.path, sha), (data, sha))
        self.assertEqual(sync_release(data, sha)[0]["payload"]["counts"]["teacher_updated"], 0)
        record = CatalogSyncRun.objects.get()
        invalid = {k: v for k, v in record.plan.items() if k != "fingerprint"}
        invalid["version"] = True
        CatalogSyncRun.objects.update(plan={**invalid, "fingerprint": content_hash(invalid)})
        with self.assertRaisesRegex(TeacherSyncError, "Unverified rehearsal"):
            build_release(*args)
        CatalogSyncRun.objects.update(plan=record.plan)
        record.changes.filter(model_label=Teacher._meta.label_lower).update(after={})
        with self.assertRaisesRegex(TeacherSyncError, "ledger"):
            build_release(*args)

    def _rehearse_refresh(self, **changes):
        other = Teacher.objects.create(name="Other Teacher", email="other@example.org", department="Old")
        first = self.source([context(self.teacher), context(other)])
        synchronize_teachers(first, reviewed_plan=build_teacher_plan(first))
        baseline = {"teachers.Teacher": {str(t["id"]): t for t in Teacher.objects.values()}}
        second = self.source([{**context(self.teacher), **changes}])
        result = synchronize_teachers(second, reviewed_plan=build_teacher_plan(second))
        return baseline, [result["run_id"]], "spring"

    def test_export_refresh_on_existing_binding_only_carries_the_new_observation(self):
        args = self._rehearse_refresh(title="Professor")
        data = build_release(*args)
        row, = data["teachers"]
        entry, = row["bindings"]
        self.assertEqual(row["after"], {"title": "Professor"})
        self.assertTrue(entry["requires_existing"])
        observed, = entry["observations"]
        self.assertEqual(observed["title"], "Professor")
        self.assertNotIn(str(self.teacher.pk), json.dumps(data))
        # Replay the portable package on a target with the first round still in place.
        TeacherAppointmentEvidence.objects.filter(observation__title="Professor").delete()
        Teacher.objects.filter(pk=self.teacher.pk).update(title="")
        sha = write_release(data, self.path)
        plan, _ = sync_release(data, sha)
        counts = plan["payload"]["counts"]
        self.assertEqual((counts["teacher_updated"], counts["bindings_created"], counts["observations_created"]), (1, 0, 1))
        sync_release(data, sha, reviewed=plan)
        self.assertEqual(sync_release(data, sha)[0]["payload"]["counts"]["observations_created"], 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 2)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 3)

    def test_profile_only_refresh_reuses_the_exact_prior_observation(self):
        data = build_release(*self._rehearse_refresh(office="A123"))
        row, = data["teachers"]
        self.assertEqual(row["after"], {"office": "A123"})
        self.assertEqual(len(row["bindings"][0]["observations"]), 1)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 2)
        TeacherAppointmentEvidence.objects.filter(binding__teacher=self.teacher).delete()
        with self.assertRaisesRegex(TeacherSyncError, "Missing required appointment"):
            sync_release(data, content_hash(data))
        TeacherSourceBinding.objects.filter(teacher=self.teacher).update(relation_key="different")
        with self.assertRaisesRegex(TeacherSyncError, "Missing required"):
            sync_release(data, content_hash(data))

    def test_export_refresh_rejects_other_binding_or_observation_drift(self):
        args = self._rehearse_refresh(title="Professor")
        observations = TeacherAppointmentEvidence.objects.exclude(binding__teacher=self.teacher)
        old = observations.get().source_sha256
        observations.update(source_sha256="a" * 64)
        with self.assertRaisesRegex(TeacherSyncError, "evidence"):
            build_release(*args)
        observations.update(source_sha256=old)
        TeacherSourceBinding.objects.exclude(teacher=self.teacher).update(evidence={})
        with self.assertRaisesRegex(TeacherSyncError, "evidence"):
            build_release(*args)

    def test_refresh_mixes_reused_and_new_contexts_without_exporting_unrelated_history(self):
        first = self.source([context(self.teacher)])
        synchronize_teachers(first, reviewed_plan=build_teacher_plan(first))
        baseline = {"teachers.Teacher": {str(self.teacher.pk): Teacher.objects.values().get()}}
        rows = [{**context(self.teacher), "phone": "1234"}, {**context(self.teacher), "role_category": "Joint"}]
        second = self.source(rows)
        run = synchronize_teachers(second, reviewed_plan=build_teacher_plan(second))
        data = build_release(baseline, [run["run_id"]], "mixed")
        row, = data["teachers"]
        self.assertEqual(row["after"], {"phone": "1234"})
        self.assertCountEqual([b.get("requires_existing", False) for b in row["bindings"]], [False, True])
        self.assertEqual(sum(len(b["observations"]) for b in row["bindings"]), 2)

    def _directory_rehearsal(self):
        t = self.teacher
        t.email = ""
        t.save(update_fields=["email"])
        listing = "https://www.polyu.edu.hk/x/people/research-students/"
        creation = CatalogSyncRun.objects.create(
            kind="courses", status="applied", plan={"source": {"sha256": "a" * 64}},
        )
        evidence = {"course_teacher": content_hash([t.name, t.email, t.department])[:16],
                    "source": {**context(t), "kind": "directory", "directory_url": listing, "labels": ["X: Example Ada"]}}
        receipt = creation.changes.create(model_label="teachers.teacher", object_id=str(t.pk),
                                          after=context(t), evidence=evidence)
        baseline = {"teachers.Teacher": {str(t.pk): Teacher.objects.values().get()}}
        proof = {"course_creation_sha256": content_hash(["a" * 64, receipt.after, evidence]),
                 "previous_record_sha256": "b" * 64, "record_sha256": "c" * 64, "detail_sha256": "d" * 64}
        raw = {**context(t), "source_url": listing, "title": "Research Student",
               "profile_url": listing + "ada-example/", "refresh_provenance": proof}
        record, = self.source([raw]).records
        decision = {"teacher_id": str(t.pk), "raw_digest": record.raw_digest, "reason": "Confirmed official page"}
        source = self.source([raw], identity_decisions={record.source_key: decision})
        run = synchronize_teachers(source, reviewed_plan=build_teacher_plan(source))
        return receipt, (baseline, [run["run_id"]], "directory")

    def test_first_personal_page_requires_the_same_directory_creation(self):
        receipt, args = self._directory_rehearsal()
        data = build_release(*args)
        row, = data["teachers"]
        self.assertEqual(row["origin"], "course_directory")
        checksum = write_release(data, self.path)
        self.assertNotIn(str(self.teacher.pk), self.path.read_text())
        TeacherAppointmentEvidence.objects.all().delete()
        TeacherSourceBinding.objects.all().delete()
        Teacher.objects.update(title="", profile_url="")
        plan, _ = sync_release(data, checksum)
        self.assertEqual(plan["payload"]["counts"]["teacher_updated"], 1)
        sync_release(data, checksum, reviewed=plan)
        self.assertEqual(sync_release(data, checksum)[0]["payload"]["counts"]["teacher_updated"], 0)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.email, "")
        self.assertEqual(self.teacher.title, "Research Student")
        receipt.evidence["source"]["labels"] = ["Different label"]
        receipt.save()
        with self.assertRaisesRegex(TeacherSyncError, "receipt changed"):
            sync_release(data, checksum)
        receipt.evidence["source"]["kind"] = "roster"
        receipt.save()
        with self.assertRaisesRegex(TeacherSyncError, "Invalid course directory"):
            sync_release(data, checksum)

    def test_directory_profile_rejects_missing_proof_and_unapproved_fields(self):
        receipt, args = self._directory_rehearsal()
        data = build_release(*args)
        row, = data["teachers"]
        row["after"]["phone"] = "1234"
        row["before"]["phone"] = ""
        with self.assertRaisesRegex(TeacherSyncError, "Invalid course directory profile"):
            write_release(data, self.path)
        data = build_release(*args)
        obs = data["teachers"][0]["bindings"][0]["observations"][0]
        obs["refresh_provenance"].pop("previous_record_sha256")
        with self.assertRaisesRegex(TeacherSyncError, "Incomplete course directory"):
            write_release(data, self.path)
        receipt.delete()
        with self.assertRaisesRegex(TeacherSyncError, "Missing course directory"):
            build_release(*args)

    def test_command_preview_apply_and_repeat(self):
        sha = write_release(self.release, self.path)
        path = self.path.with_name("plan.json")
        args = ["sync_teacher_release", "--source", self.path, "--expected-sha256", sha, "--json"]
        call_command(*args, "--dry-run", "--plan-out", path, stdout=StringIO())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        with self.assertRaises(CommandError):
            call_command(*args, "--dry-run", "--plan-out", path, stdout=StringIO())
        out = StringIO()
        call_command(*args, "--apply", "--apply-plan", path, stdout=out)
        self.assertEqual(json.loads(out.getvalue())["counts"]["fields_updated"], 2)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.title, self.teacher.department), ("Dr", "New"))
        repeat, _ = sync_release(self.release, sha)
        self.assertFalse(sync_release(self.release, sha, reviewed=repeat)[1])
        with self.assertRaisesRegex(TeacherSyncError, "different file"):
            sync_release(self.release, "0" * 64)
        self.assertEqual(CatalogSyncRun.objects.count(), 2)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 1)
        with self.assertRaisesRegex(CommandError, "drift"):
            call_command(*args, "--apply", "--apply-plan", path, stdout=StringIO())

    def test_independent_target_keeps_local_uuid_and_already_applied_values(self):
        target_id = uuid4()
        Teacher.objects.filter(pk=self.teacher.pk).update(id=target_id, title="Dr", office="Local edit")
        plan, _ = self.sync()
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["counts"]["fields_updated"], 1)
        self.assertEqual(plan["payload"]["departments"][0]["teacher_id"], str(target_id))
        self.sync(plan)
        target = Teacher.objects.get()
        self.assertEqual((target.pk, target.title, target.office, target.department),
                         (target_id, "Dr", "Local edit", "New"))
        self.assertEqual(TeacherSourceBinding.objects.get().teacher_id, target_id)

    def test_corruption_or_wrong_checksum_is_rejected(self):
        write_release(self.release, self.path)
        for expected in ("", "0" * 64):
            with self.subTest(expected=expected), self.assertRaisesRegex(TeacherSyncError, "SHA-256"):
                read_release(self.path, expected)
        self.path.write_bytes(self.path.read_bytes().replace(b'"Dr"', b'"Prof"'))
        with self.assertRaisesRegex(TeacherSyncError, "contents changed"):
            read_release(self.path)

    def test_unapproved_and_duplicate_properties_cannot_reach_the_database(self):
        write_release(self.release, self.path)
        with self.assertRaisesRegex(CommandError, "expected-sha256"):
            call_command("sync_teacher_release", "--source", self.path, "--dry-run", stdout=StringIO())
        self.path.write_text('{"schema": "first", "schema": "second"}')
        with self.assertRaisesRegex(TeacherSyncError, "Duplicate JSON property"):
            read_release(self.path)
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_invalid_update_values_and_duplicate_targets(self):
        for field, old, new in [("email", "ada@example.org", "new@example.org"), ("name", "Ada", "Eve"),
                                ("title", "Dr", ""), ("department", "Old", ""), ("title", "", ["Dr"]),
                                ("years_experience", None, True), ("profile_url", "", "invalid")]:
            data = deepcopy(self.release)
            data["teachers"][0]["before"][field] = old
            data["teachers"][0]["after"][field] = new
            with self.subTest(field=field), self.assertRaises(TeacherSyncError):
                write_release(data, self.path)
        self.release["teachers"].append(self.row)
        with self.assertRaisesRegex(TeacherSyncError, "repeated"):
            write_release(self.release, self.path)

    def test_competing_owner_and_duplicate_identity(self):
        plan, _ = self.sync()
        other = Teacher.objects.create(name="Other Example", email=self.teacher.email)
        with self.assertRaisesRegex(TeacherSyncError, "ownership"):
            self.sync(plan)
        Teacher.objects.filter(pk=other.pk).update(**context(self.teacher))
        with self.assertRaisesRegex(TeacherSyncError, "2 matching"):
            self.sync()
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_historical_course_teacher_is_identity_only(self):
        t = self.teacher
        t.email = ""
        t.save()
        self.row.update(identity=context(t), key=owner_key(t), origin="legacy_course", catalog_guard=catalog_guard(t))
        with self.assertRaisesRegex(TeacherSyncError, "identity-only"):
            write_release(self.release, self.path)
        self.row.update(before={}, after={})
        self.release["owners"] = owner_index([t], self.release["owners"])
        plan, _ = self.sync()
        self.assertEqual(plan["payload"]["counts"]["teacher_updated"], 0)
        Teacher.objects.update(office="admin edit")
        with self.assertRaisesRegex(TeacherSyncError, "profile drift"):
            self.sync(plan)
        Teacher.objects.update(office="")
        Teacher.objects.create(name="Example, Ada Marie")
        with self.assertRaisesRegex(TeacherSyncError, "historical name"):
            self.sync(plan)

    def test_source_owned_by_another_teacher(self):
        other = Teacher.objects.create(name="Other")
        TeacherSourceBinding.objects.create(namespace="school", binding_kind="profile", teacher=other,
                                            relation_key="ada", context_digest=self.binding["context_digest"])
        with self.assertRaisesRegex(TeacherSyncError, "Binding ownership"):
            self.sync()

    def test_reviewed_plan_guards_target_payload_and_admin_edits(self):
        plan, _ = self.sync()
        altered = deepcopy(plan)
        altered["payload"]["changes"][0]["after"]["title"] = "Forged"
        with self.assertRaisesRegex(CommandError, "fingerprint"):
            self.sync(altered)
        with patch.dict("os.environ", CATALOG_TARGET_REALM="other"):
            with self.assertRaisesRegex(CommandError, "database_identity"):
                self.sync(plan)
        Teacher.objects.update(title="Admin")
        with self.assertRaisesRegex(TeacherSyncError, "outside this release"):
            self.sync(plan)
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_department_failure_rolls_back_everything_then_retry_and_compensate(self):
        plan, _ = self.sync()

        def fail_second(part, *args):
            if part["kind"] == "teacher_departments":
                raise RuntimeError("department failure")
            return write_teacher_plan(part, *args)

        with patch("teachers.services.teacher_release_sync.write_teacher_plan", side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError, "department failure"):
                self.sync(plan)
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertFalse(TeacherSourceBinding.objects.exists())
        self.assertFalse(TeacherAppointmentEvidence.objects.exists())
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "")
        _, (profile, department) = self.sync(plan)
        apply_compensation(department.pk, compensation_plan(department.pk))
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.title, self.teacher.department), ("Dr", "Old"))
        self.assertEqual(profile.status, "applied")
        with self.assertRaisesRegex(TeacherSyncError, "forward correction"):
            self.sync()

    def test_post_commit_failure_is_reported_and_data_is_committed(self):
        sha = write_release(self.release, self.path)
        path = self.path.with_name("plan.json")
        args = ["sync_teacher_release", "--source", self.path, "--expected-sha256", sha]
        call_command(*args, "--dry-run", "--plan-out", path, stdout=StringIO())
        with patch("teachers.services.teacher_release_sync.invalidate_teacher_directory", side_effect=RuntimeError):
            with self.assertRaisesRegex(CommandError, "committed"):
                call_command(*args, "--apply", "--apply-plan", path, stdout=StringIO())
        self.assertEqual(Teacher.objects.get().department, "New")
        self.assertEqual(CatalogSyncRun.objects.filter(status="applied", postprocess_status="failed").count(), 2)
        with self.assertRaisesRegex(TeacherSyncError, "cache processing"):
            sync_release(self.release, sha)

    def test_concurrent_counter_change_survives_both_writes(self):
        if connections["default"].vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks")
        plan, _ = self.sync()
        started, writes = Event(), []

        def update_counter():
            connection = connections["default"]
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET statement_timeout = '10s'")
                started.set()
                Teacher.objects.filter(pk=self.teacher.pk).update(rating_reviews_count=11)
            finally:
                connection.close()

        def during_write(part, *args):
            if not writes:
                writes.append(pool.submit(update_counter))
                self.assertTrue(started.wait(5))
            return write_teacher_plan(part, *args)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch("teachers.services.teacher_release_sync.write_teacher_plan", side_effect=during_write):
                self.sync(plan)
            writes[0].result(timeout=12)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.rating_reviews_count, self.teacher.department), (11, "New"))
