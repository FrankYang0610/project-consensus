"""Finite old-seed selection is portable, identity-only, and fail-closed."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import importlib
import json
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, TestCase

from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from teachers.models import Teacher, TeacherSourceBinding, TeacherAppointmentEvidence
from teachers.services.teacher_legacy_seed import (
    CATALOG_FIELDS, FEATURE, NORMALIZER, load_historical_seed_files, normalize_legacy_seed,
)
from teachers.services.teacher_review import compile_teacher_review, prepare_reviewed_teacher_source
from teachers.services.teacher_source import PROFILE_FIELDS, TeacherSyncError, digest, load_teacher_source
from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers
from teachers.tests.test_teacher_sync import SourceMixin


class LegacySeedFixtureMixin:
    """One synthetic, explicitly reviewed resource; no live official requests."""
    def legacy_fixture(self, *, target=None, source_extra=None, more_rows=(), corroborating=None,
                       legacy_title="Honorary Professor (Example University)"):
        root = Path(self.directory.name)
        raw = {"name": "Prof Ada Example", "title": legacy_title,
               "dept_name": "Department of Computing", "photo": "https://www.polyu.edu.hk/comp/-/media/people/ada-example.jpg?width=220"}
        target = target or Teacher.objects.create(**normalize_legacy_seed(raw), office_hours="Retain administrator hours",
                                                   tags=["historical"], languages=["English"], years_experience=0)
        self.legacy_target = target
        rows = [{"name": "Prof Ada Example", "department": "School of Computing", "photo": raw["photo"],
                 "title": "New current title must not overwrite the old field", **(source_extra or {})}, *more_rows]
        source = self.source(rows)
        record = source.records[0]
        historical = {"teachers": [raw]}
        (root / "legacy.json").write_text(json.dumps(historical))
        inventory = [{"path": "legacy.json", "sha256": hashlib.sha256((root / "legacy.json").read_bytes()).hexdigest(),
                      "records": 1, "commit": "a" * 40}]
        excerpt = "Ada Example, Honorary Professor at Example University, official named person card. Synthetic test evidence."
        (root / "official.html").write_text(excerpt)
        evidence = [{"source_url": "https://www.polyu.edu.hk/comp/people/honorary/", "observed_at": "2026-10-24T00:00:00+00:00",
                     "excerpt": excerpt, "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(),
                     "reviewer_kind": "agent_investigated", "body_file": "official.html",
                     "body_sha256": hashlib.sha256((root / "official.html").read_bytes()).hexdigest()}]
        locator = {"file": "legacy.json", "row": 0, "raw_digest": digest(raw), "normalizer": NORMALIZER,
                   "corroborating_identifiers": corroborating or {}, "proof": {
                       "kind": "reviewed_official_resource_continuity_v1", "legacy_resource_url": raw["photo"],
                       "source_resource_url": record.fields["avatar_url"],
                       "identity_reason": "Reviewer compared the old complete affiliation and named resource against this exact official card."}}
        selector = {"file": record.file, "row": record.row, "source_key": record.source_key, "raw_digest": record.raw_digest,
                    "name": record.name, "department": record.department}
        common = {"target_legacy_seed": locator, "expected_existing_context": {field: getattr(target, field) for field in ("name", "email", "department")},
                  "source_selectors": [selector], "reason": "Finite historical record correspondence, binding and observation only.", "evidence": evidence}
        decisions = [{"action": "identity_reuse", **deepcopy(common)}]
        for field in PROFILE_FIELDS:
            decisions.append({"action": "field_hold", "field": field, "before_value": getattr(target, field),
                              "observed_candidates": [{"file": record.file, "row": record.row, "raw_digest": record.raw_digest,
                                                       "values": record.conflicts.get(field, [record.fields[field]] if field in record.fields else [])}],
                              **deepcopy(common)})
        return source, {"version": 3, "source_manifest_sha256": source.manifest_sha256,
                        "historical_seed_files": inventory, "decisions": decisions}

    def compile_legacy(self, source, review):
        _, records = load_historical_seed_files(review["historical_seed_files"], Path(self.directory.name))
        return compile_teacher_review(source, review, historical_seed_records=records)

    def prepare_legacy(self, source, review):
        root = Path(self.directory.name)
        (root / "review.json").write_text(json.dumps(review))
        self.prepare_count = getattr(self, "prepare_count", 0) + 1
        result = prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / f"prepared-{self.prepare_count}")
        return load_teacher_source(result["manifest"])


class HistoricalSeedPureTests(SourceMixin, SimpleTestCase):
    def test_mapper_agrees_with_unchanged_0002_for_fallback_and_truncation_edges(self):
        historical = importlib.import_module("teachers.migrations.0002_import_teachers_from_database")
        cases = [
            {"name": " Ada ", "grade": " Grade ", "education": " Degree ", "academic_and_professional_experience": " Work ",
             "photo": " ", "avatar_url": "must-not-use", "office": " ", "location": "must-not-use"},
            {"name": "n" * 105, "title": "t" * 310, "photo": "https://example.org/" + "a" * 220, "email": "e" * 260,
             "website": {"name": " w ", "url": " u "}, "orcid": {"id": "i" * 103, "url": "j" * 204}},
            {"name": "Ada", "website": "ignored", "orcid": "ignored", "scopus": None, "researcherid": {"id": " R "}},
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                expected = {field: value for field, value in historical._normalize_record(raw).items() if not field.startswith("rating_")}
                self.assertEqual(normalize_legacy_seed(raw), expected)
                self.assertEqual(set(expected), set(CATALOG_FIELDS))
        self.assertEqual(len(CATALOG_FIELDS), 21)
        self.assertFalse(any(field.startswith("rating_") for field in CATALOG_FIELDS))

    def test_empty_title_is_exact_projection_value_not_missing_identity_evidence(self):
        from teachers.services.teacher_legacy_seed import legacy_descriptor
        raw = {"name": "Ada Example", "title": "", "dept_name": "Department of Computing",
               "photo": "https://www.polyu.edu.hk/comp/ada-example.jpg"}
        projection = normalize_legacy_seed(raw)
        decision = {"target_legacy_seed": {"file": "old.json", "row": 0, "raw_digest": digest(raw),
                    "normalizer": NORMALIZER, "corroborating_identifiers": {}, "proof": {
                        "kind": "reviewed_official_resource_continuity_v1", "legacy_resource_url": raw["photo"],
                        "source_resource_url": raw["photo"], "identity_reason": "Reviewed named card and same unit."}},
                    "expected_existing_context": {k: projection[k] for k in ("name", "email", "department")},
                    "evidence": [{"body_file": "official.html", "body_sha256": "a" * 64,
                                  "reviewer_kind": "agent_investigated"}]}
        self.assertEqual(legacy_descriptor(decision, {("old.json", 0): raw})[1], projection)
        self.assertEqual(projection["title"], "")
        for field in ("name", "dept_name", "photo"):
            changed = {**raw, field: ""};stale = deepcopy(decision)
            stale["target_legacy_seed"]["raw_digest"] = digest(changed)
            with self.subTest(missing=field), self.assertRaisesRegex(TeacherSyncError, "nonempty"):
                legacy_descriptor(stale, {("old.json", 0): changed})
        for change in (lambda d: d["target_legacy_seed"]["proof"].update(source_resource_url=raw["photo"] + "/new"),
                       lambda d: d["evidence"].clear()):
            changed = deepcopy(decision);change(changed)
            with self.assertRaises(TeacherSyncError):legacy_descriptor(changed, {("old.json", 0): raw})

    def test_inventory_rejects_hash_count_path_symlink_and_false_integer(self):
        root = Path(self.directory.name)
        content = b'{"teachers":[{"name":"Ada"}]}'
        (root / "legacy.json").write_bytes(content)
        valid = {"path": "legacy.json", "sha256": hashlib.sha256(content).hexdigest(), "records": 1, "commit": "a" * 40}
        files, records = load_historical_seed_files([valid], root)
        self.assertEqual(records[("legacy.json", 0)]["name"], "Ada")
        self.assertEqual(files, (valid,))
        for change in ({"sha256": "b" * 64}, {"records": 2}, {"records": True}, {"path": "../legacy.json"}, {"commit": "ac0408d"}):
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):
                load_historical_seed_files([{**valid, **change}], root)
        with self.assertRaises(TeacherSyncError):
            load_historical_seed_files([valid, valid], root)
        for reserved in ("legacy.json", "LEGACY.JSON", "legacy.json/child"):
            with self.subTest(reserved=reserved), self.assertRaises(TeacherSyncError):
                load_historical_seed_files([valid], root, reserved_paths=(reserved,))
        (root / "alias.json").symlink_to(root / "legacy.json")
        with self.assertRaisesRegex(TeacherSyncError, "symbolic"):
            load_historical_seed_files([{**valid, "path": "alias.json"}], root)


class HistoricalSeedReviewTests(LegacySeedFixtureMixin, SourceMixin, TestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)

    def test_binding_only_repeat_preserves_every_teacher_field_and_rating_updates(self):
        source, review = self.legacy_fixture(source_extra={"email": "ada.current@polyu.edu.hk"})
        compiled = self.prepare_legacy(source, review)
        root = Path(self.directory.name)
        manifest = json.loads((root / "prepared-1/manifest.json").read_bytes())
        self.assertEqual(manifest["version"], 2)
        self.assertIn(FEATURE, manifest["required_features"])
        self.assertEqual(len(compiled.records), 1)
        self.assertEqual(len(compiled.historical_seed_records), 1)
        self.assertEqual((root / "legacy.json").read_bytes(), (root / "prepared-1/legacy.json").read_bytes())
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["counts"]["bindings_created"], 1)
        self.assertIn({"kind": "email", "value": "ada.current@polyu.edu.hk", "teacher_ids": []},
                      plan["payload"]["review_legacy_seed_state"][str(self.legacy_target.pk)]["identifier_owners"])
        # A later review count/rating must not invalidate the catalogue plan or
        # be restored to the original 0002 defaults.
        Teacher.objects.filter(pk=self.legacy_target.pk).update(rating_reviews_count=7, rating_overall=4.5, rating_grading="balanced")
        before = Teacher.objects.values().get(pk=self.legacy_target.pk)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(Teacher.objects.values().get(pk=self.legacy_target.pk), before)
        self.assertEqual(CatalogSyncChange.objects.filter(model_label="teachers.Teacher").count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 1)
        repeated = build_teacher_plan(compiled)
        for key in ("changes", "bindings", "observations"):
            self.assertEqual(repeated["payload"][key], [])
        synchronize_teachers(compiled, reviewed_plan=repeated)
        self.assertEqual(Teacher.objects.count(), 1)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 1)

    def test_empty_title_compile_apply_repeat_preserves_all_teacher_values(self):
        source, review = self.legacy_fixture(legacy_title="", source_extra={"email": "ada.current@polyu.edu.hk"})
        compiled = self.prepare_legacy(source, review);plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["review_legacy_seed_state"][str(self.legacy_target.pk)]["projection"]["title"], "")
        Teacher.objects.filter(pk=self.legacy_target.pk).update(rating_reviews_count=7, rating_overall=4.5)
        before = Teacher.objects.values().get(pk=self.legacy_target.pk)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(Teacher.objects.values().get(pk=self.legacy_target.pk), before)
        repeated = build_teacher_plan(compiled)
        for key in ("changes", "bindings", "observations"):self.assertEqual(repeated["payload"][key], [])
        synchronize_teachers(compiled, reviewed_plan=repeated)
        self.assertEqual(Teacher.objects.values().get(pk=self.legacy_target.pk), before)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 1)
        self.assertEqual(CatalogSyncChange.objects.filter(model_label="teachers.teacher").count(), 0)

    def test_empty_title_after_preview_change_refuses_stale_plan_then_retries(self):
        source, review = self.legacy_fixture(legacy_title="")
        compiled = self.prepare_legacy(source, review);plan = build_teacher_plan(compiled)
        Teacher.objects.filter(pk=self.legacy_target.pk).update(title="Administrator confirmed title")
        with self.assertRaisesRegex(TeacherSyncError, "absent, changed or not unique"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
        self.assertEqual(Teacher.objects.get(pk=self.legacy_target.pk).title, "Administrator confirmed title")
        Teacher.objects.filter(pk=self.legacy_target.pk).update(title="")
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)

    def test_empty_title_does_not_relax_resource_or_identifier_owner_vetoes(self):
        for conflict in ("existing_resource", "published_resource", "identifier_owner", "source_path"):
            with self.subTest(conflict=conflict):
                Teacher.objects.all().delete()
                extra = [{"name": "Different Person", "department": "Other unit",
                          "photo": "https://www.polyu.edu.hk/comp/-/media/people/ada-example.jpg?width=220"}] if conflict == "published_resource" else []
                source, review = self.legacy_fixture(legacy_title="", more_rows=extra,
                    corroborating={"email": "ada.evidence@polyu.edu.hk"})
                if conflict == "existing_resource":
                    Teacher.objects.create(name="Other Person", avatar_url=self.legacy_target.avatar_url)
                elif conflict == "identifier_owner":
                    Teacher.objects.create(name="Other Person", email="ada.evidence@polyu.edu.hk")
                elif conflict == "source_path":
                    for d in review["decisions"]:d["target_legacy_seed"]["proof"]["source_resource_url"] += "/changed"
                with self.assertRaises(TeacherSyncError):self.compile_legacy(source, review)
                self.assertEqual(CatalogSyncRun.objects.count(), 0)
                self.assertEqual(TeacherSourceBinding.objects.count(), 0)

    def test_portable_selector_does_not_require_original_database_uuid(self):
        source, review = self.legacy_fixture()
        original_id = self.legacy_target.pk
        values = {field: getattr(self.legacy_target, field) for field in (*CATALOG_FIELDS, "office_hours", "tags", "languages", "years_experience")}
        self.legacy_target.delete()
        replacement = Teacher.objects.create(**values)
        identities, fields = self.compile_legacy(source, review)
        self.assertNotEqual(replacement.pk, original_id)
        self.assertEqual({d["teacher_id"] for d in identities.values()}, {str(replacement.pk)})
        self.assertEqual(set(fields), {str(replacement.pk)})
        self.assertNotIn(str(original_id), json.dumps(review))

    def test_v2_or_missing_any_typed_hold_cannot_enable_legacy_mode(self):
        source, review = self.legacy_fixture()
        for change in (lambda r: r.update(version=2), lambda r: r["decisions"].pop(),
                       lambda r: r["decisions"][-1].update(action="field_choice", value="change"),
                       lambda r: next(d for d in r["decisions"] if d.get("field") == "years_experience").update(before_value=False)):
            changed = deepcopy(review)
            change(changed)
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):
                self.compile_legacy(source, changed)

    def test_compile_refuses_absent_changed_duplicate_and_bare_context_targets(self):
        source, review = self.legacy_fixture()
        original = self.legacy_target.title
        self.legacy_target.title = "Administrator changed title"
        self.legacy_target.save(update_fields=["title"])
        with self.assertRaisesRegex(TeacherSyncError, "absent, changed or not unique"):
            self.compile_legacy(source, review)
        self.legacy_target.title = original
        self.legacy_target.save(update_fields=["title"])
        Teacher.objects.create(**{field: getattr(self.legacy_target, field) for field in CATALOG_FIELDS})
        with self.assertRaisesRegex(TeacherSyncError, "not unique"):
            self.compile_legacy(source, review)

    def test_empty_corroborating_owner_is_sealed_and_later_ownership_refuses_apply(self):
        source, review = self.legacy_fixture(corroborating={"orcid": "0000-0001-2345-6789"})
        compiled = self.prepare_legacy(source, review)
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["review_legacy_seed_state"][str(self.legacy_target.pk)]["identifier_owners"],
                         [{"kind": "orcid", "value": "0000-0001-2345-6789", "teacher_ids": []}])
        Teacher.objects.create(name="Different Person", orcid_id="0000-0001-2345-6789")
        with self.assertRaisesRegex(TeacherSyncError, "another existing owner"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)

    def test_new_identical_projection_after_preview_refuses_apply(self):
        source, review = self.legacy_fixture()
        compiled = self.prepare_legacy(source, review)
        plan = build_teacher_plan(compiled)
        Teacher.objects.create(**{field: getattr(self.legacy_target, field) for field in CATALOG_FIELDS})
        with self.assertRaisesRegex(TeacherSyncError, "not unique"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)

    def test_personal_profile_other_context_guard_also_applies_to_seed_locator(self):
        source, review = self.legacy_fixture(source_extra={"profile_url": "https://www.polyu.edu.hk/comp/people/honorary/ada-example/"})
        compiled = self.prepare_legacy(source, review);plan = build_teacher_plan(compiled)
        other = Teacher.objects.create(name="Different Person")
        binding = TeacherSourceBinding.objects.create(namespace=source.namespace, relation_key=source.records[0].relation_key,
                                                     context_digest="0" * 64, teacher=other)
        for action in (lambda: self.compile_legacy(source, review), lambda: build_teacher_plan(compiled),
                       lambda: synchronize_teachers(compiled, reviewed_plan=plan)):
            with self.assertRaisesRegex(TeacherSyncError, "personal profile binding"):
                action()
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        TeacherSourceBinding.objects.filter(pk=binding.pk).update(teacher=self.legacy_target)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(build_teacher_plan(compiled)["payload"]["bindings"], [])

    def test_nonhistorical_profile_hold_drift_is_rejected(self):
        source, review = self.legacy_fixture()
        compiled = self.prepare_legacy(source, review)
        plan = build_teacher_plan(compiled)
        Teacher.objects.filter(pk=self.legacy_target.pk).update(office_hours="New administrator decision")
        with self.assertRaises(TeacherSyncError):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        self.assertEqual(Teacher.objects.get(pk=self.legacy_target.pk).office_hours, "New administrator decision")

    def test_source_or_corroborating_owner_cannot_be_cleared_by_review(self):
        for kind in ("source", "corroborating"):
            with self.subTest(kind=kind):
                Teacher.objects.all().delete()
                kwargs = {"source_extra": {"email": "shared@polyu.edu.hk"}} if kind == "source" else {"corroborating": {"email": "shared@polyu.edu.hk"}}
                source, review = self.legacy_fixture(**kwargs)
                Teacher.objects.create(name="Other Person", email="shared@polyu.edu.hk")
                with self.assertRaisesRegex(TeacherSyncError, "another existing owner"):
                    self.compile_legacy(source, review)

    def test_shared_existing_or_published_resource_rejects_identity(self):
        source, review = self.legacy_fixture()
        Teacher.objects.create(name="Other Person", avatar_url=self.legacy_target.avatar_url + "&width=1")
        with self.assertRaisesRegex(TeacherSyncError, "shared by another existing"):
            self.compile_legacy(source, review)
        Teacher.objects.exclude(pk=self.legacy_target.pk).delete()
        source, review = self.legacy_fixture(target=self.legacy_target, more_rows=[{
            "name": "Different Person", "department": "Other unit", "avatar_url": self.legacy_target.avatar_url}])
        with self.assertRaisesRegex(TeacherSyncError, "conflicting published person"):
            self.compile_legacy(source, review)

    def test_shared_profile_and_binding_conflict_reject_even_explicit_review(self):
        profile = "https://www.polyu.edu.hk/comp/people/"
        source, review = self.legacy_fixture(source_extra={"profile_url": profile}, more_rows=[{
            "name": "Other Person", "department": "Other unit", "profile_url": profile}])
        with self.assertRaisesRegex(TeacherSyncError, "conflicting published owners"):
            self.compile_legacy(source, review)
        source, review = self.legacy_fixture(target=self.legacy_target)
        other = Teacher.objects.create(name="Other Person")
        record = source.records[0]
        TeacherSourceBinding.objects.create(namespace=source.namespace, relation_key=record.relation_key,
            context_digest=record.context_digest, binding_kind="profile", teacher=other, evidence={})
        with self.assertRaisesRegex(TeacherSyncError, "binding points to another"):
            self.compile_legacy(source, review)

    def test_old_strong_identifiers_and_undocumented_or_unrelated_resources_refused(self):
        source, review = self.legacy_fixture()
        changes = [
            lambda d: d.update(target_identifiers={"email": "new@polyu.edu.hk"}),
            lambda d: d["target_legacy_seed"].update(raw_digest="b" * 64),
            lambda d: d["target_legacy_seed"].update(row=True),
            lambda d: d["target_legacy_seed"]["proof"].update(source_resource_url="https://www.polyu.edu.hk/other-person.jpg"),
            lambda d: d["target_legacy_seed"]["proof"].update(identity_reason=""),
            lambda d: d["evidence"][0].pop("body_file"),
        ]
        for change in changes:
            changed = deepcopy(review)
            change(changed["decisions"][0])
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):
                self.compile_legacy(source, changed)
        root = Path(self.directory.name)
        raw = json.loads((root / "legacy.json").read_bytes())["teachers"][0]
        for field, value in (("email", "old@polyu.edu.hk"), ("profile_url", "https://www.polyu.edu.hk/comp/ada")):
            changed = deepcopy(raw)
            changed[field] = value
            decision = deepcopy(review["decisions"][0])
            decision["target_legacy_seed"]["raw_digest"] = digest(changed)
            from teachers.services.teacher_legacy_seed import legacy_descriptor
            with self.subTest(field=field), self.assertRaisesRegex(TeacherSyncError, "requires empty old strong identifiers"):
                legacy_descriptor(decision, {("legacy.json", 0): changed})

    def test_compiled_attachment_tamper_and_capability_downgrade_fail_before_database_reads(self):
        source, review = self.legacy_fixture()
        self.prepare_legacy(source, review)
        root = Path(self.directory.name) / "prepared-1"
        original = json.loads((root / "manifest.json").read_bytes())
        for change in ({"version": 1}, {"required_features": []}, {"historical_seed_files": []}):
            (root / "manifest.json").write_text(json.dumps({**original, **change}))
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):
                load_teacher_source(root / "manifest.json")
        (root / "manifest.json").write_text(json.dumps(original))
        with mock.patch("teachers.services.teacher_source.REVIEW_FEATURES", frozenset({"review_target_bindings_v1", "review_before_value_v1"})):
            with self.assertRaisesRegex(TeacherSyncError, "supported review features"):
                load_teacher_source(root / "manifest.json")
        (root / "legacy.json").write_text('{"teachers": []}')
        with self.assertRaisesRegex(TeacherSyncError, "hash differs"):
            load_teacher_source(root / "manifest.json")

    def test_same_teacher_cannot_receive_different_historical_locators_or_ordinary_choice(self):
        source, review = self.legacy_fixture()
        identities, fields = self.compile_legacy(source, review)
        from teachers.services.teacher_legacy_seed import validate_legacy_holds
        changed = deepcopy(identities)
        other = deepcopy(next(iter(changed.values())))
        other["target_legacy_seed"]["file"] = "another-old-file.json"
        changed["new-context"] = other
        with self.assertRaisesRegex(TeacherSyncError, "Multiple historical seed locators"):
            validate_legacy_holds(changed, fields)
        changed = deepcopy(fields)
        changed[str(self.legacy_target.pk)]["office_hours"] = {"value": "change", "target_identifiers": {"email": "new@polyu.edu.hk"}}
        with self.assertRaisesRegex(TeacherSyncError, "cannot mix ordinary"):
            validate_legacy_holds(identities, changed)

    def test_failure_during_binding_creation_rolls_back_and_safe_retry_succeeds(self):
        source, review = self.legacy_fixture()
        compiled = self.prepare_legacy(source, review)
        plan = build_teacher_plan(compiled)
        with mock.patch("teachers.services.teacher_sync.record_change", side_effect=RuntimeError("injected journal failure")):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 0)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)

    def test_legacy_batch_refuses_ordinary_target_profile_updates_before_any_write(self):
        other = Teacher.objects.create(name="Other Existing Person", email="ordinary@polyu.edu.hk", title="Preserved ordinary title")
        ordinary = {"name": other.name, "email": other.email, "title": "Proposed ordinary title"}
        source, review = self.legacy_fixture(more_rows=[ordinary])
        compiled = self.prepare_legacy(source, review)
        before = list(Teacher.objects.order_by("pk").values())
        with self.assertRaisesRegex(TeacherSyncError, "batch cannot contain any Teacher profile updates"):
            build_teacher_plan(compiled)
        with self.assertRaisesRegex(TeacherSyncError, "batch cannot contain any Teacher profile updates"):
            synchronize_teachers(compiled, reviewed_plan={"payload": {}})
        self.assertEqual(list(Teacher.objects.order_by("pk").values()), before)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
        # The same ordinary update remains supported in its own non-legacy batch.
        ordinary_source = self.source([ordinary])
        ordinary_plan = build_teacher_plan(ordinary_source)
        self.assertEqual(ordinary_plan["payload"]["counts"]["teacher_updated"], 1)
        synchronize_teachers(ordinary_source, reviewed_plan=ordinary_plan)
        other.refresh_from_db()
        self.assertEqual(other.title, "Proposed ordinary title")

    def test_external_corroborating_urls_and_aliases_cannot_hide_existing_bare_id_owners(self):
        examples = {
            "orcid": ("0000-0001-2345-6789", "https://orcid.org/0000-0001-2345-6789", "ORCID:0000-0001-2345-6789"),
            "scopus": ("12345678901", "https://www.scopus.com/authid/detail.uri?authorId=12345678901", "012345678901"),
            "researcherid": ("AAB-1234-2020", "https://www.webofscience.com/wos/author/record/AAB-1234-2020", "aab-1234-2020"),
        }
        for kind, (bare, url, alias) in examples.items():
            Teacher.objects.all().delete()
            source, review = self.legacy_fixture(corroborating={kind: bare})
            Teacher.objects.create(name="Existing external ID owner", **{f"{kind}_id": bare})
            with self.subTest(kind=kind, form="bare"), self.assertRaisesRegex(TeacherSyncError, "another existing owner"):
                self.compile_legacy(source, review)
            for value in (url, alias):
                changed = deepcopy(review)
                for decision in changed["decisions"]:
                    decision["target_legacy_seed"]["corroborating_identifiers"][kind] = value
                with self.subTest(kind=kind, form=value), self.assertRaisesRegex(TeacherSyncError, "canonical bare identifier"):
                    self.compile_legacy(source, changed)

    def test_other_source_photo_conflict_cannot_hide_shared_target_resource(self):
        other = {"name": "Different Published Person", "department": "Other unit",
                 "avatar_url": "https://www.polyu.edu.hk/people/other-person.jpg"}
        source, review = self.legacy_fixture(more_rows=[other])
        compiled = self.prepare_legacy(source, review)
        plan = build_teacher_plan(compiled)
        root = Path(self.directory.name)
        rows = json.loads((root / "teachers.json").read_bytes())["teachers"]
        rows[1]["photo"] = self.legacy_target.avatar_url
        conflicting = self.source(rows)
        self.assertEqual(len(conflicting.records[1].conflicts["avatar_url"]), 2)
        review["source_manifest_sha256"] = conflicting.manifest_sha256
        with self.assertRaisesRegex(TeacherSyncError, "conflicting published person owners"):
            self.compile_legacy(conflicting, review)
        # Revalidate the same compiled target guards against a changed unrelated
        # source row; neither dry-run nor the locked fresh apply may ignore it.
        changed_compiled = replace(compiled, records=conflicting.records)
        with self.assertRaisesRegex(TeacherSyncError, "conflicting published person owners"):
            build_teacher_plan(changed_compiled)
        with self.assertRaisesRegex(TeacherSyncError, "conflicting published person owners"):
            synchronize_teachers(changed_compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
