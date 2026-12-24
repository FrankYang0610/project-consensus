"""A real profile chain plus B/C ledgers must produce a zero-write repeat pack."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.db import connections, transaction
from django.test import TestCase, TransactionTestCase

from core.catalog_sync import begin_run, content_hash, finalize_run, record_change, seal_plan
from core.models import CatalogDatabaseIdentity, CatalogSyncRun
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services import teacher_review_rebase
from teachers.services.teacher_departments import load_department_source, synchronize_departments
from teachers.services.teacher_identity_supplement import validate_applied_teacher_run
from teachers.services.teacher_review import prepare_reviewed_teacher_source
from teachers.services.teacher_review_rebase import rebase_teacher_departments, rebase_teacher_review
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, digest, load_teacher_source
from teachers.services.teacher_sync import _teacher_identifiers, build_teacher_plan, synchronize_teachers
from teachers.services.teacher_sync_contracts import PROFILE_RELEASE_F914, PROFILE_RELEASE_D79
from teachers.tests.test_teacher_sync import SourceMixin
from teachers.tests.test_teacher_review import StableBindingReviewFixtureMixin


# Historical format: five non-empty before_value guards and the original
# profile URL as an identity key. All values are synthetic.
OLD_PROFILE_URL = "https://www.polyu.edu.hk/bre/People/Academic-Staff/Dr-Mira-Sample"
LEGACY_BEFORE_PROFILE = {
    "context": {
        "name": "Prof. Mira SAMPLE",
        "email": "mira.sample@example.org",
        "department": "Department of Architecture",
    },
    "target_identifiers": {
        "email": "mira.sample@example.org",
        "orcid": "0000-0000-0000-0001",
        "scopus": "12345678901",
        "profile_url": OLD_PROFILE_URL,
    },
    "fields": [
        {
            "field": "avatar_url",
            "before_value": "https://www.polyu.edu.hk/bre/-/media/mira-sample.jpeg?w=160&h=240",
            "value": "https://www.polyu.edu.hk/arch/-/media/mira-sample.jpeg?w=160&h=240",
        },
        {
            "field": "biography",
            "before_value": "Mira teaches in the School of Design.",
            "value": "Mira teaches in the Department of Architecture.",
        },
        {"field": "office", "before_value": "A101", "value": "B202"},
        {
            "field": "profile_url",
            "before_value": OLD_PROFILE_URL,
            "value": "https://www.polyu.edu.hk/arch/people/academic-staff/prof-mira-sample/",
        },
        {"field": "title", "before_value": "Associate Professor", "value": "Professor"},
    ],
}


class TeacherReviewRebaseTests(SourceMixin, TestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada.example@polyu.edu.hk",
                                              department="Old department", title="Old title", biography="Old biography")
        rows = [
            {"name": "Ada Example", "email": self.teacher.email, "department": "Old department", "biography": "A approved biography"},
            {"name": "Prof Ada Example 例", "email": self.teacher.email, "department": "New published department",
             "biography": "New source must not overwrite the B-retained biography", "title": "Unapproved candidate title"},
        ]
        if self._testMethodName == "test_historical_five_before_choices_survive_B5_rebase_and_controlled_recompile":
            values = LEGACY_BEFORE_PROFILE
            self.legacy_teacher = Teacher.objects.create(**values["context"],
                orcid_id=values["target_identifiers"]["orcid"], scopus_id=values["target_identifiers"]["scopus"],
                **{item["field"]: item["before_value"] for item in values["fields"]})
            rows.append({**values["context"], "orcid_id": self.legacy_teacher.orcid_id, "scopus_id": self.legacy_teacher.scopus_id,
                         **{item["field"]: item["value"] for item in values["fields"]}})
        self.source_data = self.source(rows)
        self.root = Path(self.directory.name).resolve()
        self.original_source = self.root / "manifest.json"
        old, extra = self.source_data.records[:2]
        excerpt = "Ada Example ada.example@polyu.edu.hk; synthetic fixture evidence."
        self.evidence = [{"source_url": "https://www.polyu.edu.hk/me/people/academic-teaching-staff/ada/",
                          "observed_at": "2026-10-07T00:00:00+00:00", "excerpt": excerpt,
                          "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(), "reviewer_kind": "agent_investigated"}]
        self.original_review = self.root / "review-a.json"
        review = {"version": 1, "source_manifest_sha256": self.source_data.manifest_sha256,
                  "decisions": [{"action": "field_choice", "field": "biography", "value": old.fields["biography"],
                    "target_identifiers": {"email": self.teacher.email}, "expected_existing_context": self.context(),
                    "source_selectors": [self.selector(old)],
                    "observed_candidates": [{"file": old.file, "row": old.row, "raw_digest": old.raw_digest, "values": [old.fields["biography"]]}],
                    "reason": "Fixture: A approved only the original biography value", "evidence": self.evidence}]}
        review["decisions"].append({key: deepcopy(value) for key, value in review["decisions"][0].items()
                                    if key not in {"field", "value", "observed_candidates"}})
        review["decisions"][-1]["action"] = "identity_reuse"
        if hasattr(self, "legacy_teacher"):
            record = self.source_data.records[2]
            excerpt = f"Synthetic review for {self.legacy_teacher.name}, {self.legacy_teacher.email}."
            evidence = [{"source_url": record.fields["profile_url"], "observed_at": "2026-10-21T00:00:00+00:00",
                "excerpt": excerpt, "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(), "reviewer_kind": "agent_investigated"}]
            for item in LEGACY_BEFORE_PROFILE["fields"]:
                review["decisions"].append({"action": "field_choice", **deepcopy(item),
                    "target_identifiers": deepcopy(LEGACY_BEFORE_PROFILE["target_identifiers"]),
                    "expected_existing_context": deepcopy(LEGACY_BEFORE_PROFILE["context"]),
                    "source_selectors": [self.selector(record)], "reason": "Retain actual historical before/after review shape",
                    "observed_candidates": [{"file": record.file, "row": record.row, "raw_digest": record.raw_digest,
                                             "values": [record.fields[item["field"]]]}], "evidence": evidence})
        self.original_review.write_text(json.dumps(review))
        prepared = prepare_reviewed_teacher_source(self.original_source, self.original_review, self.root / "a-compiled")
        self.a_manifest = Path(prepared["manifest"])
        source = load_teacher_source(self.a_manifest)
        with self.captureOnCommitCallbacks(execute=True):
            a_result = synchronize_teachers(source, reviewed_plan=build_teacher_plan(source))
        self.a_run_id = a_result["run_id"]
        self.baseline = validate_applied_teacher_run(self.a_run_id, self.a_manifest, self.original_source, self.original_review)["metadata"]
        self.teacher.refresh_from_db()
        # This field was not written by A. B retains it without pretending A
        # approved it or restoring an older value.
        Teacher.objects.filter(pk=self.teacher.pk).update(title="Administrator title retained by B")
        self.teacher.refresh_from_db()
        # These five bodies/receipts first enter through B, never A's original
        # review. Rebase must carry them into its temporary review before prepare.
        self.supplement_evidence = []
        for index in range(5):
            evidence = deepcopy(self.evidence[0])
            body_name = f"authority/supplement-body-{index}.html"
            receipt_name = f"authority/supplement-receipt-{index}.json"
            body = f"<html>{evidence['excerpt']} acquisition {index}</html>\r\n".encode()
            (self.root / body_name).parent.mkdir(exist_ok=True)
            (self.root / body_name).write_bytes(body)
            evidence.update(body_file=body_name, body_sha256=hashlib.sha256(body).hexdigest(), receipt_file=receipt_name)
            receipt = {"body_file": body_name, "body_sha256": evidence["body_sha256"],
                       "source_url": evidence["source_url"], "final_url": evidence["source_url"],
                       "http_status": 200, "observed_at": evidence["observed_at"]}
            (self.root / receipt_name).write_text(json.dumps(receipt))
            # Legacy portable evidence had no separate receipt SHA; compilation
            # seals the actual bytes and must reject subsequent metadata drift.
            self.supplement_evidence.append(evidence)
        self.b_run = self.identity_run(extra)
        if self._testMethodName == "test_repeated_identity_run_with_zero_creations_rebases_safely":
            self.b_run = self.identity_run(extra, existing=True)
        self.c_run = self.department_run()

    def context(self):
        return {field: getattr(self.teacher, field) for field in ("name", "email", "department")}

    @staticmethod
    def selector(record):
        return {field: getattr(record, field) for field in ("file", "row", "source_key", "raw_digest", "name", "department")}

    def identity_run(self, record, *, existing=False):
        teacher_id = str(self.teacher.pk)
        related = [{"id": str(b.pk), "namespace": b.namespace, "relation_key": b.relation_key,
                    "binding_kind": b.binding_kind, "context_digest": b.context_digest,
                    "teacher_id": str(b.teacher_id), "evidence": b.evidence}
                   for b in TeacherSourceBinding.objects.filter(teacher=self.teacher, binding_kind="profile").order_by("pk")]
        key = {"namespace": self.source_data.namespace, "relation_key": record.relation_key,
               "context_digest": record.context_digest, "binding_kind": "profile"}
        binding = TeacherSourceBinding.objects.filter(**key).first()
        values = {**key, "teacher_id": teacher_id, "evidence": binding.evidence if binding else {"finite_review": True}}
        observation_digest = digest(record.observation)
        observation = {"relation_key": record.relation_key, "context_digest": record.context_digest,
                       "source_sha256": self.source_data.manifest_sha256, "observation_digest": observation_digest,
                       "observation": record.observation, "teacher_id": teacher_id}
        compiled = {"teacher_id": teacher_id, "raw_digest": record.raw_digest,
                    "target_identifiers": {"email": self.teacher.email}, "expected_existing_context": self.context(),
                    "reason": "Fixture: separately approved finite identity reuse", "evidence": self.supplement_evidence}
        profile = {field: getattr(self.teacher, field) for field in PROFILE_FIELDS}
        payload = {"baseline": self.baseline, "changes": [],
                   "identity_state": {teacher_id: {**self.context(), "identifiers": _teacher_identifiers(self.teacher)}},
                   "profile_state": {teacher_id: profile},
                   "profile_retention": {teacher_id: {field: {"current": value, "recorded_by_A": field == "biography",
                        "status": "A_same" if field == "biography" else "not_recorded_by_A"} for field, value in profile.items()}},
                   "selected_contexts": [{**self.selector(record), "teacher_id": teacher_id,
                        "relation_key": record.relation_key, "context_digest": record.context_digest, "compiled_identity_decision": compiled}],
                   "bindings": [] if existing else [values], "observations": [] if existing else [observation],
                   "binding_state": [{**key, "teacher_id": teacher_id, "binding_id": str(binding.pk) if binding else None,
                                      "observation_exists": existing}],
                   "expected_after_binding_state": [{**values, "observation_digest": observation_digest,
                         "observation": record.observation, "observation_source_sha256": self.source_data.manifest_sha256}],
                   "related_binding_state": related,
                   "counts": {"bindings_created": int(not existing), "observations_created": int(not existing),
                              "teacher_updated": 0, "fields_updated": 0}}
        plan = seal_plan("teacher_identity_supplement", "default", {"package_sha256": "f" * 64}, payload)
        run = begin_run("teacher_identity_supplement", plan)
        if not existing:
            binding = TeacherSourceBinding.objects.create(**values)
            record_change(run, "teachers.TeacherSourceBinding", binding.pk, {}, values, values["evidence"])
            observed = TeacherAppointmentEvidence.objects.create(binding=binding, source_sha256=observation["source_sha256"],
                          observation_digest=observation_digest, observation=record.observation)
            record_change(run, "teachers.TeacherAppointmentEvidence", observed.pk, {}, observation, {"teacher_id": teacher_id})
        finalize_run(run, payload["counts"], postprocess_status="not_required")
        return run

    def department_run(self, *, producer=None):
        binding = TeacherSourceBinding.objects.filter(teacher=self.teacher).first()
        authority = self.root / "authority.json"; authority.write_text('{"synthetic_evidence":true}')
        path = self.root / "department-source.json"
        path.write_text(json.dumps({"version": 1, "release": "fixture", "source_commit": "a" * 40,
            "authority_files": [{"path": str(authority), "sha256": hashlib.sha256(authority.read_bytes()).hexdigest()}],
            "decisions": [{"teacher_id": str(self.teacher.pk), "expected_name": self.teacher.name,
                "expected_email": self.teacher.email, "before_department": self.teacher.department,
                "selected_department": "ME", "candidate_departments": ["ME"], "reason": "Reviewed fixture department",
                "binding_refs": [{"namespace": binding.namespace, "relation_key": binding.relation_key, "context_digest": binding.context_digest}],
                "evidence": {"source_url": self.evidence[0]["source_url"]}}]}))
        source = load_department_source(path)
        if producer == PROFILE_RELEASE_F914:
            # Reproduce the verified three-key legacy contract before creating
            # its applied fixture. Do not rewrite an existing applied plan.
            payload = deepcopy(synchronize_departments(source)["plan"]["payload"])
            payload.pop("adoption_state")
            with mock.patch("core.catalog_sync.code_version", return_value=producer):
                plan = seal_plan("teacher_departments", "default", source.metadata(), payload)
            run = begin_run("teacher_departments", plan)
            for change in payload["changes"]:
                Teacher.objects.filter(pk=change["teacher_id"]).update(**change["after"])
                record_change(run, "teachers.Teacher", change["teacher_id"], change["before"], change["after"], change["evidence"])
            finalize_run(run, payload["counts"], postprocess_status="not_required")
            return run
        with self.captureOnCommitCallbacks(execute=True):
            if producer is not None:
                with mock.patch("core.catalog_sync.code_version", return_value=producer):
                    preview = synchronize_departments(source)
                    result = synchronize_departments(source, reviewed_plan=preview["plan"])
            else:
                preview = synchronize_departments(source)
                result = synchronize_departments(source, reviewed_plan=preview["plan"])
        return CatalogSyncRun.objects.get(pk=result["run_id"])

    def rebase(self, output="rebased", **changes):
        args = {"source_path": self.original_source, "review_path": self.original_review,
                "baseline_manifest": self.a_manifest, "identity_supplement_run": self.b_run.pk,
                "department_run": self.c_run.pk, "output_dir": self.root / output}
        args.update(changes)
        return rebase_teacher_review(**args)

    def test_historical_B5_rebase_rejects_new_review_semantics_before_publication(self):
        original = json.loads(self.original_review.read_bytes())
        edits = [dict(original, version=2)]
        for addition in ({"target_binding_refs": [{}]}, {"target_binding_state": [{}]}):
            review = deepcopy(original)
            review["decisions"][0].update(addition)
            edits.append(review)
        for review in edits:
            self.original_review.write_text(json.dumps(review))
            with self.subTest(review=review), self.assertRaisesRegex(TeacherSyncError, "Historical B5 rebase"):
                self.rebase()
            self.assertFalse((self.root / "rebased").exists())
        self.original_review.write_text(json.dumps(original))

    def test_historical_five_before_choices_survive_B5_rebase_and_controlled_recompile(self):
        original = json.loads(self.original_review.read_bytes())
        preserved = [d for d in original["decisions"] if d.get("target_identifiers") == LEGACY_BEFORE_PROFILE["target_identifiers"]]
        self.assertEqual(len(preserved), 5)
        self.assertTrue(all("before_value" in decision for decision in preserved))
        result = self.rebase()
        portable = json.loads(Path(result["review"]).read_bytes())
        self.assertEqual(portable["version"], 1)
        self.assertEqual([d for d in portable["decisions"] if d.get("target_identifiers") == LEGACY_BEFORE_PROFILE["target_identifiers"]], preserved)
        manifest = json.loads(Path(result["manifest"]).read_bytes())
        self.assertEqual(manifest["version"], 2)
        self.assertEqual(manifest["required_features"], ["review_before_value_v1"])
        compiled = load_teacher_source(result["manifest"])
        for item in LEGACY_BEFORE_PROFILE["fields"]:
            decision = compiled.field_decisions[str(self.legacy_teacher.pk)][item["field"]]
            self.assertEqual(decision["before_value"], item["before_value"])
            self.assertEqual(decision["value"], item["value"])
        self.assertEqual(build_teacher_plan(compiled)["payload"]["changes"], [])
        synchronize_teachers(compiled, reviewed_plan=build_teacher_plan(compiled))
        self.assertEqual(build_teacher_plan(compiled)["payload"]["changes"], [])

    def test_historical_B5_rebase_never_drops_compiled_binding_guards(self):
        payload = deepcopy(self.b_run.plan["payload"])
        payload["selected_contexts"][0]["compiled_identity_decision"]["target_binding_refs"] = [{}]
        with self.assertRaisesRegex(TeacherSyncError, "cannot drop binding guards"):
            teacher_review_rebase._supplement_decisions(payload, self.source_data, {}, "default")

    def test_rebase_refuses_incomplete_postprocessing_at_any_stage(self):
        for run_id in (self.a_run_id, self.b_run.pk, self.c_run.pk):
            with self.subTest(run=run_id):
                query = CatalogSyncRun.objects.filter(pk=run_id)
                previous = query.get().postprocess_status
                query.update(postprocess_status="failed")
                with self.assertRaisesRegex(TeacherSyncError, "postprocessing"):
                    self.rebase()
                self.assertFalse((self.root / "rebased").exists())
                query.update(postprocess_status=previous)

    def test_rebase_never_publishes_a_pack_that_would_write_again(self):
        with mock.patch.object(teacher_review_rebase, "build_teacher_plan", return_value={
            "payload": {"changes": [{"teacher_id": str(self.teacher.pk)}]},
        }):
            with self.assertRaisesRegex(TeacherSyncError, "zero-write"):
                self.rebase()
        self.assertFalse((self.root / "rebased").exists())

    def test_complete_chain_preserves_unapproved_profile_and_makes_zero_write_repeat(self):
        original = self.original_review.read_bytes()
        rows = list(Teacher.objects.values())
        run_count = CatalogSyncRun.objects.count()
        result = self.rebase()
        self.assertEqual(result["retained_profile_decisions"], 22)
        self.assertEqual(result["supplemented_identity_decisions"], 1)
        compiled = load_teacher_source(result["manifest"])
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["bindings"], [])
        self.assertEqual(plan["payload"]["observations"], [])
        self.assertEqual(Teacher.objects.values().get(pk=self.teacher.pk)["title"], "Administrator title retained by B")
        self.assertEqual(self.original_review.read_bytes(), original)
        self.assertEqual(list(Teacher.objects.values()), rows)
        self.assertEqual(CatalogSyncRun.objects.count(), run_count)
        report = json.loads(Path(result["report"]).read_text())
        self.assertEqual(report["zero_write_plan_fingerprint"], plan["fingerprint"])
        self.assertEqual(len(report["replaced_profile_decisions"]), 1)
        self.assertEqual(report["audit_chain"]["baseline_validation"]["plan_fingerprint"], self.baseline["plan_fingerprint"])
        self.assertFalse(report["profile_retention_basis"][str(self.teacher.pk)]["title"]["recorded_by_A"])
        for path in (Path(result["review"]), Path(result["manifest"]), Path(result["report"])):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(TeacherSyncError, "already exists"):
            self.rebase()

    def test_rebase_preserves_five_new_B_bodies_and_receipts_without_rewriting_history(self):
        review_before = self.original_review.read_bytes()
        plan_before = deepcopy(self.b_run.plan)
        result = self.rebase()
        review_root = Path(result["review"]).parent
        compiled_root = Path(result["manifest"]).parent
        report = json.loads(Path(result["report"]).read_bytes())
        self.assertEqual(report["evidence_validation"]["body_files"], 5)
        self.assertEqual(report["evidence_validation"]["body_references"], 115)
        self.assertEqual(report["receipt_evidence_validation"]["receipt_files"], 5)
        self.assertEqual(report["receipt_evidence_validation"]["receipt_references"], 115)
        manifest = json.loads(Path(result["manifest"]).read_bytes())
        self.assertEqual(manifest["evidence_body_files"], report["evidence_body_files"])
        self.assertEqual(manifest["evidence_receipt_files"], report["evidence_receipt_files"])
        for evidence in self.supplement_evidence:
            for key in ("body_file", "receipt_file"):
                original = (self.root / evidence[key]).read_bytes()
                self.assertEqual((review_root / evidence[key]).read_bytes(), original)
                self.assertEqual((compiled_root / evidence[key]).read_bytes(), original)
                self.assertEqual((review_root / evidence[key]).stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.original_review.read_bytes(), review_before)
        self.b_run.refresh_from_db()
        self.assertEqual(self.b_run.plan, plan_before)
        self.assertEqual(build_teacher_plan(load_teacher_source(result["manifest"]))["payload"]["changes"], [])

    def test_missing_B_body_or_receipt_rejects_without_searching_other_roots(self):
        evidence = self.supplement_evidence[0]
        for key in ("body_file", "receipt_file"):
            path = self.root / evidence[key]
            original = path.read_bytes()
            # An identical nearby file is not authority for a missing declared path.
            elsewhere = self.root / "unrelated" / path.name
            elsewhere.parent.mkdir(exist_ok=True)
            elsewhere.write_bytes(original)
            path.unlink()
            try:
                with self.subTest(key=key), self.assertRaisesRegex(TeacherSyncError, "absent"):
                    self.rebase()
                self.assertFalse((self.root / "rebased").exists())
            finally:
                path.write_bytes(original)

    def test_damaged_B_body_or_receipt_coupling_rejects(self):
        evidence = self.supplement_evidence[0]
        body = self.root / evidence["body_file"]
        original = body.read_bytes()
        body.write_bytes(b"Wrong original bytes")
        with self.assertRaisesRegex(TeacherSyncError, "body hash differs"):
            self.rebase()
        body.write_bytes(original)
        receipt = self.root / evidence["receipt_file"]
        wrong = json.loads(receipt.read_bytes())
        wrong["body_sha256"] = "a" * 64
        receipt.write_text(json.dumps(wrong))
        with self.assertRaisesRegex(TeacherSyncError, "different bodies"):
            self.rebase()
        self.assertFalse((self.root / "rebased").exists())

    def test_original_body_or_unhashed_receipt_drift_during_compile_never_publishes(self):
        evidence = self.supplement_evidence[0]
        real_prepare = prepare_reviewed_teacher_source
        for key in ("body_file", "receipt_file"):
            path = self.root / evidence[key]
            original = path.read_bytes()

            def changed_after_prepare(*args, key=key, path=path, **kwargs):
                result = real_prepare(*args, **kwargs)
                if key == "body_file":
                    path.write_bytes(b"Changed source after frozen copy")
                else:
                    receipt = json.loads(path.read_bytes())
                    receipt["note"] = "Changed unhashed acquisition metadata after copy"
                    path.write_text(json.dumps(receipt))
                return result
            try:
                with mock.patch.object(teacher_review_rebase, "prepare_reviewed_teacher_source", side_effect=changed_after_prepare):
                    with self.subTest(key=key), self.assertRaisesRegex(TeacherSyncError, "changed during compilation"):
                        self.rebase()
                self.assertFalse((self.root / "rebased").exists())
                self.assertEqual(list(self.root.glob(".teacher-review-rebase-*")), [])
            finally:
                path.write_bytes(original)

    def test_verified_historical_B_C_contracts_rebase_without_changing_old_runs(self):
        preserved = {run.pk: deepcopy(run.plan) for run in (self.b_run, self.c_run)}
        record = self.source_data.records[1]
        for producer in (PROFILE_RELEASE_F914, PROFILE_RELEASE_D79):
            Teacher.objects.filter(pk=self.teacher.pk).update(department="Old department")
            self.teacher.refresh_from_db()
            with mock.patch("core.catalog_sync.code_version", return_value=producer):
                self.b_run = self.identity_run(record, existing=True)
            self.c_run = self.department_run(producer=producer)
            before = {run.pk: deepcopy(run.plan) for run in (self.b_run, self.c_run)}
            result = self.rebase(output="historical-" + producer[:4])
            self.assertEqual(build_teacher_plan(load_teacher_source(result["manifest"]))["payload"]["changes"], [])
            for run in (self.b_run, self.c_run):
                run.refresh_from_db()
                self.assertEqual(run.plan, before[run.pk])
                self.assertEqual(run.plan["code_version"], producer)
            self.assertEqual("adoption_state" in self.c_run.plan["payload"], producer != PROFILE_RELEASE_F914)
        for run_id, plan in preserved.items():
            self.assertEqual(CatalogSyncRun.objects.get(pk=run_id).plan, plan)

    def test_B_C_refuse_unknown_producers_and_versions_even_with_valid_fingerprints(self):
        for run in (self.b_run, self.c_run):
            original = deepcopy(run.plan)
            for field, value in (("version", True), ("version", False), ("version", 2), ("version", "1"),
                                 ("code_version", "f" * 64), ("code_version", "invalid")):
                changed = deepcopy(original)
                changed[field] = value
                changed["fingerprint"] = content_hash({k: v for k, v in changed.items() if k != "fingerprint"})
                # Deliberately corrupt only this test fixture to prove a valid
                # digest cannot grant support to an unknown producer/version.
                CatalogSyncRun.objects.filter(pk=run.pk).update(plan=changed)
                with self.subTest(kind=run.kind, field=field, value=value), self.assertRaises(TeacherSyncError):
                    self.rebase(output="unsupported-" + run.kind)
                self.assertFalse((self.root / ("unsupported-" + run.kind)).exists())
                CatalogSyncRun.objects.filter(pk=run.pk).update(plan=original)

    def test_modern_C_contract_checks_complete_observation_snapshot_at_rebase(self):
        observed = self.c_run.plan["payload"]["adoption_state"]["observations"][0]
        TeacherAppointmentEvidence.objects.filter(pk=observed["id"]).update(source_sha256="f" * 64)
        before = list(Teacher.objects.values())
        with self.assertRaisesRegex(TeacherSyncError, "adoption state changed"):
            self.rebase()
        self.assertFalse((self.root / "rebased").exists())
        self.assertEqual(list(Teacher.objects.values()), before)

    def test_profile_and_identity_drift_refuse_without_restoring_values(self):
        for field, value in (("title", "Later administrator change"), ("name", "Later different name"),
                             ("email", "changed@polyu.edu.hk"), ("department", "Unrecorded unit")):
            before = Teacher.objects.values().get(pk=self.teacher.pk)[field]
            Teacher.objects.filter(pk=self.teacher.pk).update(**{field: value})
            with self.subTest(field=field), self.assertRaises(TeacherSyncError):
                self.rebase(output=field)
            self.assertEqual(Teacher.objects.values().get(pk=self.teacher.pk)[field], value)
            self.assertFalse((self.root / field).exists())
            Teacher.objects.filter(pk=self.teacher.pk).update(**{field: before})

    def test_missing_or_edited_binding_or_observation_refuses(self):
        binding = TeacherSourceBinding.objects.filter(evidence={"finite_review": True}).get()
        evidence = deepcopy(binding.evidence)
        TeacherSourceBinding.objects.filter(pk=binding.pk).update(evidence={"edited": True})
        with self.assertRaisesRegex(TeacherSyncError, "binding"):
            self.rebase()
        TeacherSourceBinding.objects.filter(pk=binding.pk).update(evidence=evidence)
        observed = TeacherAppointmentEvidence.objects.get(binding=binding)
        TeacherAppointmentEvidence.objects.filter(pk=observed.pk).update(observation={"edited": True})
        with self.assertRaisesRegex(TeacherSyncError, "observation"):
            self.rebase()

    def test_complete_related_binding_set_blocks_unreviewed_extra_binding(self):
        TeacherSourceBinding.objects.create(teacher=self.teacher, namespace="another", relation_key="unreviewed",
                                           context_digest="e" * 64, evidence={})
        with self.assertRaisesRegex(TeacherSyncError, "related-binding"):
            self.rebase()

    def test_wrong_target_tampered_fingerprint_ledger_and_compensation_refuse(self):
        with mock.patch.dict("os.environ", {"CATALOG_TARGET_REALM": "foreign-target"}):
            with self.assertRaisesRegex(TeacherSyncError, "another target"):
                self.rebase()
        old_plan = deepcopy(self.b_run.plan)
        self.b_run.plan["payload"]["profile_state"][str(self.teacher.pk)]["title"] = "tampered"
        self.b_run.save(update_fields=["plan"])
        with self.assertRaisesRegex(TeacherSyncError, "fingerprint"):
            self.rebase()
        self.b_run.plan = old_plan; self.b_run.save(update_fields=["plan"])
        change = self.c_run.changes.get()
        old_after = deepcopy(change.after)
        change.after = {"department": "tampered"}; change.save(update_fields=["after"])
        with self.assertRaisesRegex(TeacherSyncError, "ledger"):
            self.rebase()
        change.after = old_after; change.compensated_fields = ["department"]
        change.save(update_fields=["after", "compensated_fields"])
        with self.assertRaisesRegex(TeacherSyncError, "compensated"):
            self.rebase()

    def test_original_chain_wrong_manifest_and_compiled_source_refuse(self):
        wrong = self.root / "wrong-a-manifest.json"
        wrong.write_bytes(self.a_manifest.read_bytes() + b" ")
        with self.assertRaisesRegex(TeacherSyncError, "SHA256"):
            self.rebase(baseline_manifest=wrong)
        with self.assertRaisesRegex(TeacherSyncError, "original source"):
            self.rebase(source_path=self.a_manifest)

    def test_compile_failure_leaves_no_partial_publication_or_business_writes(self):
        before = list(Teacher.objects.values())
        with mock.patch.object(teacher_review_rebase, "prepare_reviewed_teacher_source", side_effect=TeacherSyncError("fixture failure")):
            with self.assertRaisesRegex(TeacherSyncError, "fixture failure"):
                self.rebase()
        self.assertFalse((self.root / "rebased").exists())
        self.assertEqual(list(self.root.glob(".teacher-review-rebase-*")), [])
        self.assertEqual(list(Teacher.objects.values()), before)

    def test_command_json_preserves_output_contract(self):
        output = StringIO()
        call_command("rebase_teacher_review", source=self.original_source, review=self.original_review,
                     baseline_manifest=self.a_manifest, identity_supplement_run=str(self.b_run.pk),
                     department_run=str(self.c_run.pk), output_dir=self.root / "command-result", json=True, stdout=output)
        result = json.loads(output.getvalue())
        self.assertTrue(result["target_bound"])
        self.assertFalse(result["database_written"])

    def test_repeated_identity_run_with_zero_creations_rebases_safely(self):
        self.assertEqual(self.b_run.plan["payload"]["bindings"], [])
        self.assertEqual(self.b_run.plan["payload"]["observations"], [])
        self.assertEqual(self.b_run.changes.count(), 0)
        first = self.rebase(output="first-repeat")
        second = self.rebase(output="second-repeat")
        self.assertEqual(first["manifest_sha256"], second["manifest_sha256"])
        self.assertEqual(build_teacher_plan(load_teacher_source(first["manifest"]))["payload"]["changes"], [])


class TeacherDepartmentOnlyRebaseTests(SourceMixin, TransactionTestCase):
    """An actual ordinary zero-write run and actual C require no synthetic B."""

    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.root = Path(self.directory.name).resolve()
        self.teacher = Teacher.objects.create(
            name="Ada Example", email="ada@polyu.edu.hk", department="Old unit",
            biography="Approved biography", title="Administrator title",
            profile_url="https://www.polyu.edu.hk/unit/people/academic-staff/ada/")
        self.source_data = self.source([{
            "name": self.teacher.name, "email": self.teacher.email, "department": "New unit",
            "biography": self.teacher.biography, "title": "Unapproved title",
            "profile_url": self.teacher.profile_url}])
        self.record = self.source_data.records[0]
        self.original_source = self.root / "manifest.json"
        selector = TeacherReviewRebaseTests.selector(self.record)
        excerpt = "Ada Example; synthetic official fixture."
        evidence = [{"source_url": self.teacher.profile_url, "observed_at": "2026-10-18T00:00:00+00:00",
                     "excerpt": excerpt, "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(),
                     "reviewer_kind": "agent_investigated"}]
        common = {"target_identifiers": {"email": self.teacher.email},
                  "expected_existing_context": {field: getattr(self.teacher, field) for field in ("name", "email", "department")},
                  "source_selectors": [selector], "reason": "Finite synthetic fixture", "evidence": evidence}
        decisions = [{**deepcopy(common), "action": "identity_reuse"}]
        for field, hold in (("biography", False), ("title", True), ("avatar_url", True)):
            decisions.append({**deepcopy(common), "action": "field_hold" if hold else "field_choice", "field": field,
                              "before_value" if hold else "value": getattr(self.teacher, field),
                              "observed_candidates": [{"file": self.record.file, "row": self.record.row,
                                  "raw_digest": self.record.raw_digest, "values": [self.record.fields[field]] if field in self.record.fields else []}]})
        self.review = {"version": 1, "source_manifest_sha256": self.source_data.manifest_sha256,
                       "decisions": decisions, "rebase_chain": {"preserved_original_provenance": True}}
        self.review_path = self.root / "review.json"

    def chain(self):
        from teachers.services.teacher_department_review import prepare_reviewed_teacher_departments
        self.review_path.write_text(json.dumps(self.review))
        prepared = prepare_reviewed_teacher_source(self.original_source, self.review_path, self.root / "baseline")
        self.baseline_manifest = Path(prepared["manifest"])
        source = load_teacher_source(self.baseline_manifest)
        self.initial = synchronize_teachers(source, reviewed_plan=build_teacher_plan(source))
        repeated = synchronize_teachers(source, reviewed_plan=build_teacher_plan(source))
        self.baseline = CatalogSyncRun.objects.get(pk=repeated["run_id"])
        binding = TeacherSourceBinding.objects.get(teacher=self.teacher)
        authority = self.root / "unit-proof.json"
        authority.write_text('{"synthetic_fixture":true,"selected_department":"New unit"}')
        portable = {"version": 1, "release": "department-only-test", "source_commit": "a" * 40,
            "source_manifest_sha256": self.source_data.manifest_sha256,
            "authority_files": [{"path": authority.name, "sha256": hashlib.sha256(authority.read_bytes()).hexdigest()}],
            "decisions": [{"decision_id": "unit", "source_selectors": [TeacherReviewRebaseTests.selector(self.record)],
                "binding_refs": [{"namespace": binding.namespace, "relation_key": binding.relation_key, "context_digest": binding.context_digest}],
                "expected_name": self.teacher.name, "expected_email": self.teacher.email,
                "before_department": "Old unit", "selected_department": "New unit", "candidate_departments": ["New unit"],
                "reason": "Synthetic department evidence", "evidence": {"fixture": True}}]}
        self.department_review = self.root / "department-review.json"
        self.department_review.write_text(json.dumps(portable))
        prepared = prepare_reviewed_teacher_departments(self.original_source, self.department_review, self.root / "departments")
        self.department_manifest = Path(prepared["manifest"])
        source = load_department_source(self.department_manifest)
        result = synchronize_departments(source, reviewed_plan=synchronize_departments(source)["plan"])
        self.c_run = CatalogSyncRun.objects.get(pk=result["run_id"])

    def rebase(self, name="rebased", **kwargs):
        args = {"source_path": self.original_source, "review_path": self.review_path,
                "baseline_run": self.baseline.pk, "baseline_manifest": self.baseline_manifest,
                "department_run": self.c_run.pk, "department_source": self.department_manifest,
                "output_dir": self.root / name}
        args.update(kwargs)
        return rebase_teacher_departments(**args)

    def test_preserves_all_decisions_and_history_and_publishes_zero_write_source(self):
        self.chain()
        before = list(Teacher.objects.values())
        runs = list(CatalogSyncRun.objects.values())
        old_review = self.review_path.read_bytes()
        result = self.rebase()
        report = json.loads(Path(result["report"]).read_bytes())
        review = json.loads(Path(result["review"]).read_bytes())
        expected = deepcopy(self.review)
        for decision in expected["decisions"]:
            decision["expected_existing_context"]["department"] = "New unit"
        history = review.pop("department_rebase_chain")
        self.assertEqual(review, expected)
        self.assertEqual(history[0]["department_run_id"], str(self.c_run.pk))
        self.assertEqual(report["replaced_profile_decisions"], [])
        self.assertEqual(result["guard_transitions"], len(self.review["decisions"]))
        plan = build_teacher_plan(load_teacher_source(result["manifest"]))
        self.assertEqual([plan["payload"][key] for key in ("changes", "bindings", "observations")], [[], [], []])
        self.assertEqual(self.review_path.read_bytes(), old_review)
        self.assertEqual(list(Teacher.objects.values()), before)
        self.assertEqual(list(CatalogSyncRun.objects.values()), runs)
        self.assertEqual(Path(result["review"]).stat().st_mode & 0o777, 0o600)
        repeated = self.rebase("rebased-again")
        self.assertEqual(Path(result["review"]).read_bytes(), Path(repeated["review"]).read_bytes())
        with self.assertRaisesRegex(TeacherSyncError, "already exists"):
            self.rebase()

    def test_rewrites_every_shared_identifier_owner_guard_without_changing_owners(self):
        other = Teacher.objects.create(name="Other Example", email="other@polyu.edu.hk", department="Other unit",
                                       profile_url=self.teacher.profile_url)
        contexts = [{field: getattr(person, field) for field in ("name", "email", "department")}
                    for person in (self.teacher, other)]
        for decision in self.review["decisions"]:
            decision["target_identifiers"]["profile_url"] = self.record.identifiers["profile_url"]
            decision["identifier_owner_contexts"] = {"profile_url": deepcopy(contexts)}
        self.chain()
        result = self.rebase()
        after = json.loads(Path(result["review"]).read_bytes())
        for old, new in zip(self.review["decisions"], after["decisions"], strict=True):
            expected = deepcopy(old)
            expected["expected_existing_context"]["department"] = "New unit"
            expected["identifier_owner_contexts"]["profile_url"][0]["department"] = "New unit"
            self.assertEqual(new, expected)
        other.refresh_from_db()
        self.assertEqual(other.department, "Other unit")

    def test_nonzero_baseline_and_zero_department_repeat_are_not_relabelled(self):
        self.chain()
        with self.assertRaisesRegex(TeacherSyncError, "zero-write"):
            self.rebase(baseline_run=self.initial["run_id"])
        source = load_department_source(self.department_manifest)
        repeat = synchronize_departments(source, reviewed_plan=synchronize_departments(source)["plan"])
        with self.assertRaisesRegex(TeacherSyncError, "actual changed department"):
            self.rebase(department_run=repeat["run_id"])

    def test_wrong_endpoint_realm_and_incomplete_postprocessing_refuse(self):
        self.chain()
        with mock.patch.dict(os.environ, {"CATALOG_TARGET_REALM": "wrong-local-realm"}):
            with self.assertRaisesRegex(TeacherSyncError, "realm"):
                self.rebase()
        for run in (self.baseline, self.c_run):
            original = run.postprocess_status
            CatalogSyncRun.objects.filter(pk=run.pk).update(postprocess_status="failed")
            with self.assertRaisesRegex(TeacherSyncError, "postprocessing"):
                self.rebase()
            CatalogSyncRun.objects.filter(pk=run.pk).update(postprocess_status=original)

    def test_unknown_producer_and_plan_ledger_corruption_refuse(self):
        self.chain()
        for run in (self.baseline, self.c_run):
            original = deepcopy(run.plan)
            for field, value in (("version", 2), ("code_version", "f" * 64), ("database_identity", "wrong-catalog:realm")):
                plan = deepcopy(original)
                plan[field] = value
                plan["fingerprint"] = content_hash({key: value for key, value in plan.items() if key != "fingerprint"})
                CatalogSyncRun.objects.filter(pk=run.pk).update(plan=plan)
                with self.subTest(kind=run.kind, field=field), self.assertRaises(TeacherSyncError):
                    self.rebase()
                CatalogSyncRun.objects.filter(pk=run.pk).update(plan=original)
        change = self.c_run.changes.get()
        change.after = {"department": "Unapproved unit"}
        change.save(update_fields=["after"])
        with self.assertRaisesRegex(TeacherSyncError, "ledger differs"):
            self.rebase()

    def test_compensation_and_later_same_value_department_owner_refuse(self):
        self.chain()
        change = self.c_run.changes.get()
        change.compensated_fields = ["department"]
        change.save(update_fields=["compensated_fields"])
        with self.assertRaisesRegex(TeacherSyncError, "compensated"):
            self.rebase()
        change.compensated_fields = []
        change.save(update_fields=["compensated_fields"])
        later = begin_run("teacher_departments", self.c_run.plan)
        record_change(later, "teachers.Teacher", self.teacher.pk,
                      {"department": "Intermediate fixture unit"}, {"department": "New unit"}, {"fixture": True})
        finalize_run(later, {}, postprocess_status="not_required")
        with self.assertRaisesRegex(TeacherSyncError, "later department change"):
            self.rebase()

    def test_plan_and_ledger_cannot_jointly_relabel_frozen_department_evidence(self):
        self.chain()
        original_plan = deepcopy(self.c_run.plan)
        change = self.c_run.changes.get()
        original_evidence = deepcopy(change.evidence)
        variants = {"candidate_departments": ["Invented unit"], "reason": "Changed approval reason",
                    "binding_refs": [], "official": {"invented": True}, "source_manifest_sha256": "f" * 64}
        for field, value in variants.items():
            plan = deepcopy(original_plan)
            evidence = deepcopy(original_evidence)
            evidence[field] = value
            plan["payload"]["changes"][0]["evidence"] = evidence
            plan["fingerprint"] = content_hash({key: value for key, value in plan.items() if key != "fingerprint"})
            # Corrupt both fixture records consistently. Agreement between two
            # rewritten records must not supersede the untouched reviewed file.
            CatalogSyncRun.objects.filter(pk=self.c_run.pk).update(plan=plan)
            self.c_run.changes.filter(pk=change.pk).update(evidence=evidence)
            with self.subTest(field=field), self.assertRaisesRegex(TeacherSyncError, "evidence differs from its frozen reviewed source"):
                self.rebase()
            self.assertFalse((self.root / "rebased").exists())
            CatalogSyncRun.objects.filter(pk=self.c_run.pk).update(plan=original_plan)
            self.c_run.changes.filter(pk=change.pk).update(evidence=original_evidence)

    def test_later_unrelated_field_is_preserved_without_reclaiming_it(self):
        self.chain()
        later = begin_run("teachers", self.baseline.plan)
        Teacher.objects.filter(pk=self.teacher.pk).update(office="New administrator office")
        record_change(later, "teachers.Teacher", self.teacher.pk, {"office": ""}, {"office": "New administrator office"}, {})
        finalize_run(later, {}, postprocess_status="not_required")
        self.rebase()
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.office, "New administrator office")

    def test_c_must_follow_baseline_and_c_input_is_required_exactly(self):
        self.chain()
        original = self.c_run.created_at
        CatalogSyncRun.objects.filter(pk=self.c_run.pk).update(created_at=self.baseline.completed_at - timedelta(seconds=1))
        with self.assertRaisesRegex(TeacherSyncError, "must follow"):
            self.rebase()
        CatalogSyncRun.objects.filter(pk=self.c_run.pk).update(created_at=original)
        with self.assertRaisesRegex(TeacherSyncError, "department input"):
            self.rebase(department_source=self.baseline_manifest)
        proof = self.department_manifest.parent / "unit-proof.json"
        proof.write_text('{"changed":true}')
        with self.assertRaisesRegex(TeacherSyncError, "department input"):
            self.rebase()

    def test_core_identity_profile_and_adoption_drift_refuse_without_repair(self):
        self.chain()
        self.teacher.refresh_from_db()
        for field, value in (("name", "Changed name"), ("email", "changed@polyu.edu.hk"),
                             ("department", "Changed unit"), ("title", "Changed held title"),
                             ("biography", "Changed selected biography"), ("profile_url", "https://www.polyu.edu.hk/other/")):
            before = getattr(self.teacher, field)
            Teacher.objects.filter(pk=self.teacher.pk).update(**{field: value})
            with self.subTest(field=field), self.assertRaises(TeacherSyncError):
                self.rebase()
            self.assertEqual(getattr(Teacher.objects.get(pk=self.teacher.pk), field), value)
            Teacher.objects.filter(pk=self.teacher.pk).update(**{field: before})
        observed = TeacherAppointmentEvidence.objects.get(binding__teacher=self.teacher)
        observed.source_sha256 = "f" * 64
        observed.save(update_fields=["source_sha256"])
        with self.assertRaisesRegex(TeacherSyncError, "adoption state changed"):
            self.rebase()

    def test_changed_original_input_during_compile_leaves_no_output(self):
        self.chain()
        real_prepare = prepare_reviewed_teacher_source
        def mutate_review(*args, **kwargs):
            result = real_prepare(*args, **kwargs)
            self.review_path.write_text(self.review_path.read_text() + " ")
            return result
        with mock.patch.object(teacher_review_rebase, "prepare_reviewed_teacher_source", side_effect=mutate_review):
            with self.assertRaisesRegex(TeacherSyncError, "Original review changed"):
                self.rebase()
        self.assertFalse((self.root / "rebased").exists())
        self.assertEqual(list(self.root.glob(".teacher-review-rebase-*")), [])

    def test_command_enforces_mode_specific_inputs_before_publication(self):
        from django.core.management.base import CommandError
        self.chain()
        common = ["--source", str(self.original_source), "--review", str(self.review_path),
                  "--baseline-manifest", str(self.baseline_manifest), "--department-run", str(self.c_run.pk),
                  "--output-dir", str(self.root / "command-output")]
        for extra in (["--departments-only"], ["--baseline-run", str(self.baseline.pk)],
                      ["--departments-only", "--identity-supplement-run", str(self.baseline.pk)]):
            with self.subTest(extra=extra), self.assertRaises(CommandError):
                call_command("rebase_teacher_review", *common, *extra, stdout=StringIO())
        output = StringIO()
        call_command("rebase_teacher_review", *common, "--departments-only", "--baseline-run", str(self.baseline.pk),
                     "--department-source", str(self.department_manifest), "--json", stdout=output)
        self.assertEqual(json.loads(output.getvalue())["mode"], "departments-only")

    def test_requires_fresh_snapshot_and_postgres_snapshot_is_read_only(self):
        self.chain()
        with transaction.atomic():
            with self.assertRaisesRegex(TeacherSyncError, "fresh read-only"):
                self.rebase()
        if connections["default"].vendor != "postgresql":
            self.skipTest("Actual PostgreSQL snapshot attributes require PostgreSQL")
        real_prepare = prepare_reviewed_teacher_source
        def observe_snapshot(*args, **kwargs):
            with connections["default"].cursor() as cursor:
                cursor.execute("SHOW transaction_isolation")
                self.assertEqual(cursor.fetchone()[0], "repeatable read")
                cursor.execute("SHOW transaction_read_only")
                self.assertEqual(cursor.fetchone()[0], "on")
            return real_prepare(*args, **kwargs)
        with mock.patch.object(teacher_review_rebase, "prepare_reviewed_teacher_source", side_effect=observe_snapshot):
            self.rebase()

    def test_concurrent_admin_commit_does_not_mix_snapshots_and_later_sync_refuses(self):
        if connections["default"].vendor != "postgresql":
            self.skipTest("Actual independent PostgreSQL connections are required")
        self.chain()
        real_prepare = prepare_reviewed_teacher_source
        pids = {}
        evidence = {"test": self.id(), "connections": [], "writer_committed": False,
                    "snapshot_kept_pre_commit_value": False, "fresh_plan_rejected_drift": False}

        def capture_connection(role, connection):
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid(),current_database(),current_setting('transaction_isolation'),current_setting('transaction_read_only')")
                pid, database, isolation, read_only = cursor.fetchone()
            pids[role] = pid
            evidence["connections"].append({"role": role, "PID": pid, "database": database,
                "isolation": isolation, "read_only": read_only, "at_utc": datetime.now(timezone.utc).isoformat()})

        def writer():
            connection = connections["default"]
            try:
                capture_connection("writer", connection)
                Teacher.objects.filter(pk=self.teacher.pk).update(title="Concurrent administrator title")
                evidence["writer_committed"] = True
            finally:
                connection.close()

        def committed_after_snapshot(*args, **kwargs):
            capture_connection("reader", connections["default"])
            with ThreadPoolExecutor(max_workers=1) as executor:
                executor.submit(writer).result(timeout=10)
            self.assertNotEqual(pids["reader"], pids["writer"])
            self.assertEqual(Teacher.objects.get(pk=self.teacher.pk).title, "Administrator title")
            evidence["snapshot_kept_pre_commit_value"] = True
            return real_prepare(*args, **kwargs)

        with mock.patch.object(teacher_review_rebase, "prepare_reviewed_teacher_source", side_effect=committed_after_snapshot):
            result = self.rebase()
        self.assertEqual(Teacher.objects.get(pk=self.teacher.pk).title, "Concurrent administrator title")
        with self.assertRaisesRegex(TeacherSyncError, "retained field changed"):
            build_teacher_plan(load_teacher_source(result["manifest"]))
        evidence["fresh_plan_rejected_drift"] = True
        if root := os.environ.get("CATALOG_CONCURRENCY_EVIDENCE_DIR"):
            path = Path(root)
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
            (path / (self.id() + ".json")).write_text(json.dumps(evidence, indent=2) + "\n")


class StableBindingDepartmentRebaseTests(StableBindingReviewFixtureMixin, TransactionTestCase):
    """A real v2 sole-locator update, zero baseline and department-only continuation."""
    old_department = "Old unit"
    source_department = "New unit"
    chain = TeacherDepartmentOnlyRebaseTests.chain
    rebase = TeacherDepartmentOnlyRebaseTests.rebase

    def setUp(self):
        super().setUp()
        self.root = Path(self.directory.name).resolve()
        self.source_data = self.source_input
        self.record = self.source_data.records[0]
        self.original_source = self.root / "manifest.json"
        self.review_path = self.root / "review.json"

    def test_sole_profile_update_zero_baseline_real_department_rebase_and_zero_repeat(self):
        bindings_before = list(TeacherSourceBinding.objects.values())
        observations_before = list(TeacherAppointmentEvidence.objects.values())
        self.chain()
        self.assertEqual(CatalogSyncRun.objects.get(pk=self.initial["run_id"]).counts["fields_updated"], 1)
        self.assertEqual(self.baseline.counts["fields_updated"], 0)
        self.assertEqual(self.c_run.counts["fields_updated"], 1)
        result = self.rebase()
        rebased = load_teacher_source(result["manifest"])
        plan = build_teacher_plan(rebased)
        self.assertEqual(plan["payload"]["changes"], [])
        synchronize_teachers(rebased, reviewed_plan=plan)
        synchronize_teachers(rebased, reviewed_plan=build_teacher_plan(rebased))
        self.assertEqual(list(TeacherSourceBinding.objects.values()), bindings_before)
        self.assertEqual(list(TeacherAppointmentEvidence.objects.values()), observations_before)
        current = Teacher.objects.values().get(pk=self.teacher.pk)
        for field, value in self.original_teacher.items():
            if field not in {"profile_url", "department", "updated_at"}:
                self.assertEqual(current[field], value, field)
        self.assertEqual(current["department"], "New unit")
        self.assertEqual(current["profile_url"], self.record.fields["profile_url"])
        manifest = json.loads(Path(result["manifest"]).read_bytes())
        self.assertEqual(manifest["version"], 2)
        self.assertEqual(manifest["required_features"], ["review_before_value_v1", "review_target_bindings_v1"])

    def test_binding_metadata_drift_after_C_never_publishes_rebased_source(self):
        self.chain()
        TeacherSourceBinding.objects.filter(pk=self.binding.pk).update(evidence={"administrator": "later evidence"})
        with self.assertRaises(TeacherSyncError):
            self.rebase()
        self.assertFalse((self.root / "rebased").exists())
