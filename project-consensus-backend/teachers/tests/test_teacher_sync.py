from __future__ import annotations

import hashlib
import json
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from django.core.management.base import CommandError
from django.db import IntegrityError, connections, transaction
from django.test.utils import CaptureQueriesContext
from django.test import SimpleTestCase, TestCase, TransactionTestCase

from core.models import CatalogDatabaseIdentity, CatalogSyncRun
from courses.models import Course
from teachers.models import Teacher, TeacherAppointmentEvidence, TeacherSourceBinding
from teachers.services.teacher_source import TeacherSyncError, load_teacher_source, normalize_teacher
from teachers.services.teacher_identity import teacher_identifiers
from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers
from teachers.services import teacher_sync


class SourceMixin:
    def setUp(self):
        super().setUp()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)

    def source(self, rows, **extra):
        root = Path(self.directory.name)
        content = json.dumps({"teachers": rows}, ensure_ascii=False).encode()
        (root / "teachers.json").write_bytes(content)
        manifest = {"version": 1, "namespace": "test-polyu", "release": "test-release",
                    "files": [{"path": "teachers.json", "sha256": hashlib.sha256(content).hexdigest(), "records": len(rows)}],
                    "total_records": len(rows), **extra}
        (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        return load_teacher_source(root / "manifest.json")

    def lifecycle_claim(self, kind, *, basis="official_statement", **extra):
        excerpt = f"Explicit source evidence for {kind}; synthetic unit-test fixture."
        item = {"source_url": "https://www.polyu.edu.hk/science/people/ada", "observed_at": "2026-10-05T10:00:00+08:00",
                "excerpt": excerpt, "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(),
                "scope": {"department": "Science", "role_category": "academic"}, "basis": basis, **extra}
        return {"version": 1, "kind": kind, "review_reason": "Test reviewer checked the supplied scoped statement", "evidence": [item]}


class TeacherSourceTests(SourceMixin, SimpleTestCase):
    def test_legacy_and_modern_list_nested_and_flat_fields(self):
        source = self.source([{"name": "Ada Example", "department": "Science", "education": ["Degree A", "Degree B"],
                               "research_interests": ["Topic A", "Topic B"], "website": {"name": "Homepage", "url": "https://example.org/ada"},
                               "orcid": {"id": "0000-0000-0000-0001", "url": "http://orcid.org/0000-0000-0000-0001"},
                               "orcid_url": "https://orcid.org/0000-0000-0000-0001"}])
        record = source.records[0]
        self.assertEqual(record.department, "Science")
        self.assertEqual(record.fields["research_interests"], "Topic A\nTopic B")
        self.assertEqual(record.fields["academic_and_professional_experience"], "Degree A\nDegree B")
        self.assertEqual(record.fields["website_url"], "https://example.org/ada")
        self.assertEqual(record.identifiers["orcid"], "0000-0000-0000-0001")
        self.assertNotIn("orcid_url", record.conflicts)

    def test_empty_and_missing_do_not_instruct_clear(self):
        record = self.source([{"name": "Ada Example", "department": "Science", "biography": None,
                               "research_interests": [], "phone": ""}]).records[0]
        self.assertNotIn("biography", record.fields)
        self.assertNotIn("research_interests", record.fields)
        self.assertNotIn("phone", record.fields)
        self.assertEqual(record.presence["biography"], "null")
        self.assertEqual(record.presence["phone"], "empty_string")
        self.assertEqual(record.presence["research_interests"], "empty_list")
        self.assertEqual(record.presence["office"], "missing")

    def test_presence_preserves_original_education_experience_years_and_blank_lists(self):
        record = self.source([{"name": "Ada Example", "education": None, "academic_and_professional_experience": [],
                               "research_interests": [" ", ""], "tags": ["", " "], "languages": None,
                               "years_experience": 0, "photo": " "}]).records[0]
        self.assertEqual({key: record.presence[key] for key in ("education", "academic_and_professional_experience", "research_interests", "tags", "languages", "years_experience", "avatar_url", "office")},
                         {"education": "null", "academic_and_professional_experience": "empty_list", "research_interests": "blank_list",
                          "tags": "blank_list", "languages": "null", "years_experience": "value", "avatar_url": "empty_string", "office": "missing"})
        self.assertEqual(record.fields, {"years_experience": 0})
        for values, expected in (({}, "missing"), ({"education": ""}, "empty_string"), ({"education": []}, "empty_list"),
                                 ({"education": [" "]}, "blank_list"), ({"education": ["Degree"]}, "value")):
            with self.subTest(values=values):
                self.assertEqual(self.source([{"name": "Ada Example", **values}]).records[0].presence["education"], expected)
        null_years = self.source([{"name": "Ada Example", "years_experience": None}]).records[0]
        self.assertEqual(null_years.presence["years_experience"], "null")
        self.assertNotIn("years_experience", null_years.fields)

    def test_lifecycle_axes_preserve_reviewed_evidence_without_asserting_fact_truth(self):
        for kind in ("departed", "transferred", "emeritus", "not_found"):
            basis = "complete_roster_absence" if kind == "not_found" else "official_statement"
            event = self.lifecycle_claim(kind, basis=basis, **({"inventory_complete": True} if kind == "not_found" else {}))
            relation = self.lifecycle_claim("active")
            with self.subTest(kind=kind):
                record = self.source([{"name": "Ada Example", "department": "Science", "role_category": "academic",
                                       "employment_event": event, "current_PolyU_relation": relation}]).records[0]
                lifecycle = record.observation["lifecycle"]
                self.assertEqual(lifecycle["employment_event"]["claim"], event)
                self.assertEqual(lifecycle["current_relation"]["claim"], relation)
                self.assertEqual(lifecycle["employment_event"]["status"], "reviewed_evidence")
                self.assertEqual(lifecycle["current_relation"]["status"], "reviewed_evidence")
                self.assertEqual(lifecycle["employment_event"]["pending_reasons"], [])
                self.assertEqual(record.fields, {})

    def test_lifecycle_missing_or_insufficient_evidence_is_pending_never_inferred(self):
        missing = self.source([{"name": "Ada Example"}]).records[0]
        self.assertNotIn("lifecycle", missing.observation)
        claim = {"version": 1, "kind": "departed"}
        record = self.source([{"name": "Ada Example", "employment_event": claim}]).records[0]
        self.assertEqual(record.observation["lifecycle"]["employment_event"]["pending_reasons"], ["missing_evidence", "missing_review_reason", "source_scope_incomplete"])
        claim = self.lifecycle_claim("not_found", basis="complete_roster_absence", inventory_complete=False)
        record = self.source([{"name": "Ada Example", "department": "Science", "role_category": "academic", "employment_event": claim}]).records[0]
        self.assertEqual(record.observation["lifecycle"]["employment_event"]["status"], "pending")
        self.assertEqual(record.observation["lifecycle"]["employment_event"]["pending_reasons"], ["roster_inventory_not_complete"])

    def test_lifecycle_malformed_or_scope_conflicting_evidence_fails(self):
        changes = ({"source_url": "https://polyu.edu.hk.example.org/a"}, {"source_url": "https://@polyu.edu.hk/a"},
                   {"basis": []}, {"basis": {}}, {"observed_at": "2026-10-05T10:00:00"},
                   {"excerpt_sha256": "0" * 64}, {"scope": {"department": "Other unit", "role_category": "academic"}},
                   {"basis": "complete_roster_absence", "inventory_complete": True})
        for change in changes:
            event = self.lifecycle_claim("departed")
            event["evidence"][0].update(change)
            with self.subTest(change=change), self.assertRaises(TeacherSyncError):
                self.source([{"name": "Ada Example", "department": "Science", "role_category": "academic", "employment_event": event}])
        for bad in ("departed", {"version": True, "kind": "departed"}, {"version": 1, "kind": "retired"}):
            with self.subTest(bad=bad), self.assertRaises(TeacherSyncError):
                self.source([{"name": "Ada Example", "employment_event": bad}])
        with self.assertRaisesRegex(TeacherSyncError, "conflicting current_relation"):
            self.source([{"name": "Ada Example", "current_relation": {"version": 1, "kind": "active"},
                          "current_PolyU_relation": {"version": 1, "kind": "none"}}])

    def test_supported_official_subdomain_evidence_and_equivalent_alias(self):
        for host in ("estudent.polyu.edu.hk", "research.polyu.edu.hk", "pol.polyu.edu.hk", "polyu.edu.hk"):
            claim = self.lifecycle_claim("honorary")
            claim["evidence"][0]["source_url"] = f"https://{host}/people/ada"
            with self.subTest(host=host):
                record = self.source([{"name": "Ada Example", "department": "Science", "role_category": "academic",
                                       "current_relation": claim, "current_PolyU_relation": claim}]).records[0]
                self.assertEqual(record.observation["lifecycle"]["current_relation"]["status"], "reviewed_evidence")

    def test_invalid_shapes_urls_hash_and_count_fail(self):
        for bad in ({"research_interests": ["A", {}]}, {"website_url": "relative/path"}, {"years_experience": True}, {"email": ["ada@example.org"]}, {"title": ["Professor"]}, {"tags": ["", {}]}, {"languages": "English"}):
            with self.subTest(bad=bad), self.assertRaises(TeacherSyncError):
                self.source([{"name": "Ada Example", **bad}])
        self.source([{"name": "Ada Example"}])
        path = Path(self.directory.name) / "manifest.json"
        manifest = json.loads(path.read_text())
        manifest["files"][0]["sha256"] = "0" * 64
        path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(TeacherSyncError, "SHA-256"):
            load_teacher_source(path)

    def test_source_key_does_not_depend_on_row_order(self):
        raw = {"name": "Ada Example", "department": "Science", "source_url": "https://example.org/list"}
        self.assertEqual(normalize_teacher(raw, namespace="x", file="teachers.json", row=0).source_key,
                         normalize_teacher(raw, namespace="x", file="teachers.json", row=50).source_key)


class TeacherSyncTests(SourceMixin, TestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self._baseline_teachers = list(Teacher.objects.order_by("pk").values("id", "name", "email", "department", "title", "rating_overall", "rating_reviews_count"))
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org", department="Original department",
                                              biography="Existing biography", rating_overall=8.5, rating_reviews_count=3)

    def row(self, **extra):
        return {"name": "Ada Example", "email": "ada@example.org", "department": "New listing department", "role_category": "academic", **extra}

    def reviewed_source(self, **extra):
        row = self.row(**extra)
        record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=0)
        return self.source([row], identity_decisions={record.source_key: {
            "teacher_id": str(self.teacher.pk), "raw_digest": record.raw_digest,
            "reason": "Synthetic reviewed person continuity; retain the legacy mailbox."}})

    def test_apply_reuses_locked_profiles_and_bindings(self):
        initial = self.source([self.row(title="Old title")])
        synchronize_teachers(initial, reviewed_plan=build_teacher_plan(initial))
        existing_id = TeacherSourceBinding.objects.get().pk
        rows = [self.row(title="New title", office="101")]
        for name in ("Emma", "Sarah", "Mike", "Ed"):
            person = Teacher.objects.create(name=f"{name} Example", email=f"{name.lower()}@example.org")
            rows.append({"name": person.name, "email": person.email, "department": "Unit", "office": name})
        source = self.source(rows)
        plan = build_teacher_plan(source)
        with CaptureQueriesContext(connections["default"]) as queries:
            result = synchronize_teachers(source, reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(), len(rows))
        self.assertEqual(TeacherAppointmentEvidence.objects.filter(binding_id=existing_id).count(), 2)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), len(rows) + 1)
        self.assertEqual(CatalogSyncRun.objects.get(pk=result["run_id"]).changes.count(), 3 * len(rows) - 1)
        self.assertEqual(build_teacher_plan(source)["payload"]["changes"], [])

        # Once the plan is revalidated, no per-row profile or binding reads are needed.
        sql = [query["sql"] for query in queries]
        start = next(i for i, query in enumerate(sql) if query.startswith('INSERT INTO "core_catalogsyncrun"'))
        self.assertEqual(sum(query.startswith("SELECT") and 'FROM "teachers_' in query for query in sql[start:]), 0)

    def test_reviewed_source_new_mailbox_owner_invalidates_plan_without_sync_writes(self):
        source = self.reviewed_source(email="new-mailbox@example.org")
        plan = build_teacher_plan(source)
        self.assertIn({"kind": "email", "value": "new-mailbox@example.org", "teacher_ids": []},
                      plan["payload"]["source_identifier_state"])
        other = Teacher.objects.create(name="Unmatched Other", email="new-mailbox@example.org")
        self.assertNotIn(str(other.pk), plan["payload"]["identity_state"])
        before = list(Teacher.objects.order_by("pk").values())
        with self.assertRaisesRegex(CommandError, "Reviewed plan drift"):
            synchronize_teachers(source, reviewed_plan=plan)
        self.assertEqual(list(Teacher.objects.order_by("pk").values()), before)
        self.assertFalse(TeacherSourceBinding.objects.exists())
        self.assertFalse(TeacherAppointmentEvidence.objects.exists())
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_reviewed_source_existing_profile_owner_removal_invalidates_plan(self):
        url = "https://www.polyu.edu.hk/sn/people/academic-staff/verified-person"
        owner = Teacher.objects.create(name="Unmatched Other", profile_url=url)
        source = self.reviewed_source(profile_url=url)
        plan = build_teacher_plan(source)
        self.assertIn({"kind": "profile_url", "value": url, "teacher_ids": [str(owner.pk)]},
                      plan["payload"]["source_identifier_state"])
        owner.profile_url = ""
        owner.save(update_fields=["profile_url"])
        with self.assertRaisesRegex(CommandError, "Reviewed plan drift"):
            synchronize_teachers(source, reviewed_plan=plan)
        self.assertFalse(TeacherSourceBinding.objects.exists())
        self.assertFalse(CatalogSyncRun.objects.exists())
        replacement = Teacher.objects.create(name="New Profile Owner", profile_url=url)
        replacement_state = build_teacher_plan(source)["payload"]["source_identifier_state"]
        self.assertIn({"kind": "profile_url", "value": url, "teacher_ids": [str(replacement.pk)]},
                      replacement_state)
        self.assertNotIn(str(owner.pk), next(item["teacher_ids"] for item in replacement_state
                                            if item["kind"] == "profile_url"))
        with self.assertRaisesRegex(CommandError, "Reviewed plan drift"):
            synchronize_teachers(source, reviewed_plan=plan)

    def test_source_identifier_state_is_deduplicated_sorted_and_keeps_all_owners(self):
        first = Teacher.objects.create(name="First Owner", email="shared@example.org")
        second = Teacher.objects.create(name="Second Owner", email="shared@example.org")
        rows = [self.row(), {"name": "Source Other", "email": "shared@example.org"}, self.row()]
        forward = build_teacher_plan(self.source(rows))["payload"]["source_identifier_state"]
        reverse = build_teacher_plan(self.source(list(reversed(rows))))["payload"]["source_identifier_state"]
        self.assertEqual(forward, reverse)
        self.assertEqual(forward, [
            {"kind": "email", "value": "ada@example.org", "teacher_ids": [str(self.teacher.pk)]},
            {"kind": "email", "value": "shared@example.org", "teacher_ids": sorted([str(first.pk), str(second.pk)])},
        ])

    def test_user_rating_change_does_not_invalidate_source_identifier_plan(self):
        source = self.reviewed_source(email="new-mailbox@example.org")
        plan = build_teacher_plan(source)
        Teacher.objects.filter(pk=self.teacher.pk).update(rating_overall=9.25, rating_reviews_count=4)
        self.assertEqual(build_teacher_plan(source), plan)
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.rating_overall, self.teacher.rating_reviews_count), (9.25, 4))
        self.assertEqual(self.teacher.email, "ada@example.org")

    def test_blank_lists_null_years_and_missing_education_preserve_stored_values(self):
        self.teacher.tags = ["Existing tag"]
        self.teacher.languages = ["English"]
        self.teacher.academic_and_professional_experience = "Existing career"
        self.teacher.years_experience = 5
        self.teacher.save(update_fields=["tags", "languages", "academic_and_professional_experience", "years_experience"])
        course = Course.objects.create(subject_code="BLANK1", title="Protected course", term_year=2024, term_semester="spring",
                                        terms=[{"year": 2024, "semester": "spring"}])
        course.teachers.add(self.teacher)
        source = self.source([self.row(tags=[" ", ""], languages=["\t"], education=None,
                                       academic_and_professional_experience=[], years_experience=None)])
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["counts"]["lifecycle_claims"], 0)
        self.assertEqual(plan["payload"]["lifecycle_pending"], [])
        self.assertEqual(plan["payload"]["bindings"][0]["evidence"]["field_presence"]["tags"], "blank_list")
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db(); course.refresh_from_db()
        self.assertEqual((self.teacher.tags, self.teacher.languages, self.teacher.academic_and_professional_experience, self.teacher.years_experience),
                         (["Existing tag"], ["English"], "Existing career", 5))
        self.assertEqual(set(course.teachers.values_list("pk", flat=True)), {self.teacher.pk})
        second = build_teacher_plan(source)
        self.assertEqual(second["payload"]["counts"]["teacher_updated"], 0)
        self.assertEqual(second["payload"]["bindings"], [])
        self.assertEqual(second["payload"]["observations"], [])

    def test_zero_years_and_explicit_reviewed_list_clear_remain_supported(self):
        self.teacher.tags = ["Existing tag"]
        self.teacher.years_experience = 5
        self.teacher.save(update_fields=["tags", "years_experience"])
        raw = self.row(tags=[" "], years_experience=0)
        record = normalize_teacher(raw, namespace="test-polyu", file="teachers.json", row=0)
        source = self.source([raw], field_decisions={str(self.teacher.pk): {"tags": {"value": [], "clear": True,
                              "reason": "Explicit test-only reviewer decision to remove tags", "source_keys": [record.source_key]}}})
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["changes"][0]["after"], {"tags": [], "years_experience": 0})
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.tags, [])
        self.assertEqual(self.teacher.years_experience, 0)

    def test_lifecycle_pending_is_reported_and_observed_without_changing_identity(self):
        source = self.source([self.row(employment_event={"version": 1, "kind": "transferred"})])
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["coverage"], "partial")
        self.assertEqual(plan["payload"]["counts"]["lifecycle_pending_claims"], 1)
        self.assertEqual(plan["payload"]["counts"]["lifecycle_reviewed_evidence"], 0)
        self.assertEqual(plan["payload"]["lifecycle_pending"][0]["teacher_id"], str(self.teacher.pk))
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.name, self.teacher.email, self.teacher.department), ("Ada Example", "ada@example.org", "Original department"))
        observation = TeacherAppointmentEvidence.objects.get(binding__teacher=self.teacher).observation
        self.assertEqual(observation["lifecycle"]["employment_event"]["status"], "pending")
        repeat = build_teacher_plan(source)
        self.assertEqual(repeat["payload"]["observations"], [])
        self.assertEqual(repeat["payload"]["counts"]["lifecycle_pending_claims"], 1)
        self.assertEqual(repeat["payload"]["changes"], [])
        # Unmatched claims remain visible too; no Teacher is invented for them.
        unresolved = build_teacher_plan(self.source([{"name": "Unbound Person", "employment_event": {"version": 1, "kind": "departed"}}]))
        self.assertIsNone(unresolved["payload"]["lifecycle_pending"][0]["teacher_id"])
        self.assertEqual(unresolved["payload"]["counts"]["teacher_created"], 0)

    def test_all_lifecycle_event_kinds_are_distinct_immutable_observations(self):
        course = Course.objects.create(subject_code="EVENT1", title="Historical course", term_year=2024, term_semester="spring",
                                        terms=[{"year": 2024, "semester": "spring"}])
        course.teachers.add(self.teacher)
        for kind in ("departed", "transferred", "emeritus", "not_found"):
            event = self.lifecycle_claim(kind, basis="complete_roster_absence" if kind == "not_found" else "official_statement",
                                         **({"inventory_complete": True} if kind == "not_found" else {}))
            source = self.source([self.row(department="Science", employment_event=event, current_relation=self.lifecycle_claim("adjunct"))])
            plan = build_teacher_plan(source)
            self.assertEqual(plan["payload"]["counts"]["lifecycle_claims"], 2)
            self.assertEqual(plan["payload"]["counts"]["lifecycle_reviewed_evidence"], 2)
            self.assertEqual(plan["payload"]["lifecycle_pending"], [])
            synchronize_teachers(source, reviewed_plan=plan)
        observations = TeacherAppointmentEvidence.objects.filter(binding__teacher=self.teacher)
        self.assertEqual({o.observation["lifecycle"]["employment_event"]["claim"]["kind"] for o in observations},
                         {"departed", "transferred", "emeritus", "not_found"})
        self.assertEqual(observations.count(), 4)
        self.teacher.refresh_from_db(); course.refresh_from_db()
        self.assertEqual(self.teacher.department, "Original department")
        self.assertEqual((self.teacher.rating_overall, self.teacher.rating_reviews_count), (8.5, 3))
        self.assertEqual(set(course.teachers.values_list("pk", flat=True)), {self.teacher.pk})
        self.assertEqual(course.terms, [{"year": 2024, "semester": "spring"}])

    def test_profile_update_preserves_identity_ratings_and_course_graph(self):
        course = Course.objects.create(subject_code="SYNC1", title="Protected title", term_year=2024, term_semester="spring",
                                        terms=[{"year": 2024, "semester": "spring"}], ai_summary="Existing summary")
        course.teachers.add(self.teacher)
        source = self.source([self.row(title="New verified title", education=["Degree"], research_interests=["A", "B"], biography=None)])
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["counts"]["teacher_updated"], 1)
        # Automatic profile fields retain the original identity-only shape.
        self.assertEqual(plan["payload"]["changes"][0]["evidence"], [plan["payload"]["bindings"][0]["evidence"]])
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db(); course.refresh_from_db()
        self.assertEqual(self.teacher.title, "New verified title")
        self.assertEqual(self.teacher.department, "Original department")
        self.assertEqual(self.teacher.email, "ada@example.org")
        self.assertEqual(self.teacher.biography, "Existing biography")
        self.assertEqual((self.teacher.rating_overall, self.teacher.rating_reviews_count), (8.5, 3))
        self.assertEqual(list(course.teachers.values_list("pk", flat=True)), [self.teacher.pk])
        self.assertEqual(course.ai_summary, "Existing summary")
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 1)
        self.assertEqual(set(Teacher.objects.values_list("pk", flat=True)), {row["id"] for row in self._baseline_teachers} | {self.teacher.pk})
        self.assertEqual(list(Teacher.objects.exclude(pk=self.teacher.pk).order_by("pk").values("id", "name", "email", "department", "title", "rating_overall", "rating_reviews_count")), self._baseline_teachers)

    def test_same_input_replans_to_noop(self):
        source = self.source([self.row(title="New title")])
        synchronize_teachers(source, reviewed_plan=build_teacher_plan(source))
        second = build_teacher_plan(source)
        self.assertEqual(second["payload"]["counts"]["teacher_updated"], 0)
        self.assertEqual(second["payload"]["bindings"], [])
        self.assertEqual(second["payload"]["observations"], [])
        synchronize_teachers(source, reviewed_plan=second)
        self.assertEqual(TeacherSourceBinding.objects.count(), 1)
        self.assertEqual(TeacherAppointmentEvidence.objects.count(), 1)

    def test_changed_observation_body_with_original_digest_blocks_preview_and_apply(self):
        initial = self.source([self.row(title="Initial")])
        synchronize_teachers(initial, reviewed_plan=build_teacher_plan(initial))
        updated = self.source([self.row(title="Updated")])
        plan = build_teacher_plan(updated)
        observation = TeacherAppointmentEvidence.objects.get(binding__teacher=self.teacher)
        observation.observation["title"] = "Changed outside sync"
        observation.save(update_fields=["observation"])
        with self.assertRaisesRegex(TeacherSyncError, "Stored observation digest mismatch"):
            build_teacher_plan(initial)
        with self.assertRaisesRegex(TeacherSyncError, "Stored observation digest mismatch"):
            synchronize_teachers(updated, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "Initial")
        self.assertEqual(TeacherAppointmentEvidence.objects.filter(binding__teacher=self.teacher).count(), 1)
        self.assertEqual(CatalogSyncRun.objects.count(), 1)

    def test_duplicate_context_keeps_first_binding_evidence_and_distinct_observations(self):
        source = self.source([self.row(), self.row(title="Updated")])
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["counts"]["bindings_created"], 1)
        self.assertEqual(plan["payload"]["bindings"][0]["evidence"]["raw_digest"], source.records[0].raw_digest)
        self.assertEqual(plan["payload"]["counts"]["observations_created"], 2)
        synchronize_teachers(source, reviewed_plan=plan)
        repeat = build_teacher_plan(source)
        self.assertEqual(repeat["payload"]["bindings"], [])
        self.assertEqual(repeat["payload"]["observations"], [])

    def test_name_only_is_candidate_not_match_and_identifiers_disagree(self):
        source = self.source([{"name": "Ada Example", "department": "Original department", "title": "Do not update"}])
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["counts"]["teacher_updated"], 0)
        self.assertEqual(plan["payload"]["deferred"][0]["candidates"], [str(self.teacher.pk)])
        self.teacher.orcid_id = "old-orcid"; self.teacher.save(update_fields=["orcid_id"])
        source = self.source([self.row(orcid={"id": "different-orcid"}, title="Do not update")])
        self.assertEqual(build_teacher_plan(source)["payload"]["counts"]["deferred_records"], 1)

    def test_source_conflict_defers_only_conflicting_field(self):
        source = self.source([self.row(title="Title A", phone="123"), self.row(title="Title B", phone="123")])
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["counts"]["field_conflicts"], 1)
        self.assertNotIn("title", plan["payload"]["changes"][0]["after"])
        self.assertEqual(plan["payload"]["changes"][0]["after"]["phone"], "123")

    def test_rating_change_is_allowed_but_profile_and_identity_drift_block(self):
        source = self.source([self.row(title="New title")])
        plan = build_teacher_plan(source)
        Teacher.objects.filter(pk=self.teacher.pk).update(rating_reviews_count=99)
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.rating_reviews_count, 99)
        source = self.source([self.row(title="Next title")])
        plan = build_teacher_plan(source)
        Teacher.objects.filter(pk=self.teacher.pk).update(title="Administrator title")
        with self.assertRaisesRegex(CommandError, "drift"):
            synchronize_teachers(source, reviewed_plan=plan)

    def test_failed_write_rolls_back_profiles_bindings_and_ledger(self):
        source = self.source([self.row(title="New title")])
        plan = build_teacher_plan(source)
        with mock.patch("teachers.services.teacher_sync.record_change", side_effect=RuntimeError("injected failure")):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "")
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)
        self.assertEqual(CatalogSyncRun.objects.count(), 0)
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db(); self.assertEqual(self.teacher.title, "New title")

    def test_one_context_cannot_bind_two_teachers(self):
        values = {"namespace": "x", "relation_key": "one", "context_digest": "1" * 64, "binding_kind": "profile"}
        TeacherSourceBinding.objects.create(**values, teacher=self.teacher)
        other = Teacher.objects.create(name="Other")
        with self.assertRaises(IntegrityError), transaction.atomic():
            TeacherSourceBinding.objects.create(**values, teacher=other)

    def test_explicit_reviewed_clear_and_identity_alias(self):
        row = self.row(name="Ada Renamed", biography=None)
        record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=0)
        source = self.source([row], identity_decisions={record.source_key: {"teacher_id": str(self.teacher.pk), "raw_digest": record.raw_digest, "reason": "Official alias verified"}},
                             field_decisions={str(self.teacher.pk): {"biography": {"value": "", "clear": True, "reason": "Official removal confirmed", "source_keys": [record.source_key]}}})
        synchronize_teachers(source, reviewed_plan=build_teacher_plan(source))
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.biography, "")
        self.assertEqual(self.teacher.name, "Ada Example")

    def test_reviewed_aliases_with_one_independent_owner_share_a_personal_profile(self):
        url = "https://www.polyu.edu.hk/science/people/ada/"
        rows = [self.row(profile_url=url), self.row(name="Ada Published Alias", department="Other verified appointment", profile_url=url)]
        # Both names must be reviewed: one matching the legacy display name
        # does not prove exclusive ownership of a shared current mailbox.
        decisions = {}
        for index, row in enumerate(rows):
            record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=index)
            decisions[record.source_key] = {"raw_digest": record.raw_digest, "teacher_id": str(self.teacher.pk),
                "reason": "Synthetic fixture: this exact published alias and mailbox ownership were reviewed"}
        source = self.source(rows, identity_decisions=decisions)
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["deferred"], [])
        self.assertEqual(plan["payload"]["field_conflicts"], [])
        self.assertEqual(plan["payload"]["changes"][0]["after"], {"profile_url": url})
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.profile_url, url)
        self.assertEqual(build_teacher_plan(source)["payload"]["changes"], [])

    def test_unresolved_alias_keeps_shared_profile_ambiguous(self):
        url = "https://www.polyu.edu.hk/science/people/ada/"
        rows = [self.row(profile_url=url), self.row(name="Ada Published Alias", department="Other verified appointment", profile_url=url),
                {"name": "Unresolved Person", "email": "unbound@example.org", "department": "Other department", "profile_url": url}]
        decisions = {}
        for index, row in enumerate(rows[:2]):
            record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=index)
            decisions[record.source_key] = {"raw_digest": record.raw_digest, "teacher_id": str(self.teacher.pk),
                "reason": "Synthetic fixture: this occurrence's alias and mailbox ownership were reviewed"}
        source = self.source(rows, identity_decisions=decisions)
        plan = build_teacher_plan(source)
        self.assertEqual(len(plan["payload"]["deferred"]), 1)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertTrue(plan["payload"]["field_conflicts"])

    def test_profile_only_review_does_not_prove_ambiguous_person_page(self):
        url = "https://www.polyu.edu.hk/science/people/ada/"
        rows = [{"name": "Ada Example", "department": "Science", "profile_url": url},
                {"name": "Ada Published Alias", "department": "Other verified appointment", "profile_url": url}]
        decisions = {}
        for index, row in enumerate(rows):
            record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=index)
            decisions[record.source_key] = {"raw_digest": record.raw_digest, "teacher_id": str(self.teacher.pk),
                "reason": "Synthetic fixture explicitly lacks an independent non-profile identifier"}
        plan = build_teacher_plan(self.source(rows, identity_decisions=decisions))
        self.assertEqual(plan["payload"]["deferred"], [])
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertTrue(plan["payload"]["field_conflicts"])

    def test_shared_roster_url_is_not_a_person_identifier_or_profile_override(self):
        Teacher.objects.create(name="Grace Example", email="grace@example.org", department="Science")
        shared = "https://example.org/people/supporting-staff"
        source = self.source([self.row(title="Ada title", profile_url=shared),
                              {"name": "Grace Example", "email": "grace@example.org", "department": "New listing department",
                               "role_category": "academic", "title": "Grace title", "profile_url": shared}])
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["counts"]["teacher_updated"], 2)
        self.assertEqual(plan["payload"]["counts"]["deferred_records"], 0)
        self.assertEqual(len(plan["payload"]["bindings"]), 2)
        self.assertEqual(len(plan["payload"]["field_conflicts"]), 2)
        self.assertTrue(all("profile_url" not in change["after"] for change in plan["payload"]["changes"]))
        synchronize_teachers(source, reviewed_plan=plan)
        self.assertEqual(TeacherSourceBinding.objects.count(), 2)

    def test_preserved_legacy_duplicate_ids_are_not_misreported_as_a_roster_page(self):
        url = "https://www.polyu.edu.hk/science/people/ada/"
        other = Teacher.objects.create(name="Ada Historical Alias", email=self.teacher.email, department="Second legacy context")
        rows = [self.row(profile_url=url), self.row(name=other.name, department="Other verified appointment", profile_url=url)]
        decisions = {}
        for index, (row, teacher) in enumerate(zip(rows, (self.teacher, other), strict=True)):
            record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=index)
            decisions[record.source_key] = {"raw_digest": record.raw_digest, "teacher_id": str(teacher.pk),
                "reason": "Synthetic fixture: distinct historical contexts are retained without a UUID merge"}
        plan = build_teacher_plan(self.source(rows, identity_decisions=decisions))
        self.assertEqual(plan["payload"]["deferred"], [])
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(len(plan["payload"]["field_conflicts"]), 2)
        for conflict in plan["payload"]["field_conflicts"]:
            self.assertEqual(conflict["reason_code"], "shared_profile_single_target_not_proven")
            self.assertNotIn("roster", conflict["reason"])
        self.assertEqual(set(plan["payload"]["identity_state"]), {str(self.teacher.pk), str(other.pk)})

    def test_genuinely_shared_source_identity_defers_every_target(self):
        Teacher.objects.create(name="Grace Example", email="grace@example.org", department="Science")
        source = self.source([self.row(source_id="bad-shared-id", title="Ada title"),
                              {"name": "Grace Example", "email": "grace@example.org", "department": "New listing department",
                               "role_category": "academic", "source_id": "bad-shared-id", "title": "Grace title"}])
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["counts"]["deferred_records"], 2)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["bindings"], [])

    def legacy_shared_profile_hold_fixture(self):
        self.teacher.profile_url = "https://example.org/ada-primary-legacy/"
        self.teacher.save(update_fields=["profile_url"])
        other = Teacher.objects.create(name="Ada Historical Alias", email=self.teacher.email,
                                       department="Second legacy context", profile_url="https://example.org/ada-second-legacy/")
        url = "https://www.polyu.edu.hk/science/people/ada/"
        rows = [self.row(profile_url=url), self.row(name=other.name, department="Other verified appointment", profile_url=url)]
        identities, holds = {}, {}
        for index, (row, teacher) in enumerate(zip(rows, (self.teacher, other), strict=True)):
            record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=index)
            identities[record.source_key] = {"raw_digest": record.raw_digest, "teacher_id": str(teacher.pk),
                "reason": "Fixture preserves independently reviewed distinct legacy contexts"}
            holds[str(teacher.pk)] = {"profile_url": {"value": teacher.profile_url,
                "before_value": teacher.profile_url, "retain": True, "source_keys": [record.source_key],
                "reason": "Exact no-write hold; old URI reachability is not certified"}}
        return rows, identities, holds, url

    def test_exact_reviewed_hold_preserves_two_historical_profiles_and_repeats(self):
        rows, identities, holds, _ = self.legacy_shared_profile_hold_fixture()
        before = list(Teacher.objects.order_by("id").values())
        source = self.source(rows, identity_decisions=identities, field_decisions=holds)
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["field_conflicts"], [])
        self.assertEqual(plan["payload"]["counts"]["matched_teachers"], 2)
        synchronize_teachers(source, reviewed_plan=plan)
        self.assertEqual(before, list(Teacher.objects.order_by("id").values()))
        repeat = build_teacher_plan(source)
        self.assertEqual(repeat["payload"]["changes"], [])
        self.assertEqual(repeat["payload"]["field_conflicts"], [])
        self.assertEqual(repeat["payload"]["counts"]["bindings_created"], 0)
        self.assertEqual(repeat["payload"]["counts"]["observations_created"], 0)

    def test_shared_profile_hold_cannot_bypass_exact_before_or_source_key_guards(self):
        rows, identities, holds, _ = self.legacy_shared_profile_hold_fixture()
        for defect in ("changed_before", "foreign_source_key", "clear_and_retain"):
            with self.subTest(defect=defect):
                broken = json.loads(json.dumps(holds))
                decision = broken[str(self.teacher.pk)]["profile_url"]
                if defect == "changed_before":
                    decision["before_value"] = "https://example.org/unreviewed/"
                elif defect == "foreign_source_key":
                    decision["source_keys"] = ["unreviewed-source-key"]
                else:
                    decision["clear"] = True
                source = self.source(rows, identity_decisions=identities, field_decisions=broken)
                with self.assertRaises(TeacherSyncError):
                    build_teacher_plan(source)

    def test_new_shared_profile_value_is_still_not_authorized_by_a_field_choice(self):
        rows, identities, holds, url = self.legacy_shared_profile_hold_fixture()
        decision = holds[str(self.teacher.pk)]["profile_url"]
        decision.pop("retain")
        decision["value"] = url
        from core.catalog_sync import database_identity
        for identity in identities.values():
            teacher = Teacher.objects.get(pk=identity["teacher_id"])
            guard = {"target_identifiers": {"profile_url": teacher_identifiers(teacher)["profile_url"]},
                     "expected_existing_context": {field: getattr(teacher, field) for field in ("name", "email", "department")}}
            identity.update(guard)
            holds[str(teacher.pk)]["profile_url"].update(guard)
        source = self.source(rows, identity_decisions=identities, field_decisions=holds, version=2,
                             compiled_for_database_identity=database_identity(),
                             required_features=["review_before_value_v1"])
        with self.assertRaisesMessage(TeacherSyncError, "does not select a source value"):
            build_teacher_plan(source)


class TeacherTransactionTests(SourceMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org", department="Science", rating_reviews_count=3)

    def test_concurrent_rating_write_waits_and_is_not_overwritten(self):
        if connections["default"].vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL row locks and independent connections")
        source = self.source([{"name": "Ada Example", "email": "ada@example.org", "department": "Science", "title": "Updated title"}])
        plan = build_teacher_plan(source)
        started = threading.Event()
        original_record_change = teacher_sync.record_change
        with ThreadPoolExecutor(max_workers=1) as executor:
            futures = []

            def update_rating():
                try:
                    with connections["default"].cursor() as cursor:
                        cursor.execute("SET statement_timeout = '10s'")
                    started.set()
                    Teacher.objects.filter(pk=self.teacher.pk).update(rating_reviews_count=17, rating_overall=9.0)
                finally:
                    connections["default"].close()

            def during_write(*args, **kwargs):
                if args[1] == "teachers.Teacher" and not futures:
                    futures.append(executor.submit(update_rating))
                    self.assertTrue(started.wait(timeout=5))
                return original_record_change(*args, **kwargs)

            with mock.patch("teachers.services.teacher_sync.record_change", side_effect=during_write):
                synchronize_teachers(source, reviewed_plan=plan)
            futures[0].result(timeout=12)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "Updated title")
        self.assertEqual((self.teacher.rating_reviews_count, self.teacher.rating_overall), (17, 9.0))

    def test_cache_failure_reports_committed_data_instead_of_rollback(self):
        source = self.source([{"name": "Ada Example", "email": "ada@example.org", "department": "Science", "title": "Updated title"}])
        plan = build_teacher_plan(source)
        with mock.patch("teachers.services.teachers_stats.cache.delete_many", side_effect=RuntimeError("cache unavailable")):
            result = synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual(self.teacher.title, "Updated title")
        self.assertEqual(result["postprocess_status"], "failed")
        self.assertEqual(CatalogSyncRun.objects.get(pk=result["run_id"]).status, "applied")
