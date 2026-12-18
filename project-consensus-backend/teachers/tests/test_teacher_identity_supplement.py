"""Finite identity additions preserve profiles, guards and historical evidence."""
from copy import deepcopy
import hashlib
from io import StringIO
import json
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from core.catalog_sync import content_hash
from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from courses.models import Course
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services import teacher_identity_supplement as supplement
from teachers.services.teacher_review import prepare_reviewed_teacher_source
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, load_teacher_source
from teachers.services.teacher_sync import synchronize_teachers
from teachers.services.teacher_sync_contracts import LEGACY_PROFILE_CODE, PROFILE_RELEASE_D79, PROFILE_RELEASE_F914
from teachers.tests.test_teacher_sync import SourceMixin


class IdentitySupplementTests(SourceMixin, TestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.root = Path(self.directory.name).resolve()
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada.example@polyu.edu.hk", department="Original department",
            title="Original title", biography="Original biography", rating_reviews_count=7)
        self.course = Course.objects.create(subject_code="IDENT1", title="Protected course", term_year=2024, term_semester="spring")
        self.course.teachers.add(self.teacher)
        source = self.source([
            {"name": self.teacher.name, "email": self.teacher.email, "department": "Science", "role_category": "Academic",
             "title": "A approved title", "phone": "A approved phone", "profile_url": "https://www.polyu.edu.hk/science/ada/"},
            {"name": "Prof EXAMPLE Ada 張", "email": self.teacher.email, "department": "Mechanical Engineering",
             "role_category": "Academic & Teaching Staff", "title": "B must not overwrite title", "phone": "B must not overwrite phone",
             "biography": "B must not overwrite biography", "orcid_id": "0000-0000-0000-0001", "profile_url": "https://www.polyu.edu.hk/me/ada/"},
        ])
        self.original = self.root / "manifest.json"
        self.body = "<p>Ada Example; ada.example@polyu.edu.hk; reviewed official synthetic fixture.</p>"
        (self.root / "official.html").write_text(self.body)
        evidence = {"source_url": "https://www.polyu.edu.hk/me/ada/", "observed_at": "2026-10-07T01:00:00+00:00",
            "excerpt": self.body, "excerpt_sha256": hashlib.sha256(self.body.encode()).hexdigest(),
            "reviewer_kind": "agent_investigated", "body_file": "official.html", "body_sha256": hashlib.sha256(self.body.encode()).hexdigest()}
        context = {f: getattr(self.teacher, f) for f in ("name", "email", "department")}
        def decision(record):
            return {"action": "identity_reuse", "reason": "Finite reviewed source alias; unique published email identifies existing teacher.",
                "target_identifiers": {"email": self.teacher.email}, "expected_existing_context": context,
                "source_selectors": [{"file": record.file, "row": record.row, "source_key": record.source_key,
                    "raw_digest": record.raw_digest, "name": record.name, "department": record.department}], "evidence": [deepcopy(evidence)]}
        self.A_review = {"version": 1, "source_manifest_sha256": source.manifest_sha256, "decisions": [decision(source.records[0])]}
        self.B_review = {"version": 1, "source_manifest_sha256": source.manifest_sha256, "decisions": [decision(source.records[1])]}
        self._write("A-review.json", self.A_review)
        self._write("B-review.json", self.B_review)
        prepared = prepare_reviewed_teacher_source(self.original, self.root / "A-review.json", self.root / "A-compiled")
        self.A_manifest = Path(prepared["manifest"])
        compiled = load_teacher_source(self.A_manifest)
        with self.captureOnCommitCallbacks(execute=True), mock.patch("core.catalog_sync.code_version", return_value=LEGACY_PROFILE_CODE):
            plan = synchronize_teachers(compiled)["plan"]
            self.A_result = synchronize_teachers(compiled, reviewed_plan=plan)
        self.A_run = self.A_result["run_id"]
        self.package_path = self.root / "B-package.json"
        self.raw = {"version": 1, "kind": supplement.KIND, "release": "finite-test-supplement",
            "source": self._ref("manifest.json"), "review": self._ref("B-review.json"), "baseline_review": self._ref("A-review.json"),
            "baseline_contract": {"version": 1, "code_versions": [LEGACY_PROFILE_CODE]},
            "expected_contexts": 1, "expected_teachers": 1}
        self._write("B-package.json", self.raw)
        self.teacher.refresh_from_db()

    def _write(self, name, value):
        (self.root / name).write_text(json.dumps(value, ensure_ascii=False, sort_keys=True))

    def _ref(self, name):
        return {"path": name, "sha256": hashlib.sha256((self.root / name).read_bytes()).hexdigest()}

    def _update_review(self):
        self._write("B-review.json", self.B_review)
        self.raw["review"] = self._ref("B-review.json")
        self._write("B-package.json", self.raw)

    def _package(self):
        return supplement.load_identity_supplement_package(self.package_path)

    def _plan(self):
        return supplement.build_identity_supplement_plan(self._package(), self.A_run, self.A_manifest)

    def _apply(self, plan):
        return supplement.synchronize_identity_supplement(self._package(), self.A_run, self.A_manifest, reviewed_plan=plan)

    def test_complete_baseline_chain_and_unrecorded_fields_are_not_A_approval(self):
        baseline = supplement.validate_applied_teacher_run(self.A_run, self.A_manifest, self.original, self.root / "A-review.json")
        self.assertEqual(baseline["metadata"]["portable_review_sha256"], self.raw["baseline_review"]["sha256"])
        self.assertEqual(baseline["metadata"]["original_source_manifest_sha256"], self.raw["source"]["sha256"])
        self.assertEqual(baseline["plan"]["code_version"], LEGACY_PROFILE_CODE)
        plan = self._plan()
        states = plan["payload"]["profile_retention"][str(self.teacher.pk)]
        self.assertEqual(states["phone"]["status"], "A_same")
        self.assertEqual(states["biography"]["status"], "not_recorded_by_A")
        self.assertFalse(states["biography"]["recorded_by_A"])
        self.assertEqual(len(plan["payload"]["profile_state"][str(self.teacher.pk)]), len(PROFILE_FIELDS))

    def test_known_historical_A_producers_validate_without_resealing_their_runs(self):
        original_run = CatalogSyncRun.objects.get(pk=self.A_run)
        original_plan = deepcopy(original_run.plan)
        original_manifest = self.A_manifest.read_bytes()
        compiled = load_teacher_source(self.A_manifest)
        for producer in (PROFILE_RELEASE_F914, PROFILE_RELEASE_D79):
            # Generate a separate historical-contract fixture at its producer;
            # never change the producer or fingerprint of an applied run.
            with self.captureOnCommitCallbacks(execute=True), mock.patch("core.catalog_sync.code_version", return_value=producer):
                preview = synchronize_teachers(compiled)["plan"]
                applied = synchronize_teachers(compiled, reviewed_plan=preview)
            run = CatalogSyncRun.objects.get(pk=applied["run_id"])
            sealed_plan = deepcopy(run.plan)
            before_ledger = list(run.changes.values())
            validated = supplement.validate_applied_teacher_run(run.pk, self.A_manifest, self.original,
                self.root / "A-review.json", allowed_code_versions=[producer])
            self.assertEqual(validated["metadata"]["historical_code_version"], producer)
            run.refresh_from_db()
            self.assertEqual(run.plan, sealed_plan)
            self.assertEqual(list(run.changes.values()), before_ledger)
            with self.assertRaisesRegex(TeacherSyncError, "declared contract"):
                supplement.validate_applied_teacher_run(run.pk, self.A_manifest, self.original,
                    self.root / "A-review.json", allowed_code_versions=[LEGACY_PROFILE_CODE])
        original_run.refresh_from_db()
        self.assertEqual(original_run.plan, original_plan)
        self.assertEqual(self.A_manifest.read_bytes(), original_manifest)

    def test_dry_run_is_read_only_and_apply_writes_only_binding_and_observation(self):
        before = Teacher.objects.values().get(pk=self.teacher.pk)
        counts = (TeacherSourceBinding.objects.count(), TeacherAppointmentEvidence.objects.count(), CatalogSyncRun.objects.count())
        plan = self._plan()
        self.assertEqual(counts, (TeacherSourceBinding.objects.count(), TeacherAppointmentEvidence.objects.count(), CatalogSyncRun.objects.count()))
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["counts"]["teacher_updated"], 0)
        result = self._apply(plan)
        self.assertEqual(Teacher.objects.values().get(pk=self.teacher.pk), before)
        self.assertEqual(list(self.course.teachers.values_list("pk", flat=True)), [self.teacher.pk])
        self.course.refresh_from_db()
        self.assertEqual(self.course.title, "Protected course")
        changes = list(CatalogSyncChange.objects.filter(run_id=result["run_id"]))
        self.assertEqual({c.model_label for c in changes}, {"teachers.teachersourcebinding", "teachers.teacherappointmentevidence"})
        after = result["plan"]["payload"]["expected_after_binding_state"][0]
        binding = TeacherSourceBinding.objects.get(namespace=after["namespace"], relation_key=after["relation_key"], context_digest=after["context_digest"])
        self.assertEqual(binding.evidence, after["evidence"])
        self.assertTrue(binding.observations.filter(observation_digest=after["observation_digest"]).exists())

    def test_new_portable_formats_refuse_preview_without_database_writes(self):
        original = deepcopy(self.B_review)
        before = {"teachers": list(Teacher.objects.values()), "bindings": list(TeacherSourceBinding.objects.values()),
                  "observations": list(TeacherAppointmentEvidence.objects.values()), "runs": list(CatalogSyncRun.objects.values()),
                  "ledger": list(CatalogSyncChange.objects.values()), "courses": list(Course.objects.values()),
                  "m2m": list(Course.teachers.through.objects.values())}
        for index, edit in enumerate(({"version": 2}, {"target_binding_refs": [{}]}, {"target_binding_state": [{}]})):
            self.B_review = deepcopy(original)
            if "version" in edit:
                self.B_review.update(edit)
            else:
                self.B_review["decisions"][0].update(edit)
            self._update_review()
            output = self.root / f"refused-preview-{index}.json"
            with self.subTest(edit=edit), self.assertRaisesRegex(CommandError, "legacy version 1 reviews"):
                call_command("sync_teacher_identity_supplement", package=self.package_path, baseline_run=self.A_run,
                    baseline_manifest=self.A_manifest, dry_run=True, plan_out=output, json_output=True, stdout=StringIO())
            self.assertFalse(output.exists())
            after = {"teachers": list(Teacher.objects.values()), "bindings": list(TeacherSourceBinding.objects.values()),
                     "observations": list(TeacherAppointmentEvidence.objects.values()), "runs": list(CatalogSyncRun.objects.values()),
                     "ledger": list(CatalogSyncChange.objects.values()), "courses": list(Course.objects.values()),
                     "m2m": list(Course.teachers.through.objects.values())}
            self.assertEqual(after, before)

    def test_repeat_new_plan_zero_additions_old_plan_replay_refused(self):
        first = self._plan()
        self._apply(first)
        with self.assertRaisesRegex(CommandError, "drift"):
            self._apply(first)
        repeat = self._plan()
        self.assertEqual(repeat["payload"]["bindings"], [])
        self.assertEqual(repeat["payload"]["observations"], [])
        self.assertEqual(len(repeat["payload"]["selected_contexts"]), 1)
        self.assertEqual(len(repeat["payload"]["profile_state"][str(self.teacher.pk)]), 22)
        self._apply(repeat)

    def test_current_admin_changes_preserved_and_not_mislabeled_as_A_values(self):
        self.teacher.phone = "Later administrator phone"
        self.teacher.biography = "Later administrator biography"
        self.teacher.save(update_fields=["phone", "biography"])
        plan = self._plan()
        fields = plan["payload"]["profile_retention"][str(self.teacher.pk)]
        self.assertEqual(fields["phone"]["status"], "A_changed")
        self.assertEqual(fields["phone"]["A_after"], "A approved phone")
        self.assertEqual(fields["biography"]["status"], "not_recorded_by_A")
        self._apply(plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.phone, "Later administrator phone")
        self.assertEqual(self.teacher.biography, "Later administrator biography")

    def test_profile_drift_after_preview_refuses_old_plan_but_ratings_do_not(self):
        plan = self._plan()
        Teacher.objects.filter(pk=self.teacher.pk).update(biography="Changed after preview")
        with self.assertRaisesRegex(CommandError, "drift"):
            self._apply(plan)
        plan = self._plan()
        Teacher.objects.filter(pk=self.teacher.pk).update(rating_reviews_count=8, rating_overall=9)
        self._apply(plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.rating_reviews_count, 8)
        self.assertEqual(self.teacher.rating_overall, 9)

    def test_identity_guard_drift_not_accepted_as_profile_retention(self):
        Teacher.objects.filter(pk=self.teacher.pk).update(department="Unexpected admin department")
        with self.assertRaisesRegex(TeacherSyncError, "exactly one"):
            self._plan()

    def test_frozen_body_must_contain_owned_excerpt_and_hash_match(self):
        item = self.B_review["decisions"][0]["evidence"][0]
        item["excerpt"] = "ada.example@polyu.edu.hk; invented excerpt"
        item["excerpt_sha256"] = hashlib.sha256(item["excerpt"].encode()).hexdigest()
        self._update_review()
        with self.assertRaisesRegex(TeacherSyncError, "not present"):
            self._plan()

    def test_official_body_without_agreed_identifier_is_not_ownership_proof(self):
        body = "<p>Official but unrelated excerpt.</p>"
        (self.root / "official.html").write_text(body)
        item = self.B_review["decisions"][0]["evidence"][0]
        item.update(excerpt=body, excerpt_sha256=hashlib.sha256(body.encode()).hexdigest(), body_sha256=hashlib.sha256(body.encode()).hexdigest())
        self._update_review()
        with self.assertRaisesRegex(TeacherSyncError, "agreed person"):
            self._plan()

    def test_baseline_compiled_manifest_review_or_ledger_cannot_be_substituted(self):
        original = self.A_manifest.read_bytes()
        self.A_manifest.write_bytes(original + b" ")
        with self.assertRaisesRegex(TeacherSyncError, "compiled manifest"):
            self._plan()
        self.A_manifest.write_bytes(original)
        change = CatalogSyncChange.objects.filter(run_id=self.A_run).first()
        change.delete()
        with self.assertRaisesRegex(TeacherSyncError, "ledger"):
            self._plan()

    def test_unknown_historical_contract_is_not_resealed_or_replayed(self):
        run = CatalogSyncRun.objects.get(pk=self.A_run)
        run.plan["code_version"] = "f" * 64
        run.plan["fingerprint"] = content_hash({k: v for k, v in run.plan.items() if k != "fingerprint"})
        run.save(update_fields=["plan"])
        self.raw["baseline_contract"]["code_versions"] = ["f" * 64]
        self._write("B-package.json", self.raw)
        with self.assertRaisesRegex(TeacherSyncError, "unsupported"):
            self._plan()

    def test_source_counter_identifier_and_wrong_binding_owner_refuse(self):
        other = Teacher.objects.create(name="Other", email="other@polyu.edu.hk", department="Other")
        row = load_teacher_source(self.original).records[1]
        TeacherSourceBinding.objects.create(namespace="test-polyu", relation_key=row.relation_key, context_digest=row.context_digest, teacher=other)
        with self.assertRaisesRegex(TeacherSyncError, "different teacher"):
            self._plan()

    def test_contradictory_source_person_identifier_owner_refuses_finite_override(self):
        Teacher.objects.create(name="Other", email="other@polyu.edu.hk", orcid_id="0000-0000-0000-0001")
        with self.assertRaisesRegex(TeacherSyncError, "contradicts"):
            self._plan()

    def test_package_body_directory_and_source_file_symlinks_refuse_before_resolve(self):
        real = self.root / "B-real.json"
        self.package_path.rename(real)
        self.package_path.symlink_to(real)
        with self.assertRaisesRegex(TeacherSyncError, "symbolic"):
            self._package()
        self.package_path.unlink()
        real.rename(self.package_path)
        link = self.root / "linked-source"
        link.symlink_to(self.root, target_is_directory=True)
        self.raw["source"]["path"] = "linked-source/manifest.json"
        self._write("B-package.json", self.raw)
        with self.assertRaisesRegex(TeacherSyncError, "symbolic"):
            self._package()
        self.raw["source"]["path"] = "manifest.json"
        self._write("B-package.json", self.raw)
        body_link = self.root / "body-link.html"
        body_link.symlink_to(self.root / "official.html")
        self.B_review["decisions"][0]["evidence"][0]["body_file"] = "body-link.html"
        self._update_review()
        with self.assertRaisesRegex(TeacherSyncError, "symbolic"):
            self._plan()
        self.B_review["decisions"][0]["evidence"][0]["body_file"] = "official.html"
        self._update_review()
        teachers = self.root / "teachers.json"
        real_teachers = self.root / "teachers-real.json"
        teachers.rename(real_teachers)
        teachers.symlink_to(real_teachers)
        with self.assertRaisesRegex(TeacherSyncError, "symbolic"):
            self._package()

    def test_mid_write_failure_rolls_back_and_same_plan_safely_retries(self):
        plan = self._plan()
        before = (TeacherSourceBinding.objects.count(), TeacherAppointmentEvidence.objects.count(), CatalogSyncRun.objects.count())
        with mock.patch.object(supplement, "record_change", side_effect=RuntimeError("Injected binding ledger failure")):
            with self.assertRaisesRegex(RuntimeError, "Injected"):
                self._apply(plan)
        self.assertEqual(before, (TeacherSourceBinding.objects.count(), TeacherAppointmentEvidence.objects.count(), CatalogSyncRun.objects.count()))
        self._apply(plan)

    def test_package_paths_profile_decisions_and_expected_counts_are_strict(self):
        self.raw["source"]["path"] = "../manifest.json"
        self._write("B-package.json", self.raw)
        with self.assertRaisesRegex(TeacherSyncError, "relative"):
            self._package()
        self.raw["source"]["path"] = "manifest.json"
        self.raw["expected_contexts"] = 2
        self._write("B-package.json", self.raw)
        with self.assertRaisesRegex(TeacherSyncError, "counts differ"):
            self._plan()
        self.raw["expected_contexts"] = 1
        self.B_review["decisions"][0]["action"] = "field_hold"
        self._update_review()
        with self.assertRaisesRegex(TeacherSyncError, "only exact guarded"):
            self._plan()

    def test_command_creates_private_plan_and_requires_explicit_apply_plan(self):
        plan_path = self.root / "B-plan.json"
        output = StringIO()
        args = {"package": self.package_path, "baseline_run": self.A_run, "baseline_manifest": self.A_manifest}
        call_command("sync_teacher_identity_supplement", **args, dry_run=True, plan_out=plan_path, json_output=True, stdout=output)
        self.assertEqual(plan_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(output.getvalue())["plan"], json.loads(plan_path.read_bytes()))
        with self.assertRaisesRegex(CommandError, "requires --apply-plan"):
            call_command("sync_teacher_identity_supplement", **args, apply=True, stdout=StringIO())
