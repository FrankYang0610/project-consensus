"""Explicit multi-raw review covers one complete context without loosening identity."""
from copy import deepcopy
from dataclasses import replace
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.db import connection
from django.test import TransactionTestCase

from core.catalog_sync import database_identity
from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from courses.models import Course
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services import teacher_identity_supplement as supplement
from teachers.services.teacher_review import compile_teacher_review
from teachers.services.teacher_source import TeacherSyncError
from teachers.services.teacher_sync import _identity_decision, build_teacher_plan, synchronize_teachers
from teachers.tests.test_teacher_sync import SourceMixin


class ReviewedContextVariantTests(SourceMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Xiaolin Demo", email="xiaolin.demo@example.org",
            department="Existing department", title="Retained title", phone="Retained phone",
            biography="Existing biography", rating_overall=8.5, rating_reviews_count=7)
        self.course = Course.objects.create(subject_code="VARIANT1", title="Protected course",
            term_year=2024, term_semester="spring", terms=[{"year": 2024, "semester": "spring"}])
        self.course.teachers.add(self.teacher)

    def rows(self):
        return [{"source_id": "shared-xiaolin-context", "name": "Prof Xiaolin DEMO",
                 "department": "Published department", "email": self.teacher.email,
                 "title": "Professor", "phone": "1111", "biography": "Reviewed biography"},
                {"source_id": "shared-xiaolin-context", "name": "DEMO Xiaolin",
                 "department": "Published department", "email": self.teacher.email,
                 "title": "Adjunct Professor", "phone": "2222", "biography": "Reviewed biography"}]

    @staticmethod
    def selector(record):
        return {field: getattr(record, field) for field in ("file", "row", "source_key", "raw_digest", "name", "department")}

    def reviewed(self, *, rows=None, holds=True):
        source = self.source(self.rows() if rows is None else rows)
        excerpt = "Synthetic reviewed official context: Xiaolin Demo, xiaolin.demo@example.org."
        evidence = [{"source_url": "https://www.polyu.edu.hk/example/people/academic-staff/xiaolin-demo/",
            "observed_at": "2026-10-08T10:00:00+08:00", "excerpt": excerpt,
            "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(), "reviewer_kind": "agent_investigated"}]
        decision = {"action": "identity_reuse", "allow_context_variants": True,
            "reason": "Finite synthetic review of all variants; never a name matching rule.",
            "target_identifiers": {"email": self.teacher.email},
            "expected_existing_context": {field: getattr(self.teacher, field) for field in ("name", "email", "department")},
            "source_selectors": [self.selector(record) for record in source.records], "evidence": evidence}
        review = {"version": 1, "source_manifest_sha256": source.manifest_sha256, "decisions": [decision]}
        if holds:
            for field in ("title", "phone"):
                hold = deepcopy(decision)
                hold.pop("allow_context_variants")
                hold.update(action="field_hold", field=field, before_value=getattr(self.teacher, field),
                    observed_candidates=[{"file": record.file, "row": record.row, "raw_digest": record.raw_digest,
                        "values": [record.fields[field]]} for record in source.records])
                review["decisions"].append(hold)
        return source, review

    def compiled(self, source, review):
        identities, fields = compile_teacher_review(source, review)
        return replace(source, identity_decisions=identities, field_decisions=fields,
                       compiled_database_identity=database_identity())

    def test_default_multi_raw_review_still_refuses(self):
        source, review = self.reviewed()
        review["decisions"][0].pop("allow_context_variants")
        with self.assertRaisesRegex(TeacherSyncError, "multiple raw records"):
            compile_teacher_review(source, review)

    def test_complete_same_person_review_covers_every_raw_member(self):
        source, review = self.reviewed()
        compiled = self.compiled(source, review)
        self.assertEqual(len({r.source_key for r in source.records}), 1)
        decision = next(iter(compiled.identity_decisions.values()))
        self.assertNotIn("raw_digest", decision)
        self.assertEqual(decision["raw_digests"], sorted(r.raw_digest for r in source.records))
        self.assertEqual(len(decision["context_selectors"]), 2)
        for record in compiled.records:
            self.assertIs(_identity_decision(compiled, record), decision)
        plan = build_teacher_plan(compiled)
        self.assertEqual(plan["payload"]["counts"]["matched_teachers"], 1)
        self.assertEqual(len(plan["payload"]["bindings"]), 1)
        self.assertEqual(len(plan["payload"]["observations"]), 2)

    def test_missing_or_duplicate_physical_selectors_refuse(self):
        source, base = self.reviewed()
        for change in ("omit", "duplicate"):
            review = deepcopy(base)
            selectors = review["decisions"][0]["source_selectors"]
            if change == "omit":
                selectors.pop()
            else:
                selectors.append(deepcopy(selectors[0]))
            with self.subTest(change=change), self.assertRaisesRegex(TeacherSyncError, "coverage|Duplicate"):
                compile_teacher_review(source, review)

    def test_variant_flag_requires_boolean(self):
        source, review = self.reviewed()
        for value in ("true", 1, None, []):
            review["decisions"][0]["allow_context_variants"] = value
            with self.subTest(value=value), self.assertRaisesRegex(TeacherSyncError, "boolean"):
                compile_teacher_review(source, review)

    def test_different_published_people_cannot_share_reviewed_context(self):
        rows = self.rows()
        rows[0]["name"], rows[1]["name"] = "SAMPLE Lin", "SAMPLE Lun"
        source, base = self.reviewed(rows=rows)
        for selected in (base["decisions"][0]["source_selectors"], base["decisions"][0]["source_selectors"][:1]):
            review = deepcopy(base)
            review["decisions"][0]["source_selectors"] = selected
            with self.subTest(selected=len(selected)), self.assertRaisesRegex(TeacherSyncError, "different name tokens"):
                compile_teacher_review(source, review)

    def test_person_identifiers_must_not_contradict_between_variants(self):
        for kind, first, second in (("email", "first@polyu.edu.hk", "second@polyu.edu.hk"),
                ("email", "invalid published email", "second@polyu.edu.hk"),
                ("orcid_id", "0000-0000-0000-0001", "0000-0000-0000-0002"),
                ("scopus_id", "1234567890", "2345678901"),
                ("researcherid_id", "A-1234-2020", "B-1234-2020")):
            rows = self.rows()
            rows[0][kind], rows[1][kind] = first, second
            source, review = self.reviewed(rows=rows)
            with self.subTest(kind=kind), self.assertRaisesRegex(TeacherSyncError, "contradicting"):
                compile_teacher_review(source, review)

    def test_contradicting_person_identifiers_within_one_raw_variant_refuse(self):
        rows = self.rows()
        rows[0].update(orcid_id="0000-0000-0000-0001", orcid={"id": "0000-0000-0000-0002"})
        source, review = self.reviewed(rows=rows)
        with self.assertRaisesRegex(TeacherSyncError, "contradicting orcid"):
            compile_teacher_review(source, review)

    def test_missing_identifier_is_compatible_without_inventing_it(self):
        rows = self.rows()
        rows[1].pop("email")
        source, review = self.reviewed(rows=rows)
        compiled = self.compiled(source, review)
        self.assertEqual(build_teacher_plan(compiled)["payload"]["counts"]["matched_teachers"], 1)
        self.assertEqual(compiled.records[1].identifiers["email"], "")

    def test_compiled_variants_reject_tampering_and_context_member_drift(self):
        source, review = self.reviewed()
        compiled = self.compiled(source, review)
        key = source.records[0].source_key
        variants = []
        for change in ("omit_digest", "duplicate_digest", "wrong_digest", "unsorted", "both_formats", "omit_selector", "missing_realm"):
            decisions = deepcopy(compiled.identity_decisions)
            decision = decisions[key]
            if change == "omit_digest": decision["raw_digests"].pop()
            elif change == "duplicate_digest": decision["raw_digests"].append(decision["raw_digests"][0])
            elif change == "wrong_digest": decision["raw_digests"][0] = "0" * 64
            elif change == "unsorted": decision["raw_digests"].reverse()
            elif change == "both_formats": decision["raw_digest"] = source.records[0].raw_digest
            elif change == "omit_selector": decision["context_selectors"].pop()
            variant = replace(compiled, identity_decisions=decisions,
                compiled_database_identity=None if change == "missing_realm" else compiled.compiled_database_identity)
            variants.append((change, variant))
        # Dropping a physical occurrence is forbidden even if its digest is duplicated.
        extra = replace(compiled.records[0], row=99)
        variants.append(("unreviewed_physical_member", replace(compiled, records=(*compiled.records, extra))))
        for change, variant in variants:
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):
                build_teacher_plan(variant)

    def test_target_owner_guards_are_rechecked_for_multi_raw_decisions(self):
        source, review = self.reviewed()
        compiled = self.compiled(source, review)
        self.teacher.department = "Administrator changed department"
        self.teacher.save(update_fields=["department"])
        with self.assertRaisesRegex(TeacherSyncError, "exactly one"):
            build_teacher_plan(compiled)

    def test_existing_binding_to_another_uuid_is_never_reassigned(self):
        source, review = self.reviewed(holds=False)
        compiled = self.compiled(source, review)
        other = Teacher.objects.create(name="Other Person", email="other@polyu.edu.hk", department="Other department")
        record = source.records[0]
        binding = TeacherSourceBinding.objects.create(namespace=source.namespace, binding_kind="profile",
            relation_key=record.relation_key, context_digest=record.context_digest, teacher=other, evidence={})
        plan = build_teacher_plan(compiled)
        self.assertEqual(len(plan["payload"]["deferred"]), 2)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["bindings"], [])
        binding.refresh_from_db()
        self.assertEqual(binding.teacher_id, other.pk)

    def test_variant_identity_does_not_choose_profile_conflict_values(self):
        source, review = self.reviewed(holds=False)
        plan = build_teacher_plan(self.compiled(source, review))
        conflicts = {conflict["field"] for conflict in plan["payload"]["field_conflicts"]}
        self.assertEqual(conflicts, {"title", "phone"})
        self.assertEqual(plan["payload"]["changes"][0]["after"], {"biography": "Reviewed biography"})

    def test_field_holds_failure_rollback_and_repeat_preserve_course_and_user_counts(self):
        self.assertEqual(connection.vendor, "postgresql", "This regression must use the isolated PostgreSQL database.")
        source, review = self.reviewed()
        compiled = self.compiled(source, review)
        plan = build_teacher_plan(compiled)
        before = Teacher.objects.values().get(pk=self.teacher.pk)
        counts = [model.objects.count() for model in (TeacherSourceBinding, TeacherAppointmentEvidence, CatalogSyncRun, CatalogSyncChange)]
        with mock.patch("teachers.services.teacher_sync.record_change", side_effect=RuntimeError("injected after Teacher save")):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                synchronize_teachers(compiled, reviewed_plan=plan)
        self.assertEqual(Teacher.objects.values().get(pk=self.teacher.pk), before)
        self.assertEqual([model.objects.count() for model in (TeacherSourceBinding, TeacherAppointmentEvidence, CatalogSyncRun, CatalogSyncChange)], counts)
        synchronize_teachers(compiled, reviewed_plan=build_teacher_plan(compiled))
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.title, self.teacher.phone, self.teacher.rating_overall, self.teacher.rating_reviews_count),
                         ("Retained title", "Retained phone", 8.5, 7))
        self.assertEqual(self.teacher.biography, "Reviewed biography")
        self.assertEqual(list(self.course.teachers.values_list("pk", flat=True)), [self.teacher.pk])
        self.course.refresh_from_db()
        self.assertEqual(self.course.terms, [{"year": 2024, "semester": "spring"}])
        repeat = build_teacher_plan(compiled)
        self.assertEqual((repeat["payload"]["changes"], repeat["payload"]["bindings"], repeat["payload"]["observations"]), ([], [], []))

    def test_legacy_single_raw_decision_format_remains_supported(self):
        source, review = self.reviewed(rows=self.rows()[:1], holds=False)
        review["decisions"][0].pop("allow_context_variants")
        compiled = self.compiled(source, review)
        decision = next(iter(compiled.identity_decisions.values()))
        self.assertEqual(decision["raw_digest"], source.records[0].raw_digest)
        self.assertNotIn("raw_digests", decision)
        self.assertEqual(build_teacher_plan(compiled)["payload"]["counts"]["matched_teachers"], 1)

    def test_five_person_supplement_does_not_collapse_new_multi_raw_format(self):
        source, review = self.reviewed(holds=False)
        identities, fields = compile_teacher_review(source, review)
        package = SimpleNamespace(path=Path(self.directory.name) / "synthetic-package.json", sha256="same-hash",
            raw={"review": {}, "expected_contexts": 1, "expected_teachers": 1})
        with mock.patch.object(supplement, "load_identity_supplement_package", return_value=package), \
                mock.patch.object(supplement, "validate_teacher_baseline", return_value={"original_source": source}), \
                mock.patch.object(supplement, "_reference", return_value=(b"", review)), \
                mock.patch.object(supplement, "_review_body_evidence"), \
                mock.patch.object(supplement, "compile_teacher_review", return_value=(identities, fields)):
            with self.assertRaisesRegex(TeacherSyncError, "single.raw|single raw|multi.raw|context variant"):
                supplement.build_identity_supplement_plan(package, "unused-baseline", "unused-manifest")
