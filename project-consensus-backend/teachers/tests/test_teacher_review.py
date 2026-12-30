"""Portable review safety: target resolution is separate from source approval."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.core.management.base import CommandError

from core.catalog_sync import database_identity
from core.models import CatalogDatabaseIdentity, CatalogSyncChange
from teachers.models import Teacher, TeacherSourceBinding, TeacherAppointmentEvidence
from teachers.services.teacher_source import TeacherSyncError, load_teacher_source
from teachers.services.teacher_sync import build_teacher_plan
from teachers.services.teacher_sync import synchronize_teachers
from teachers.services.teacher_review import compile_teacher_review, prepare_reviewed_teacher_source
from teachers.tests.test_teacher_sync import SourceMixin


class CompiledTeacherBodyLoadingTests(SourceMixin, SimpleTestCase):
    """Sync input integrity can be checked without opening a database."""
    def body_source(self):
        root = Path(self.directory.name)
        body = b"Frozen official body"
        (root / "body.html").write_bytes(body)
        item = {"body_file": "body.html", "body_sha256": hashlib.sha256(body).hexdigest()}
        return self.source([{"name": "Ada Example", "department": "Science"}],
            field_decisions={"example-target": {"biography": {"evidence": [item]}}},
            evidence_body_files=[{"path": item["body_file"], "sha256": item["body_sha256"]}])

    def test_loading_requires_sealed_body_inventory_and_unchanged_body(self):
        self.body_source()
        root = Path(self.directory.name)
        manifest_path = root / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        for edit in ({"evidence_body_files": []}, {"evidence_body_files": [{"path": "body.html", "sha256": "a" * 64}]}):
            manifest_path.write_text(json.dumps({**manifest, **edit}))
            with self.subTest(edit=edit), self.assertRaisesRegex(TeacherSyncError, "inventory differs"):
                load_teacher_source(manifest_path)
        missing = deepcopy(manifest)
        missing.pop("evidence_body_files")
        manifest_path.write_text(json.dumps(missing))
        with self.assertRaisesRegex(TeacherSyncError, "inventory differs"):
            load_teacher_source(manifest_path)
        manifest_path.write_text(json.dumps(manifest))
        (root / "body.html").unlink()
        with self.assertRaisesRegex(TeacherSyncError, "absent"):
            load_teacher_source(manifest_path)

    def test_loading_refuses_body_symlink_and_preserves_excerpt_only_compatibility(self):
        self.body_source()
        root = Path(self.directory.name)
        content = (root / "body.html").read_bytes()
        (root / "body.html").unlink()
        (root / "real.html").write_bytes(content)
        (root / "body.html").symlink_to(root / "real.html")
        with self.assertRaisesRegex(TeacherSyncError, "symbolic"):
            load_teacher_source(root / "manifest.json")
        source = self.source([{"name": "Ada Example", "department": "Science"}],
            field_decisions={"example-target": {"biography": {"evidence": [{"excerpt": "Legacy reviewed excerpt"}]}}})
        self.assertEqual(len(source.records), 1)

    def receipt_source(self, *, declared_hash=True):
        self.body_source()
        root = Path(self.directory.name)
        receipt = {"body_file": "body.html", "body_sha256": hashlib.sha256((root / "body.html").read_bytes()).hexdigest(),
                   "observed_at": "2026-10-07T06:00:00+00:00", "http_status": 200}
        (root / "receipt.json").write_text(json.dumps(receipt))
        receipt_sha = hashlib.sha256((root / "receipt.json").read_bytes()).hexdigest()
        manifest_path = root / "manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        item = manifest["field_decisions"]["example-target"]["biography"]["evidence"][0]
        item["receipt_file"] = "receipt.json"
        if declared_hash:
            item["receipt_sha256"] = receipt_sha
        manifest["evidence_receipt_files"] = [{"path": "receipt.json", "sha256": receipt_sha}]
        manifest_path.write_text(json.dumps(manifest))
        load_teacher_source(manifest_path)
        return root, manifest

    def test_loading_requires_exact_receipt_inventory_even_for_legacy_unhashed_refs(self):
        root, original = self.receipt_source(declared_hash=False)
        for inventory in ([], [{"path": "receipt.json", "sha256": "a" * 64}],
                          original["evidence_receipt_files"] + [{"path": "extra.json", "sha256": "a" * 64}]):
            changed = {**original, "evidence_receipt_files": inventory}
            (root / "manifest.json").write_text(json.dumps(changed))
            with self.subTest(inventory=inventory), self.assertRaises(TeacherSyncError):
                load_teacher_source(root / "manifest.json")
        missing = deepcopy(original)
        missing.pop("evidence_receipt_files")
        (root / "manifest.json").write_text(json.dumps(missing))
        with self.assertRaisesRegex(TeacherSyncError, "inventory differs"):
            load_teacher_source(root / "manifest.json")
        (root / "manifest.json").write_text(json.dumps(original))
        receipt = json.loads((root / "receipt.json").read_text())
        (root / "receipt.json").write_text(json.dumps({**receipt, "http_status": 404}))
        with self.assertRaisesRegex(TeacherSyncError, "receipt hash differs"):
            load_teacher_source(root / "manifest.json")

    def test_loading_refuses_missing_or_symlink_receipts_and_bad_body_coupling(self):
        root, manifest = self.receipt_source()
        receipt_bytes = (root / "receipt.json").read_bytes()
        (root / "receipt.json").unlink()
        with self.assertRaisesRegex(TeacherSyncError, "absent"):
            load_teacher_source(root / "manifest.json")
        (root / "real-receipt.json").write_bytes(receipt_bytes)
        (root / "receipt.json").symlink_to(root / "real-receipt.json")
        with self.assertRaisesRegex(TeacherSyncError, "symbolic"):
            load_teacher_source(root / "manifest.json")
        (root / "receipt.json").unlink()
        receipt = json.loads(receipt_bytes)
        (root / "receipt.json").write_text(json.dumps({**receipt, "body_sha256": "a" * 64}))
        changed_sha = hashlib.sha256((root / "receipt.json").read_bytes()).hexdigest()
        manifest["evidence_receipt_files"][0]["sha256"] = changed_sha
        manifest["field_decisions"]["example-target"]["biography"]["evidence"][0]["receipt_sha256"] = changed_sha
        (root / "manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(TeacherSyncError, "different bodies"):
            load_teacher_source(root / "manifest.json")


class PortableTeacherReviewTests(SourceMixin, TestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Cong Example", email="cong.example@polyu.edu.hk", department="Science", profile_url="https://www.polyu.edu.hk/ls/old/")

    def source_and_review(self, **extra):
        source = self.source([{"name": "Prof Cong Example", "email": "cong.example@polyu.edu.hk", "department": "Science", "profile_url": "https://www.polyu.edu.hk/ls/person/", **extra}])
        record = source.records[0]
        excerpt = "Cong Example; cong.example@polyu.edu.hk; synthetic official test evidence."
        evidence = {"source_url": record.fields["profile_url"], "observed_at": "2026-10-05T06:00:00+00:00", "excerpt": excerpt,
                    "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(), "reviewer_kind": "agent_investigated"}
        decision = {"action": "field_choice", "field": "profile_url", "value": record.fields["profile_url"], "reason": "Explicit synthetic evidence review of personal profile.",
                    "target_identifiers": {"email": self.teacher.email}, "source_selectors": [{"file": record.file, "row": record.row,
                    "source_key": record.source_key, "raw_digest": record.raw_digest, "name": record.name, "department": record.department}],
                    "observed_candidates": [{"file": record.file, "row": record.row, "raw_digest": record.raw_digest, "values": [record.fields["profile_url"]]}], "evidence": [evidence]}
        review = {"version": 1, "source_manifest_sha256": source.manifest_sha256, "decisions": [decision]}
        return source, review

    def test_compiler_reads_only_and_prepared_source_is_immutable_target_bound(self):
        source, review = self.source_and_review()
        root = Path(self.directory.name)
        review_path = root / "review.json"
        review_path.write_text(json.dumps(review))
        original_bytes = (root / "manifest.json").read_bytes()
        original_teacher = Teacher.objects.values().get(pk=self.teacher.pk)
        result = prepare_reviewed_teacher_source(root / "manifest.json", review_path, root / "prepared")
        compiled = load_teacher_source(result["manifest"])
        self.assertEqual(compiled.compiled_database_identity, database_identity())
        self.assertEqual(compiled.field_decisions[str(self.teacher.pk)]["profile_url"]["value"], source.records[0].fields["profile_url"])
        self.assertEqual((root / "manifest.json").read_bytes(), original_bytes)
        self.assertEqual(Teacher.objects.values().get(pk=self.teacher.pk), original_teacher)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 0)
        self.assertEqual((root / "prepared/manifest.json").stat().st_mode & 0o777, 0o600)
        with self.assertRaisesRegex(TeacherSyncError, "already exists"):
            prepare_reviewed_teacher_source(root / "manifest.json", review_path, root / "prepared")
        with mock.patch.dict(os.environ, {"CATALOG_TARGET_REALM": "another-restored-target"}):
            with self.assertRaisesRegex(TeacherSyncError, "another database"):
                build_teacher_plan(compiled)

    def test_identifier_disagreement_and_duplicate_owners_block_compilation(self):
        source, review = self.source_and_review()
        other = Teacher.objects.create(name="Other Person", email="other@polyu.edu.hk", department="Science", orcid_id="0000-0000-0000-0002")
        review["decisions"][0]["target_identifiers"]["orcid"] = other.orcid_id
        with self.assertRaisesRegex(TeacherSyncError, "do not agree"):
            compile_teacher_review(source, review)
        review["decisions"][0]["target_identifiers"].pop("orcid")
        Teacher.objects.create(name="Duplicate Owner", email=self.teacher.email, department="Another Unit")
        with self.assertRaisesRegex(TeacherSyncError, "duplicate email"):
            compile_teacher_review(source, review)

    def test_prepared_source_preserves_body_bytes_and_sync_load_rejects_damage(self):
        source, review = self.source_and_review()
        root = Path(self.directory.name)
        body = b"<html>Frozen evidence byte preservation</html>\r\n"
        relative = "evidence/official.html"
        (root / relative).parent.mkdir()
        (root / relative).write_bytes(body)
        review["decisions"][0]["evidence"][0].update(body_file=relative, body_sha256=hashlib.sha256(body).hexdigest())
        (root / "review.json").write_text(json.dumps(review))
        result = prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / "prepared")
        manifest = Path(result["manifest"])
        compiled = load_teacher_source(manifest)
        self.assertEqual((manifest.parent / relative).read_bytes(), body)
        self.assertEqual((manifest.parent / relative).stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(manifest.read_bytes())["evidence_body_files"], [{"path": relative, "sha256": hashlib.sha256(body).hexdigest()}])
        self.assertEqual(result["evidence_validation"], {"body_references": 1, "body_files": 1, "excerpt_only_references": 0})
        self.assertEqual(compiled.field_decisions[str(self.teacher.pk)]["profile_url"]["evidence"], review["decisions"][0]["evidence"])
        self.assertEqual(Teacher.objects.get(pk=self.teacher.pk).profile_url, "https://www.polyu.edu.hk/ls/old/")
        (manifest.parent / relative).write_bytes(b"Damaged after compilation")
        with self.assertRaisesRegex(TeacherSyncError, "body hash differs"):
            load_teacher_source(manifest)

    def test_absent_declared_body_refuses_before_target_compilation(self):
        _, review = self.source_and_review()
        root = Path(self.directory.name)
        review["decisions"][0]["evidence"][0].update(body_file="absent.html", body_sha256="a" * 64)
        (root / "review.json").write_text(json.dumps(review))
        with mock.patch("teachers.services.teacher_review.compile_teacher_review") as compile_review:
            with self.assertRaisesRegex(TeacherSyncError, "absent"):
                prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / "prepared")
        compile_review.assert_not_called()
        self.assertFalse((root / "prepared").exists())

    def test_body_drift_during_compilation_never_publishes_output(self):
        _, review = self.source_and_review()
        root = Path(self.directory.name)
        body = root / "official.html"
        body.write_bytes(b"Before")
        review["decisions"][0]["evidence"][0].update(body_file=body.name, body_sha256=hashlib.sha256(body.read_bytes()).hexdigest())
        (root / "review.json").write_text(json.dumps(review))
        original_compile = compile_teacher_review
        def changing_compile(*args, **kwargs):
            result = original_compile(*args, **kwargs)
            body.write_bytes(b"After")
            return result
        with mock.patch("teachers.services.teacher_review.compile_teacher_review", side_effect=changing_compile):
            with self.assertRaisesRegex(TeacherSyncError, "body changed"):
                prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / "prepared")
        self.assertFalse((root / "prepared").exists())
        self.assertFalse(list(root.glob(".teacher-review-*")))

    def reviewed_receipt(self):
        source, review = self.source_and_review()
        root = Path(self.directory.name)
        body = root / "official.html"
        body.write_bytes(b"Exact frozen official response")
        item = review["decisions"][0]["evidence"][0]
        item.update(body_file=body.name, body_sha256=hashlib.sha256(body.read_bytes()).hexdigest(), receipt_file="receipt.json")
        receipt = {"body_file": body.name, "body_sha256": item["body_sha256"],
                   "source_url": item["source_url"], "observed_at": item["observed_at"], "http_status": 200}
        (root / "receipt.json").write_text(json.dumps(receipt))
        (root / "review.json").write_text(json.dumps(review))
        return source, review, root

    def test_original_receipt_copy_and_compiled_inventory_are_byte_exact(self):
        _, review, root = self.reviewed_receipt()
        original = (root / "receipt.json").read_bytes()
        result = prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / "prepared")
        manifest = json.loads(Path(result["manifest"]).read_text())
        self.assertEqual((root / "prepared/receipt.json").read_bytes(), original)
        self.assertEqual(manifest["evidence_receipt_files"], [{"path": "receipt.json", "sha256": hashlib.sha256(original).hexdigest()}])
        self.assertEqual(result["receipt_evidence_validation"]["receipt_legacy_unhashed_references"], 1)
        self.assertNotIn("receipt_sha256", review["decisions"][0]["evidence"][0])
        self.assertEqual(json.loads((root / "review.json").read_text()), review)
        (root / "prepared/receipt.json").write_text("Changed after compilation")
        with self.assertRaisesRegex(TeacherSyncError, "receipt hash differs"):
            load_teacher_source(root / "prepared/manifest.json")

    def test_missing_receipt_refuses_before_target_compilation(self):
        _, _, root = self.reviewed_receipt()
        (root / "receipt.json").unlink()
        with mock.patch("teachers.services.teacher_review.compile_teacher_review") as compile_review:
            with self.assertRaisesRegex(TeacherSyncError, "absent"):
                prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / "prepared")
        compile_review.assert_not_called()
        self.assertFalse((root / "prepared").exists())

    def test_receipt_drift_during_compilation_never_publishes_output(self):
        _, _, root = self.reviewed_receipt()
        original_compile = compile_teacher_review
        def changing_compile(*args, **kwargs):
            result = original_compile(*args, **kwargs)
            (root / "receipt.json").write_text("Changed during target compilation")
            return result
        with mock.patch("teachers.services.teacher_review.compile_teacher_review", side_effect=changing_compile):
            with self.assertRaisesRegex(TeacherSyncError, "receipt changed"):
                prepare_reviewed_teacher_source(root / "manifest.json", root / "review.json", root / "prepared")
        self.assertFalse((root / "prepared").exists())
        self.assertFalse(list(root.glob(".teacher-review-*")))

    def test_stale_or_missing_source_and_candidate_values_refuse(self):
        source, base = self.source_and_review()
        variants = []
        review = deepcopy(base); review["source_manifest_sha256"] = "stale"; variants.append(review)
        review = deepcopy(base); review["decisions"][0]["source_selectors"][0]["raw_digest"] = "stale"; variants.append(review)
        review = deepcopy(base); review["decisions"][0]["observed_candidates"][0]["values"] = ["unreviewed"]; variants.append(review)
        review = deepcopy(base); review["decisions"][0]["source_selectors"][0]["department"] = "Another Unit"; variants.append(review)
        for review in variants:
            with self.subTest(review=review), self.assertRaises(TeacherSyncError):
                compile_teacher_review(source, review)

    def test_choice_cannot_borrow_another_appointment_value(self):
        _, review = self.source_and_review()
        decision = review["decisions"][0]
        first = {"name": "Prof Cong Example", "email": self.teacher.email,
                 "department": "Science", "profile_url": decision["value"]}
        second = {**first, "department": "Other", "profile_url": "https://www.polyu.edu.hk/other/cong/"}
        source = self.source([first, second])
        review["source_manifest_sha256"] = source.manifest_sha256
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["changes"][0]["after"]["profile_url"], first["profile_url"])

        decision["value"] = second["profile_url"]
        with self.assertRaisesRegex(TeacherSyncError, "reviewed source rows"):
            compile_teacher_review(source, review)
        fields[str(self.teacher.pk)]["profile_url"]["value"] = second["profile_url"]
        with self.assertRaisesRegex(TeacherSyncError, "does not select a source value"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertFalse(TeacherSourceBinding.objects.exists())
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.profile_url, "https://www.polyu.edu.hk/ls/old/")

    def test_guarded_fields_reuse_the_loaded_teacher_snapshot(self):
        source, review = self.source_and_review(title="New title")
        choice = review["decisions"][0]
        choice["before_value"] = self.teacher.profile_url
        hold = deepcopy(choice)
        hold.update(action="field_hold", field="title", before_value=self.teacher.title)
        hold.pop("value")
        hold["observed_candidates"][0]["values"] = ["New title"]
        review["decisions"].append(hold)
        with mock.patch("teachers.services.teacher_review.ensure_catalog_ready"), self.assertNumQueries(1):
            _, fields = compile_teacher_review(source, review)
        self.assertTrue(fields[str(self.teacher.pk)]["title"]["retain"])

    def test_unreviewed_or_broken_evidence_does_not_become_override(self):
        source, base = self.source_and_review()
        variants = []
        for changes in ({"reviewer_kind": "automatic_rule"}, {"source_url": "https://example.org/person"},
                        {"excerpt_sha256": "stale"}, {"observed_at": "2026-10-05T06:00:00"}):
            review = deepcopy(base); review["decisions"][0]["evidence"][0].update(changes); variants.append(review)
        for review in variants:
            with self.subTest(review=review), self.assertRaises(TeacherSyncError):
                compile_teacher_review(source, review)

    def test_compiler_refuses_uuid_decisions_from_previous_target(self):
        source, review = self.source_and_review()
        for change in ({"compiled_database_identity": "old-target"}, {"identity_decisions": {"source": {"teacher_id": str(self.teacher.pk)}}}):
            with self.subTest(change=change), self.assertRaisesRegex(TeacherSyncError, "previous target"):
                compile_teacher_review(replace(source, **change), review)

    def test_identity_decisions_reject_multi_raw_shared_context(self):
        source, review = self.source_and_review()
        same_context = replace(source.records[0], row=1, raw_digest="different-raw")
        source = replace(source, records=(source.records[0], same_context))
        review["decisions"][0]["action"] = "identity_reuse"
        with self.assertRaisesRegex(TeacherSyncError, "multiple raw records"):
            compile_teacher_review(source, review)

    def duplicate_identity_review(self):
        source, review = self.source_and_review()
        duplicate = replace(source.records[0], row=1)
        source = replace(source, records=(*source.records, duplicate))
        decision = review["decisions"][0]
        decision["action"] = "identity_reuse"
        second = deepcopy(decision["source_selectors"][0])
        second["row"] = 1
        decision["source_selectors"].append(second)
        return source, review

    def test_one_reviewed_decision_collapses_exact_duplicate_occurrences_only(self):
        source, review = self.duplicate_identity_review()
        before = list(Teacher.objects.order_by("id").values())
        identities, fields = compile_teacher_review(source, review)
        self.assertEqual(len(identities), 1)
        self.assertEqual(identities[source.records[0].source_key]["teacher_id"], str(self.teacher.pk))
        self.assertEqual(len(review["decisions"][0]["source_selectors"]), 2)
        self.assertEqual(fields, {})
        self.assertEqual(list(Teacher.objects.order_by("id").values()), before)

    def test_duplicate_selector_cannot_hide_an_invalid_second_source_selector(self):
        source, review = self.duplicate_identity_review()
        for change in ({"raw_digest": "unreviewed"}, {"name": "Another Person"}, {"row": 99}):
            modified = deepcopy(review)
            modified["decisions"][0]["source_selectors"][1].update(change)
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):
                compile_teacher_review(source, modified)

    def test_duplicate_context_with_changed_raw_content_is_rejected_even_if_not_selected(self):
        source, review = self.duplicate_identity_review()
        changed = replace(source.records[1], raw_digest="different-reviewed-body")
        source = replace(source, records=(source.records[0], changed))
        review["decisions"][0]["source_selectors"] = review["decisions"][0]["source_selectors"][:1]
        with self.assertRaisesRegex(TeacherSyncError, "multiple raw records"):
            compile_teacher_review(source, review)

    def test_separate_decisions_cannot_reassign_same_source_context(self):
        source, review = self.duplicate_identity_review()
        other = Teacher.objects.create(name="Other Person", email="other@polyu.edu.hk", department="Science")
        second = deepcopy(review["decisions"][0])
        second["target_identifiers"] = {"email": other.email}
        review["decisions"].append(second)
        with self.assertRaisesRegex(TeacherSyncError, "Duplicate portable identity decision"):
            compile_teacher_review(source, review)

    def test_duplicate_and_protected_field_choices_refuse(self):
        source, review = self.source_and_review()
        review["decisions"].append(deepcopy(review["decisions"][0]))
        with self.assertRaisesRegex(TeacherSyncError, "Duplicate portable field"):
            compile_teacher_review(source, review)
        review["decisions"].pop(); review["decisions"][0]["field"] = "email"
        with self.assertRaisesRegex(TeacherSyncError, "permitted profile field"):
            compile_teacher_review(source, review)

    def legacy_review(self):
        source, review = self.source_and_review()
        other = Teacher.objects.create(name="Cong Example Historical", email=self.teacher.email, department="Research Centre")
        context = lambda teacher: {field: getattr(teacher, field) for field in ("name", "email", "department")}
        decision = review["decisions"][0]
        decision["expected_existing_context"] = context(self.teacher)
        decision["identifier_owner_contexts"] = {"email": [context(other), context(self.teacher)]}
        return source, review, other

    def test_complete_legacy_context_retains_duplicate_entities_and_target(self):
        source, review, other = self.legacy_review()
        before = list(Teacher.objects.order_by("id").values())
        identities, fields = compile_teacher_review(source, review)
        self.assertEqual(identities, {})
        self.assertEqual(set(fields), {str(self.teacher.pk)})
        self.assertNotIn(str(other.pk), fields)
        self.assertEqual(list(Teacher.objects.order_by("id").values()), before)

    def test_missing_or_changed_legacy_owner_context_refuses(self):
        source, base, other = self.legacy_review()
        for edit in ("missing_owner", "changed_owner", "missing_kind", "unexpected_kind", "missing_context"):
            review = deepcopy(base)
            decision = review["decisions"][0]
            if edit == "missing_owner":
                decision["identifier_owner_contexts"]["email"].pop()
            elif edit == "changed_owner":
                decision["identifier_owner_contexts"]["email"][0]["department"] = "Stale Unit"
            elif edit == "missing_kind":
                decision["identifier_owner_contexts"] = {}
            elif edit == "unexpected_kind":
                decision["identifier_owner_contexts"]["orcid"] = []
            else:
                decision["expected_existing_context"].pop("email")
            with self.subTest(edit=edit), self.assertRaises(TeacherSyncError):
                compile_teacher_review(source, review)
        other.department = "Changed Unit"
        other.save(update_fields=["department"])
        with self.assertRaisesRegex(TeacherSyncError, "owner contexts differ"):
            compile_teacher_review(source, base)

    def test_duplicate_context_and_contradictory_unique_identifier_refuse(self):
        source, review, other = self.legacy_review()
        other.orcid_id = "0000-0000-0000-0002"
        other.save(update_fields=["orcid_id"])
        review["decisions"][0]["target_identifiers"]["orcid"] = other.orcid_id
        with self.assertRaisesRegex(TeacherSyncError, "contradicts"):
            compile_teacher_review(source, review)
        review["decisions"][0]["target_identifiers"].pop("orcid")
        Teacher.objects.create(name=self.teacher.name, email=self.teacher.email, department=self.teacher.department)
        with self.assertRaisesRegex(TeacherSyncError, "exactly one"):
            compile_teacher_review(source, review)

    def test_context_without_existing_strong_owner_is_not_name_matching(self):
        source, review, _ = self.legacy_review()
        review["decisions"][0]["target_identifiers"] = {"email": "absent@polyu.edu.hk"}
        review["decisions"][0]["identifier_owner_contexts"] = {}
        with self.assertRaisesRegex(TeacherSyncError, "strongly identified"):
            compile_teacher_review(source, review)

    def test_compiled_owner_guards_are_rechecked_before_preview(self):
        source, review, other = self.legacy_review()
        identity = deepcopy(review["decisions"][0])
        identity["action"] = "identity_reuse"
        for key in ("field", "value", "observed_candidates"):
            identity.pop(key)
        review["decisions"].append(identity)
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        self.assertEqual(build_teacher_plan(compiled)["payload"]["counts"]["teacher_updated"], 1)
        other.department = "Subsequently Changed Unit"
        other.save(update_fields=["department"])
        with self.assertRaisesRegex(TeacherSyncError, "owner contexts differ"):
            build_teacher_plan(compiled)

    def test_explicit_orcid_primary_person_evidence_is_supported(self):
        source, review = self.source_and_review()
        evidence = review["decisions"][0]["evidence"][0]
        evidence.update(source_kind="orcid_registry", source_url="https://pub.orcid.org/v3.0/0000-0000-0000-0001/person")
        self.assertEqual(set(compile_teacher_review(source, review)[1]), {str(self.teacher.pk)})
        for bad_url in ("https://pub.orcid.org.example.org/v3.0/0000-0000-0000-0001/person",
                        "https://pub.orcid.org/other-resource", "https://example.org/0000-0000-0000-0001"):
            evidence["source_url"] = bad_url
            with self.subTest(url=bad_url), self.assertRaises(TeacherSyncError):
                compile_teacher_review(source, review)

    def clear_review(self):
        source, review = self.source_and_review()
        self.teacher.orcid_id = "0000-0000-0000-0002"
        self.teacher.save(update_fields=["orcid_id"])
        decision = review["decisions"][0]
        decision.update(field="orcid_id", value="", clear=True, before_value=self.teacher.orcid_id)
        decision["observed_candidates"][0]["values"] = []
        return source, review

    def test_explicit_clear_applies_and_repeats_without_using_bad_identifier(self):
        source, review = self.clear_review()
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        first = build_teacher_plan(compiled)
        self.assertEqual(first["payload"]["changes"][0]["before"]["orcid_id"], self.teacher.orcid_id)
        self.assertEqual(first["payload"]["changes"][0]["after"]["orcid_id"], "")
        decision = fields[str(self.teacher.pk)]["orcid_id"]
        evidence = first["payload"]["changes"][0]["evidence"]
        self.assertEqual(evidence[0], first["payload"]["bindings"][0]["evidence"])
        self.assertIn({"kind": "reviewed_field_decision", "method": "reviewed_field_decision", "field": "orcid_id", "decision": decision}, evidence)
        result = synchronize_teachers(compiled, reviewed_plan=first)
        self.assertEqual(CatalogSyncChange.objects.get(run_id=result["run_id"], model_label="teachers.teacher", object_id=str(self.teacher.pk)).evidence, evidence)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.orcid_id, "")
        repeat = build_teacher_plan(compiled)
        self.assertEqual(repeat["payload"]["counts"]["teacher_updated"], 0)
        self.assertEqual(repeat["payload"]["changes"], [])
        # Recompiling is also safe on the legitimate after state.
        self.assertEqual(compile_teacher_review(source, review)[1], fields)

    def test_field_choice_records_complete_decision_and_metadata_drift_refuses_old_plan(self):
        source, review = self.source_and_review()
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        original = build_teacher_plan(compiled)
        evidence = original["payload"]["changes"][0]["evidence"]
        field = "profile_url"
        self.assertEqual(evidence[-1], {"kind": "reviewed_field_decision", "method": "reviewed_field_decision", "field": field,
                                      "decision": fields[str(self.teacher.pk)][field]})
        self.assertEqual(evidence[0], original["payload"]["bindings"][0]["evidence"])
        for item in ("reason", "evidence"):
            altered = deepcopy(fields)
            decision = altered[str(self.teacher.pk)][field]
            if item == "reason":
                decision["reason"] += "; unapproved review text drift"
            else:
                decision["evidence"][0]["excerpt"] += "; changed evidence"
                decision["evidence"][0]["excerpt_sha256"] = hashlib.sha256(decision["evidence"][0]["excerpt"].encode()).hexdigest()
            changed = replace(compiled, field_decisions=altered)
            # Even with an unchanged in-memory source hash and after value,
            # actual field approval metadata is included in the plan seal.
            with self.subTest(item=item):
                self.assertNotEqual(build_teacher_plan(changed)["fingerprint"], original["fingerprint"])
                with self.assertRaisesRegex(CommandError, "drift"):
                    synchronize_teachers(changed, reviewed_plan=original)
                self.assertEqual(CatalogSyncChange.objects.count(), 0)
        result = synchronize_teachers(compiled, reviewed_plan=original)
        ledger = CatalogSyncChange.objects.get(run_id=result["run_id"], model_label="teachers.teacher", object_id=str(self.teacher.pk))
        self.assertEqual(ledger.evidence, evidence)
        self.assertEqual(build_teacher_plan(compiled)["payload"]["changes"], [])

    def test_hold_and_noop_choice_are_not_added_to_other_fields_change_evidence(self):
        self.teacher.title = "Reviewed unchanged title"
        self.teacher.save(update_fields=["title"])
        source, review = self.source_and_review(title=self.teacher.title, phone="12345")
        hold = review["decisions"][0]
        noop = deepcopy(hold)
        noop.update(field="title", value=self.teacher.title, reason="Reviewed source title already equals existing value")
        noop["observed_candidates"][0]["values"] = [self.teacher.title]
        hold.update(action="field_hold", before_value=self.teacher.profile_url)
        hold.pop("value")
        review["decisions"].append(noop)
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        plan = build_teacher_plan(compiled)
        change = plan["payload"]["changes"][0]
        self.assertEqual(change["after"], {"phone": "12345"})
        self.assertEqual(change["evidence"], [plan["payload"]["bindings"][0]["evidence"]])
        result = synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncChange.objects.get(run_id=result["run_id"], model_label="teachers.teacher").evidence, change["evidence"])
        self.assertEqual(build_teacher_plan(compiled)["payload"]["changes"], [])

    def test_explicit_clear_requires_before_value_and_never_erases_new_value(self):
        source, review = self.clear_review()
        missing = deepcopy(review)
        missing["decisions"][0].pop("before_value")
        with self.assertRaisesRegex(TeacherSyncError, "reviewed before value"):
            compile_teacher_review(source, missing)
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        self.teacher.orcid_id = "0000-0000-0000-0003"
        self.teacher.save(update_fields=["orcid_id"])
        with self.assertRaisesRegex(TeacherSyncError, "no longer has"):
            compile_teacher_review(source, review)
        with self.assertRaisesRegex(TeacherSyncError, "clear field changed"):
            build_teacher_plan(compiled)

    def test_clear_flag_is_explicit_and_empty_source_is_not_clear_evidence(self):
        source, review = self.clear_review()
        for edit in ({"clear": "yes"}, {"value": "unreviewed-nonempty", "clear": True}):
            bad = deepcopy(review)
            bad["decisions"][0].update(edit)
            with self.subTest(edit=edit), self.assertRaises(TeacherSyncError):
                compile_teacher_review(source, bad)
        review["decisions"] = []
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        self.assertFalse(any("orcid_id" in item["after"] for item in build_teacher_plan(compiled)["payload"]["changes"]))

    def hold_review(self):
        source, review = self.source_and_review()
        decision = review["decisions"][0]
        decision.update(action="field_hold", before_value=self.teacher.profile_url)
        decision.pop("value")
        return source, review

    def test_reviewed_field_hold_preserves_value_and_original_candidates(self):
        source, review = self.hold_review()
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["counts"]["teacher_updated"], 0)
        self.assertEqual(compiled.records[0].fields["profile_url"], review["decisions"][0]["observed_candidates"][0]["values"][0])
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.profile_url, review["decisions"][0]["before_value"])
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 1)
        self.assertEqual(build_teacher_plan(compiled)["payload"]["counts"]["teacher_updated"], 0)

    def test_field_hold_refuses_later_change_and_clear_or_substitution(self):
        source, review = self.hold_review()
        for edit in ({"clear": True}, {"value": "https://www.polyu.edu.hk/arbitrary/"}):
            bad = deepcopy(review)
            bad["decisions"][0].update(edit)
            with self.subTest(edit=edit), self.assertRaisesRegex(TeacherSyncError, "cannot clear or substitute"):
                compile_teacher_review(source, bad)
        identities, fields = compile_teacher_review(source, review)
        compiled = replace(source, identity_decisions=identities, field_decisions=fields,
                           compiled_database_identity=database_identity())
        self.teacher.profile_url = "https://www.polyu.edu.hk/new-admin-profile/"
        self.teacher.save(update_fields=["profile_url"])
        with self.assertRaisesRegex(TeacherSyncError, "retained field changed"):
            build_teacher_plan(compiled)
        with self.assertRaisesRegex(TeacherSyncError, "retained field changed since review"):
            compile_teacher_review(source, review)


class StableBindingReviewFixtureMixin(SourceMixin):
    """An already-reviewed person whose only old strong identifier will change."""
    database_alias = "default"
    old_department = "Science"
    source_department = "Science"

    def setUp(self):
        super().setUp()
        from teachers.services.teacher_source import PROFILE_FIELDS, digest
        self.profile_fields = PROFILE_FIELDS
        CatalogDatabaseIdentity.objects.using(self.database_alias).get_or_create(singleton=1)
        self.teacher = Teacher.objects.using(self.database_alias).create(
            name="Dr Cong Example", email="", department=self.old_department,
            profile_url="https://www.polyu.edu.hk/science/people/academic-staff/cong-old/", years_experience=0)
        self.original_teacher = Teacher.objects.using(self.database_alias).values().get(pk=self.teacher.pk)
        self.source_input = self.source([{"name": "Prof Cong Example", "email": "", "department": self.source_department,
            "profile_url": "https://www.polyu.edu.hk/science/people/academic-staff/cong-current/",
            "biography": "Reviewed current biography", "years_experience": 2}])
        record = self.source_input.records[0]
        self.binding = TeacherSourceBinding.objects.using(self.database_alias).create(
            namespace=self.source_input.namespace, relation_key=record.relation_key,
            binding_kind="profile", context_digest=record.context_digest, teacher=self.teacher,
            evidence={"method": "reviewed", "source_key": record.source_key, "raw_digest": record.raw_digest})
        TeacherAppointmentEvidence.objects.using(self.database_alias).create(binding=self.binding,
            source_sha256=self.source_input.manifest_sha256, observation_digest=digest(record.observation), observation=record.observation)
        self.ref = {field: getattr(self.binding, field) for field in ("namespace", "relation_key", "binding_kind", "context_digest")}
        selector = {field: getattr(record, field) for field in ("file", "row", "source_key", "raw_digest", "name", "department")}
        excerpt = "Cong Example; independently reviewed synthetic current personal page."
        self.base_decision = {"target_identifiers": {"profile_url": self.teacher.profile_url.rstrip("/")},
            "target_binding_refs": [self.ref], "expected_existing_context": {field: getattr(self.teacher, field) for field in ("name", "email", "department")},
            "source_selectors": [selector], "reason": "Explicit existing reviewed source binding; preserve identity and all other fields.",
            "evidence": [{"source_url": record.fields["profile_url"], "observed_at": "2026-10-21T00:00:00+09:00",
                "excerpt": excerpt, "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(), "reviewer_kind": "agent_investigated"}]}
        decisions = [{**deepcopy(self.base_decision), "action": "identity_reuse"}]
        for field in PROFILE_FIELDS:
            decision = {**deepcopy(self.base_decision), "field": field,
                "observed_candidates": [{"file": record.file, "row": record.row, "raw_digest": record.raw_digest,
                    "values": record.conflicts.get(field, [record.fields[field]] if field in record.fields else [])}]}
            if field == "profile_url":
                decision.update(action="field_choice", before_value=self.teacher.profile_url, value=record.fields[field])
            else:
                decision.update(action="field_hold", before_value=getattr(self.teacher, field))
            decisions.append(decision)
        self.review = {"version": 2, "source_manifest_sha256": self.source_input.manifest_sha256, "decisions": decisions}

    def compile_input(self, review=None):
        identities, fields = compile_teacher_review(self.source_input, self.review if review is None else review, database=self.database_alias)
        return replace(self.source_input, identity_decisions=identities, field_decisions=fields,
            compiled_database_identity=database_identity(self.database_alias))

    def prepared_input(self, suffix):
        root = Path(self.directory.name)
        review_path = root / (suffix + "-review.json")
        review_path.write_text(json.dumps(self.review))
        result = prepare_reviewed_teacher_source(root / "manifest.json", review_path, root / suffix, database=self.database_alias)
        return load_teacher_source(result["manifest"])

    def assert_only_profile_changed(self):
        current = Teacher.objects.using(self.database_alias).values().get(pk=self.teacher.pk)
        self.assertEqual(current["profile_url"], self.source_input.records[0].fields["profile_url"])
        for field, value in self.original_teacher.items():
            if field not in {"profile_url", "updated_at"}:
                self.assertEqual(current[field], value, field)


class StableBindingTeacherReviewTests(StableBindingReviewFixtureMixin, TestCase):
    def test_compiled_manifest_orders_nested_binding_keys_reproducibly(self):
        first = self.prepared_input("first")
        path = Path(self.directory.name) / "first/manifest.json"
        expected = json.dumps(json.loads(path.read_bytes()), ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        self.assertEqual(path.read_bytes(), expected.encode())
        self.assertEqual(first.manifest_sha256, self.prepared_input("second").manifest_sha256)

    def test_sole_profile_locator_applies_repeats_and_recompiles_same_full_review(self):
        compiled = self.prepared_input("prepared-before")
        manifest = json.loads((Path(self.directory.name) / "prepared-before/manifest.json").read_bytes())
        self.assertEqual(manifest["version"], 2)
        self.assertEqual(manifest["required_features"], ["review_before_value_v1", "review_target_bindings_v1"])
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["counts"]["fields_updated"], 1)
        self.assertEqual(plan["payload"]["counts"]["bindings_created"], 0)
        self.assertEqual(plan["payload"]["counts"]["observations_created"], 0)
        self.assertEqual(len(plan["payload"]["review_target_binding_state"]), 1)
        bindings = list(TeacherSourceBinding.objects.values())
        observations = list(TeacherAppointmentEvidence.objects.values())
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assert_only_profile_changed()
        repeat = build_teacher_plan(compiled)
        self.assertEqual(repeat["payload"]["changes"], [])
        synchronize_teachers(compiled, reviewed_plan=repeat)
        recompiled = self.prepared_input("prepared-after")
        self.assertEqual(build_teacher_plan(recompiled)["payload"]["changes"], [])
        self.assertEqual(list(TeacherSourceBinding.objects.values()), bindings)
        self.assertEqual(list(TeacherAppointmentEvidence.objects.values()), observations)
        self.assertEqual(CatalogSyncChange.objects.count(), 1)

    def test_version_one_ref_is_not_silently_ignored(self):
        review = deepcopy(self.review); review["version"] = 1
        with self.assertRaisesRegex(TeacherSyncError, "version 2"):
            self.compile_input(review)

    def test_compiled_binding_state_is_not_portable_or_optional(self):
        compiled = self.compile_input()
        guard = next(iter(compiled.identity_decisions.values()))
        review = deepcopy(self.review)
        review["decisions"][0]["target_binding_state"] = guard["target_binding_state"]
        with self.assertRaisesRegex(TeacherSyncError, "Portable decisions cannot"):
            self.compile_input(review)
        identities = deepcopy(compiled.identity_decisions)
        next(iter(identities.values())).pop("target_binding_state")
        with self.assertRaisesRegex(TeacherSyncError, "frozen target binding state"):
            build_teacher_plan(replace(compiled, identity_decisions=identities))

    def test_old_locator_without_explicit_ref_is_not_a_fallback(self):
        review = deepcopy(self.review)
        for decision in review["decisions"]:decision.pop("target_binding_refs")
        compiled = self.compile_input(review)
        synchronize_teachers(compiled, reviewed_plan=build_teacher_plan(compiled))
        with self.assertRaisesRegex(TeacherSyncError, "strongly identified"):
            build_teacher_plan(compiled)
        with self.assertRaisesRegex(TeacherSyncError, "strongly identified"):
            self.compile_input(review)

    def test_binding_references_require_exact_keys_presence_and_complete_context(self):
        cases = [{}, {**self.ref, "namespace": "other-source"}, {**self.ref, "context_digest": "0" * 64},
                 {**self.ref, "teacher_id": str(self.teacher.pk)}, {**self.ref, "binding_kind": "other"}]
        for ref in cases:
            review = deepcopy(self.review);review["decisions"][0]["target_binding_refs"] = [ref]
            with self.subTest(ref=ref), self.assertRaises(TeacherSyncError):self.compile_input(review)
        review = deepcopy(self.review);review["decisions"][0].pop("expected_existing_context")
        with self.assertRaisesRegex(TeacherSyncError, "complete existing"):
            self.compile_input(review)
        review = deepcopy(self.review);review["decisions"][0]["target_binding_refs"] *= 2
        with self.assertRaisesRegex(TeacherSyncError, "Duplicate target"):
            self.compile_input(review)

    def test_absent_binding_ref_refuses_even_while_old_profile_still_owns_target(self):
        TeacherAppointmentEvidence.objects.all().delete();self.binding.delete()
        with self.assertRaisesRegex(TeacherSyncError, "absent or not unique"):
            self.compile_input()

    def test_binding_from_other_selected_source_context_is_not_accepted(self):
        record = self.source_input.records[0]
        other_binding = TeacherSourceBinding.objects.create(namespace="another-source", relation_key=record.relation_key,
            binding_kind="profile", context_digest=record.context_digest, teacher=self.teacher)
        ref = {field: getattr(other_binding, field) for field in self.ref}
        review = deepcopy(self.review);review["decisions"][0]["target_binding_refs"] = [ref]
        with self.assertRaisesRegex(TeacherSyncError, "exact selected source contexts"):
            self.compile_input(review)

    def test_two_selected_source_bindings_cannot_point_to_different_teachers(self):
        first = json.loads((Path(self.directory.name) / "teachers.json").read_bytes())["teachers"][0]
        second = {"name": "Cong Reviewed Alias", "email": "", "department": "Other verified unit",
                  "profile_url": "https://www.polyu.edu.hk/science/people/academic-staff/cong-alias/"}
        self.source_input = self.source([first, second])
        record = self.source_input.records[1]
        other = Teacher.objects.create(name="Another Person", department="Other")
        binding = TeacherSourceBinding.objects.create(namespace=self.source_input.namespace, relation_key=record.relation_key,
            binding_kind="profile", context_digest=record.context_digest, teacher=other)
        review = deepcopy(self.review);review["source_manifest_sha256"] = self.source_input.manifest_sha256
        identity = review["decisions"][0]
        identity["source_selectors"].append({field: getattr(record, field) for field in
            ("file", "row", "source_key", "raw_digest", "name", "department")})
        identity["target_binding_refs"].append({field: getattr(binding, field) for field in self.ref})
        with self.assertRaisesRegex(TeacherSyncError, "binding references disagree"):
            self.compile_input(review)

    def test_binding_locator_does_not_override_exact_source_or_candidate_guards(self):
        for field, value in (("raw_digest", "0" * 64), ("name", "unreviewed name"), ("department", "unreviewed unit")):
            review = deepcopy(self.review);review["decisions"][0]["source_selectors"][0][field] = value
            with self.subTest(field=field), self.assertRaises(TeacherSyncError):self.compile_input(review)
        review = deepcopy(self.review)
        next(d for d in review["decisions"] if d.get("field") == "profile_url")["observed_candidates"][0]["values"] = []
        with self.assertRaisesRegex(TeacherSyncError, "exact source candidates"):
            self.compile_input(review)

    def test_binding_owner_drift_or_deletion_rejects_old_plan_before_writes(self):
        compiled = self.compile_input();plan = build_teacher_plan(compiled)
        other = Teacher.objects.create(name="Another Person", department="Other")
        TeacherSourceBinding.objects.filter(pk=self.binding.pk).update(teacher=other)
        with self.assertRaisesRegex(TeacherSyncError, "binding state changed"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        TeacherSourceBinding.objects.filter(pk=self.binding.pk).update(teacher=self.teacher)
        TeacherAppointmentEvidence.objects.all().delete();self.binding.delete()
        with self.assertRaisesRegex(TeacherSyncError, "absent or not unique"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(CatalogSyncChange.objects.count(), 0)

    def test_binding_metadata_and_recreation_change_the_plan_fingerprint(self):
        compiled = self.compile_input();plan = build_teacher_plan(compiled)
        TeacherSourceBinding.objects.filter(pk=self.binding.pk).update(evidence={"changed": "review evidence changed"})
        with self.assertRaisesRegex(TeacherSyncError, "binding state changed"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        with self.assertRaisesRegex(TeacherSyncError, "binding state changed"):
            build_teacher_plan(compiled)
        refreshed = self.compile_input()
        self.assertEqual(build_teacher_plan(refreshed)["payload"]["counts"]["fields_updated"], 1)
        TeacherSourceBinding.objects.filter(pk=self.binding.pk).update(evidence=self.binding.evidence)
        TeacherAppointmentEvidence.objects.all().delete();self.binding.delete()
        TeacherSourceBinding.objects.create(**self.ref, teacher=self.teacher, evidence=self.binding.evidence)
        with self.assertRaisesRegex(TeacherSyncError, "binding state changed"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        with self.assertRaisesRegex(TeacherSyncError, "binding state changed"):
            build_teacher_plan(compiled)
        self.assertEqual(build_teacher_plan(self.compile_input())["payload"]["counts"]["fields_updated"], 1)
        self.assertEqual(CatalogSyncChange.objects.count(), 0)

    def test_old_and_new_profile_other_owner_conflicts_are_not_bypassed(self):
        compiled = self.compile_input();synchronize_teachers(compiled, reviewed_plan=build_teacher_plan(compiled))
        Teacher.objects.create(name="Another Person", department="Other", profile_url=self.original_teacher["profile_url"])
        with self.assertRaisesRegex(TeacherSyncError, "contradicts an existing strong"):
            build_teacher_plan(compiled)
        Teacher.objects.filter(name="Another Person").delete()
        Teacher.objects.filter(pk=self.teacher.pk).update(profile_url=self.original_teacher["profile_url"])
        Teacher.objects.create(name="Another Current Owner", department="Other", profile_url=self.source_input.records[0].fields["profile_url"])
        with self.assertRaisesRegex(TeacherSyncError, "profile URL belongs to another"):
            self.compile_input()
        with self.assertRaisesRegex(TeacherSyncError, "profile URL belongs to another"):
            build_teacher_plan(compiled)

    def test_refs_reject_shared_strong_identifier_even_with_all_owner_contexts(self):
        other = Teacher.objects.create(name="Different Person", department="Other", profile_url=self.teacher.profile_url)
        review = deepcopy(self.review)
        for decision in review["decisions"]:
            decision["identifier_owner_contexts"] = {"profile_url": [
                {field: getattr(person, field) for field in ("name", "email", "department")}
                for person in (self.teacher, other)]}
        with self.assertRaisesRegex(TeacherSyncError, "shared owners"):
            self.compile_input(review)
        for decision in review["decisions"]:
            decision.pop("target_binding_refs")
        review["version"] = 1
        self.assertTrue(self.compile_input(review).identity_decisions)

    def test_integer_before_and_hold_guards_do_not_accept_false_or_float(self):
        for wrong in (False, 0.0):
            review = deepcopy(self.review)
            hold = next(d for d in review["decisions"] if d.get("field") == "years_experience")
            hold["before_value"] = wrong
            with self.subTest(wrong=wrong), self.assertRaisesRegex(TeacherSyncError, "retained field changed"):
                self.compile_input(review)
            hold.update(action="field_choice", value=2)
            with self.subTest(wrong=wrong), self.assertRaisesRegex(TeacherSyncError, "before or approved after"):
                self.compile_input(review)
        review = deepcopy(self.review)
        choice = next(d for d in review["decisions"] if d.get("field") == "years_experience")
        choice.update(action="field_choice", value=2)
        compiled = self.compile_input(review)
        for wrong in (False, 0.0):
            changed = deepcopy(compiled.field_decisions)
            changed[str(self.teacher.pk)]["years_experience"]["before_value"] = wrong
            with self.subTest(wrong=wrong), self.assertRaisesRegex(TeacherSyncError, "before or approved after"):
                build_teacher_plan(replace(compiled, field_decisions=changed))
        choice["observed_candidates"][0]["values"] = [2.0]
        with self.assertRaisesRegex(TeacherSyncError, "exact source candidates"):
            self.compile_input(review)

    def test_admin_third_profile_value_refuses_compile_and_new_plan(self):
        compiled = self.compile_input()
        Teacher.objects.filter(pk=self.teacher.pk).update(profile_url="https://www.polyu.edu.hk/science/people/academic-staff/admin-third/")
        with self.assertRaisesRegex(TeacherSyncError, "before or approved after"):
            self.compile_input()
        with self.assertRaisesRegex(TeacherSyncError, "before or approved after"):
            build_teacher_plan(compiled)

    def test_explicit_before_guard_accepts_after_but_legacy_unset_before_remains_compatible(self):
        compiled = self.compile_input();synchronize_teachers(compiled, reviewed_plan=build_teacher_plan(compiled))
        self.assertEqual(self.compile_input().field_decisions[str(self.teacher.pk)]["profile_url"]["before_value"], self.original_teacher["profile_url"])
        self.assertEqual(build_teacher_plan(compiled)["payload"]["changes"], [])
        review = deepcopy(self.review)
        for decision in review["decisions"]:
            if decision.get("action") == "field_choice":decision.pop("before_value")
        self.assertNotIn("before_value", self.compile_input(review).field_decisions[str(self.teacher.pk)]["profile_url"])

    def test_non_profile_before_guard_rejects_admin_value_and_preserves_legacy_no_before(self):
        review = deepcopy(self.review)
        choice = next(d for d in review["decisions"] if d.get("field") == "biography")
        choice.update(action="field_choice", value=self.source_input.records[0].fields["biography"])
        compiled = self.compile_input(review)
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["counts"]["fields_updated"], 2)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(build_teacher_plan(self.compile_input(review))["payload"]["changes"], [])
        Teacher.objects.filter(pk=self.teacher.pk).update(biography="Subsequent administrator biography")
        with self.assertRaisesRegex(TeacherSyncError, "before or approved after"):
            self.compile_input(review)
        with self.assertRaisesRegex(TeacherSyncError, "before or approved after"):
            build_teacher_plan(compiled)
        choice.pop("before_value")
        legacy = self.compile_input(review)
        self.assertEqual(build_teacher_plan(legacy)["payload"]["changes"][0]["after"],
                         {"biography": self.source_input.records[0].fields["biography"]})

    def test_compiled_refs_cannot_be_used_without_database_binding_or_changed_core(self):
        compiled = self.compile_input()
        with self.assertRaisesRegex(TeacherSyncError, "compiled target-bound"):
            build_teacher_plan(replace(compiled, compiled_database_identity=None))
        for field in ("name", "email", "department"):
            current = self.original_teacher[field]
            Teacher.objects.filter(pk=self.teacher.pk).update(**{field: "unreviewed changed core"})
            with self.subTest(field=field), self.assertRaises(TeacherSyncError):build_teacher_plan(compiled)
            Teacher.objects.filter(pk=self.teacher.pk).update(**{field: current})

    def test_mid_write_failure_rolls_back_then_same_plan_can_retry(self):
        from teachers.services import teacher_sync
        compiled = self.compile_input();plan = build_teacher_plan(compiled)
        real = teacher_sync.record_change
        def fail_after_real_write(*args, **kwargs):
            real(*args, **kwargs)
            raise RuntimeError("deliberate after profile and ledger")
        with mock.patch.object(teacher_sync, "record_change", fail_after_real_write), self.assertRaisesRegex(RuntimeError, "deliberate"):
            synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(Teacher.objects.values().get(pk=self.teacher.pk), self.original_teacher)
        self.assertEqual(CatalogSyncChange.objects.count(), 0)
        synchronize_teachers(compiled, reviewed_plan=plan)
        self.assert_only_profile_changed()


class ReviewedValueTypeTests(SimpleTestCase):
    def test_review_guards_preserve_json_types_including_nested_values(self):
        from teachers.services.teacher_review import _review_value_equal
        for value in (None, "", 0, 2, [], ["teaching"], {"values": [None, 0, "x"]}):
            with self.subTest(value=value):
                self.assertTrue(_review_value_equal(value, deepcopy(value)))
        for actual, reviewed in ((0, False), (1, True), (0, 0.0), (None, ""), ([], None),
                                 ([0], [False]), ({"value": [1]}, {"value": [True]})):
            with self.subTest(actual=actual, reviewed=reviewed):
                self.assertFalse(_review_value_equal(actual, reviewed))


class CompiledReviewFeatureTests(SourceMixin, SimpleTestCase):
    def feature_manifest(self, **overrides):
        return self.source([{"name": "Ada Example", "department": "Science", "biography": "Reviewed biography"}],
            **{"version": 2, "compiled_for_database_identity": "synthetic-target-bound-only",
               "required_features": ["review_before_value_v1"],
               "field_decisions": {"synthetic-existing-id": {"biography": {"value": "Reviewed biography", "before_value": ""}}},
               **overrides})

    def test_new_guard_manifest_is_target_bound_and_declares_exact_supported_features(self):
        source = self.feature_manifest()
        self.assertTrue(source.compiled_database_identity)
        for edit in ({"version": 1}, {"version": 3}, {"version": True},
                     {"compiled_for_database_identity": None}, {"required_features": []},
                     {"required_features": ["unknown_review_feature"]},
                     {"required_features": ["review_before_value_v1", "review_target_bindings_v1"]},
                     {"required_features": ["review_before_value_v1", "review_before_value_v1"]}):
            with self.subTest(edit=edit), self.assertRaises(TeacherSyncError):
                self.feature_manifest(**edit)

    def test_legacy_raw_hold_clear_and_unguarded_choice_manifests_remain_version_one(self):
        for decision in ({"value": "legacy chosen biography"},
                         {"value": "", "before_value": "", "retain": True},
                         {"value": "", "before_value": "old biography", "clear": True}):
            with self.subTest(decision=decision):
                source = self.source([{"name": "Ada Example", "department": "Science"}],
                    field_decisions={"legacy-target": {"biography": decision}})
                self.assertIsNone(source.compiled_database_identity)

    def test_binding_feature_requires_its_state_and_does_not_accept_state_alone(self):
        for decision in ({"target_binding_refs": [{}]}, {"target_binding_state": [{}]}):
            with self.subTest(decision=decision), self.assertRaises(TeacherSyncError):
                self.feature_manifest(identity_decisions={"source-key": decision})
