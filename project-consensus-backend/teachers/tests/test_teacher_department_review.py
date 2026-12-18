"""Portable departments preserve identities and require exact adopted evidence."""
from copy import deepcopy
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import shutil
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from core.models import CatalogDatabaseIdentity, CatalogSyncRun
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_department_review import compile_department_review, prepare_reviewed_teacher_departments
from teachers.services.teacher_departments import DepartmentSyncError, build_department_plan, load_department_source
from teachers.services.teacher_source import digest
from teachers.tests.test_teacher_sync import SourceMixin


class PortableDepartmentReviewTests(SourceMixin, TestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@polyu.edu.hk", department="Old unit")
        self.source_data = self.source([{"name": "Prof Ada Example", "email": self.teacher.email,
                                        "department": "New unit", "source_url": "https://www.polyu.edu.hk/unit/people/"}])
        self.root = Path(self.directory.name)
        self.record = self.source_data.records[0]
        self.adopt(self.teacher)
        authority = self.root / "proof.json"
        authority.write_text('{"official_unit":"New unit","fixture":true}\n')
        self.review = {"version": 1, "release": "portable-departments-test", "source_commit": "a" * 40,
                       "source_manifest_sha256": self.source_data.manifest_sha256,
                       "authority_files": [{"path": "proof.json", "sha256": hashlib.sha256(authority.read_bytes()).hexdigest()}],
                       "decisions": [{"decision_id": "ada-unit", "source_selectors": [{k: getattr(self.record, k)
                                         for k in ("file", "row", "source_key", "raw_digest", "name", "department")}],
                                      "binding_refs": [{"namespace": self.source_data.namespace,
                                                        "relation_key": self.record.relation_key, "context_digest": self.record.context_digest}],
                                      "expected_name": self.teacher.name, "expected_email": self.teacher.email,
                                      "before_department": "Old unit", "selected_department": "New unit",
                                      "candidate_departments": ["New unit"], "reason": "Exact adopted official context fixture",
                                      "evidence": {"fixture": True}}]}
        self.review_path = self.root / "department-review.json"
        self.write_review()

    def adopt(self, teacher):
        self.binding = TeacherSourceBinding.objects.create(namespace=self.source_data.namespace,
            relation_key=self.record.relation_key, context_digest=self.record.context_digest,
            teacher=teacher, binding_kind="profile")
        TeacherAppointmentEvidence.objects.create(binding=self.binding, source_sha256=self.source_data.manifest_sha256,
            observation_digest=digest(self.record.observation), observation=self.record.observation)

    def write_review(self, review=None):
        self.review_path.write_text(json.dumps(self.review if review is None else review))

    def prepare(self, name="prepared"):
        return prepare_reviewed_teacher_departments(self.root / "manifest.json", self.review_path, self.root / name)

    def test_compiled_manifest_orders_decision_keys_reproducibly(self):
        first = self.prepare()
        path = Path(first["manifest"])
        expected = json.dumps(json.loads(path.read_bytes()), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        self.assertEqual(path.read_bytes(), expected.encode())
        self.assertEqual(path.read_bytes(), Path(self.prepare("second")["manifest"]).read_bytes())

    def test_prepare_has_no_business_writes_and_output_is_private_target_bound(self):
        before = Teacher.objects.values().get(pk=self.teacher.pk)
        source_bytes = (self.root / "manifest.json").read_bytes()
        review_bytes = self.review_path.read_bytes()
        result = self.prepare()
        self.assertTrue(result["target_bound"])
        self.assertFalse(result["database_written"])
        compiled = load_department_source(result["manifest"])
        self.assertEqual(build_department_plan(compiled)["payload"]["counts"]["teacher_updated"], 1)
        self.assertEqual(Teacher.objects.values().get(pk=self.teacher.pk), before)
        self.assertEqual((TeacherSourceBinding.objects.count(), TeacherAppointmentEvidence.objects.count(), CatalogSyncRun.objects.count()), (1, 1, 0))
        self.assertEqual((self.root / "manifest.json").read_bytes(), source_bytes)
        self.assertEqual(self.review_path.read_bytes(), review_bytes)
        self.assertEqual(Path(result["manifest"]).stat().st_mode & 0o777, 0o600)
        self.assertEqual(Path(result["manifest"]).parent.stat().st_mode & 0o777, 0o700)
        with self.assertRaisesRegex(DepartmentSyncError, "already exists"):
            self.prepare()
        with mock.patch.dict(os.environ, {"CATALOG_TARGET_REALM": "different-target"}):
            with self.assertRaisesRegex(DepartmentSyncError, "another database"):
                build_department_plan(compiled)

    def test_moving_portable_package_and_rebuilding_target_uuid_preserves_semantics(self):
        first = self.prepare()
        old_id = str(self.teacher.pk)
        TeacherAppointmentEvidence.objects.all().delete()
        TeacherSourceBinding.objects.all().delete()
        self.teacher.delete()
        replacement = Teacher.objects.create(name="Ada Example", email="ada@polyu.edu.hk", department="Old unit")
        self.adopt(replacement)
        moved = self.root / "moved"
        moved.mkdir()
        for name in ("manifest.json", "teachers.json", "proof.json", "department-review.json"):
            src = self.root / name
            shutil.copytree(src, moved / name) if src.is_dir() else shutil.copyfile(src, moved / name)
        second = prepare_reviewed_teacher_departments(moved / "manifest.json", moved / "department-review.json", moved / "compiled")
        self.assertNotEqual(old_id, str(replacement.pk))
        self.assertEqual(load_department_source(first["manifest"]).decisions[0]["teacher_id"], old_id)
        self.assertEqual(load_department_source(second["manifest"]).decisions[0]["teacher_id"], str(replacement.pk))
        self.assertEqual(second["counts"]["teacher_updated"], 1)

    def test_missing_binding_or_exact_observation_does_not_approve_source(self):
        TeacherAppointmentEvidence.objects.all().delete()
        with self.assertRaisesRegex(DepartmentSyncError, "observation has not been adopted"):
            self.prepare()
        self.binding.delete()
        with self.assertRaisesRegex(DepartmentSyncError, "binding is absent"):
            self.prepare()
        self.assertFalse((self.root / "prepared").exists())

    def test_all_adopted_units_must_be_covered_but_unapproved_context_is_not_added(self):
        raw = json.loads((self.root / "teachers.json").read_text())["teachers"][0]
        second_raw = {**raw, "department": "Additional unit"}
        source = self.source([raw, second_raw])
        review = deepcopy(self.review)
        review["source_manifest_sha256"] = source.manifest_sha256
        # An unapproved source context is not an automatic department candidate.
        self.assertEqual(len(compile_department_review(source, review)["decisions"]), 1)
        record = source.records[1]
        binding = TeacherSourceBinding.objects.create(namespace=source.namespace, relation_key=record.relation_key,
            context_digest=record.context_digest, teacher=self.teacher, binding_kind="profile")
        TeacherAppointmentEvidence.objects.create(binding=binding, source_sha256=source.manifest_sha256,
            observation_digest=digest(record.observation), observation=record.observation)
        with self.assertRaisesRegex(DepartmentSyncError, "every adopted physical source record"):
            compile_department_review(source, review)
        review["decisions"][0]["source_selectors"].append({k: getattr(record, k)
            for k in ("file", "row", "source_key", "raw_digest", "name", "department")})
        review["decisions"][0]["binding_refs"].append({"namespace": source.namespace,
            "relation_key": record.relation_key, "context_digest": record.context_digest})
        review["decisions"][0]["candidate_departments"].append("Additional unit")
        self.assertEqual(len(compile_department_review(source, review)["decisions"]), 1)

    def test_same_key_duplicate_physical_rows_each_require_a_selector(self):
        raw = json.loads((self.root / "teachers.json").read_text())["teachers"][0]
        source = self.source([raw, deepcopy(raw)])
        review = deepcopy(self.review)
        review["source_manifest_sha256"] = source.manifest_sha256
        with self.assertRaisesRegex(DepartmentSyncError, "every adopted physical source record"):
            compile_department_review(source, review)
        record = source.records[1]
        review["decisions"][0]["source_selectors"].append({k: getattr(record, k)
            for k in ("file", "row", "source_key", "raw_digest", "name", "department")})
        self.assertEqual(len(compile_department_review(source, review)["decisions"]), 1)

    def test_stale_selector_uuid_and_repeated_decisions_are_rejected(self):
        for mutation in (lambda r: r["decisions"][0].update(teacher_id=str(self.teacher.pk)),
                         lambda r: r["decisions"][0]["source_selectors"][0].update(raw_digest="stale"),
                         lambda r: r["decisions"].append(deepcopy(r["decisions"][0])),
                         lambda r: r.update(source_manifest_sha256="stale"),
                         lambda r: r["decisions"][0]["binding_refs"][0].update(relation_key="wrong")):
            raw = deepcopy(self.review); mutation(raw)
            with self.subTest(mutation=mutation), self.assertRaises(DepartmentSyncError):
                compile_department_review(self.source_data, raw)

    def test_input_drift_bad_authority_and_symlink_fail_without_publishing(self):
        for field, value in (("name", "Changed person"), ("email", "changed@polyu.edu.hk"), ("department", "Unexpected unit")):
            old = getattr(self.teacher, field)
            Teacher.objects.filter(pk=self.teacher.pk).update(**{field: value})
            with self.subTest(field=field), self.assertRaisesRegex(DepartmentSyncError, "drift"):
                self.prepare()
            Teacher.objects.filter(pk=self.teacher.pk).update(**{field: old})
        original = (self.root / "proof.json").read_bytes()
        (self.root / "proof.json").write_text("corrupt")
        with self.assertRaisesRegex(DepartmentSyncError, "hash differs"):
            self.prepare()
        (self.root / "proof.json").write_bytes(original)
        (self.root / "proof-link.json").symlink_to(self.root / "proof.json")
        raw = deepcopy(self.review);raw["authority_files"][0]["path"] = "proof-link.json";self.write_review(raw)
        with self.assertRaisesRegex(DepartmentSyncError, "symbolic links"):
            self.prepare()
        self.assertFalse((self.root / "prepared").exists())

    def test_department_after_value_can_recompile_as_noop_and_rating_drift_is_not_owned(self):
        Teacher.objects.filter(pk=self.teacher.pk).update(department="New unit", rating_reviews_count=17)
        result = self.prepare()
        self.assertEqual(result["counts"]["teacher_updated"], 0)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.rating_reviews_count, 17)

    def test_compiled_v3_package_can_move_with_original_review_and_evidence_intact(self):
        result = self.prepare()
        original = Path(result["manifest"])
        raw = json.loads(original.read_bytes())
        self.assertEqual(raw["version"], 3)
        self.assertTrue(all(not Path(item["path"]).is_absolute() for item in raw["authority_files"]))
        archived = original.parent / "review.json"
        self.assertEqual(archived.read_bytes(), self.review_path.read_bytes())
        moved = self.root / "moved-compiled"
        shutil.move(str(original.parent), moved)
        compiled = load_department_source(moved / original.name)
        self.assertEqual(build_department_plan(compiled)["payload"]["counts"]["teacher_updated"], 1)
        self.assertTrue(all(Path(item["path"]).is_relative_to(moved.resolve()) for item in compiled.authority_files))

    def test_compiled_decisions_cannot_depart_from_the_byte_preserved_original_review(self):
        result = self.prepare()
        path = Path(result["manifest"])
        raw = json.loads(path.read_bytes())
        for mutate in (
            lambda r: r["decisions"][0].update(evidence={"body_file": "authority/unlisted.html", "body_sha256": "f" * 64}),
            lambda r: r["decisions"][0].update(selected_department="Unapproved unit", candidate_departments=["Unapproved unit"]),
            lambda r: r["decisions"][0].update(reason="Unapproved new rationale"),
            lambda r: r["decisions"][0].update(binding_refs=[{**r["decisions"][0]["binding_refs"][0], "namespace": "other"}]),
        ):
            modified = deepcopy(raw)
            mutate(modified)
            changed = path.parent / "changed-decision.json"
            changed.write_text(json.dumps(modified))
            with self.subTest(mutate=mutate), self.assertRaisesRegex(DepartmentSyncError, "original reviewed decisions"):
                load_department_source(changed)

    def test_v3_requires_identity_and_refuses_unknown_fields_and_malformed_version(self):
        result = self.prepare()
        raw = json.loads(Path(result["manifest"]).read_text())
        for mutate in (lambda r: r.pop("compiled_for_database_identity"), lambda r: r.update(version=True),
                       lambda r: r.update(unapproved=True)):
            changed = deepcopy(raw);mutate(changed)
            path = self.root / "bad-source.json";path.write_text(json.dumps(changed))
            with self.subTest(mutate=mutate), self.assertRaises(DepartmentSyncError):
                load_department_source(path)

    def test_failed_final_validation_publishes_no_package_and_command_reports_readonly(self):
        with mock.patch("teachers.services.teacher_department_review.build_department_plan", side_effect=DepartmentSyncError("injected")):
            with self.assertRaisesRegex(DepartmentSyncError, "injected"):
                self.prepare()
        self.assertFalse((self.root / "prepared").exists())
        self.assertFalse(list(self.root.glob(".department-review-*")))
        stdout = StringIO()
        call_command("prepare_reviewed_teacher_departments", "--source", str(self.root / "manifest.json"),
                     "--review", str(self.review_path), "--output-dir", str(self.root / "command-output"), "--json", stdout=stdout)
        self.assertFalse(json.loads(stdout.getvalue())["database_written"])
