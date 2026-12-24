"""Offline roster scope and reviewed upstream-value boundaries; no SQL writes."""
from __future__ import annotations

import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

from teachers.services.teacher_source import TeacherSyncError, digest, load_teacher_source, normalize_teacher


class TeacherRosterScopeTests(SimpleTestCase):
    def normalize(self, raw, scope=None, holds=None):
        return normalize_teacher(raw, namespace="test", file="teachers/people.json", row=0,
                                 document_scope=scope, upstream_value_holds=holds)

    def test_same_person_in_two_document_roles_has_distinct_binding_contexts_and_original_digest(self):
        raw = {"name": "Ada Example", "dept_name": "Science", "email": "ada@polyu.edu.hk"}
        first = self.normalize(raw, {"dept_name": "Science", "role_label": "Academic and Teaching Staff"})
        second = self.normalize(raw, {"dept_name": "Science", "role_label": "Programme Leaders"})
        self.assertEqual(first.relation_key, second.relation_key)
        self.assertNotEqual(first.context_digest, second.context_digest)
        self.assertNotEqual(first.source_key, second.source_key)
        self.assertEqual(first.raw_digest, digest(raw))
        self.assertEqual(second.raw_digest, digest(raw))
        self.assertNotIn("role_category", raw)
        self.assertEqual(first.observation["role_category"], "Academic and Teaching Staff")

    def test_document_scope_preserves_roster_context_without_creating_profile_fields(self):
        raw = {"name": "Ada Example", "email": "ada@polyu.edu.hk"}
        scope = {"dept_abbr": "SCI", "dept_name": "Science", "role_label": "Research Students",
                 "source_url": "https://www.polyu.edu.hk/science/people/", "last_updated": "2026-10-06T09:00:00+00:00"}
        record = self.normalize(raw, scope)
        self.assertEqual(record.department, "Science")
        self.assertEqual(record.observation["source_document"], scope)
        self.assertEqual(record.observation["source_url"], scope["source_url"])
        self.assertEqual(record.observation["role_category"], scope["role_label"])
        self.assertEqual(record.fields, {})
        self.assertEqual(record.raw_digest, digest(raw))

    def test_contradictory_row_document_scope_is_not_overwritten(self):
        scope = {"dept_abbr": "SCI", "dept_name": "Science", "role_label": "Academic",
                 "source_url": "https://www.polyu.edu.hk/science/people/"}
        conflicts = ({"department": "Another unit"}, {"dept_name": "Another unit"}, {"dept_abbr": "OTHER"},
                     {"role_category": "Technical"}, {"source_url": "https://www.polyu.edu.hk/other/people/"})
        for values in conflicts:
            with self.subTest(values=values), self.assertRaisesRegex(TeacherSyncError, "contradictory row/document"):
                self.normalize({"name": "Ada Example", **values}, scope)
        self.normalize({"name": "Ada Example", "department": "Science", "role_category": "Academic",
                        "source_url": scope["source_url"], "dept_abbr": "SCI"}, scope)

    def test_malformed_official_emails_remain_evidence_but_never_strong_identity(self):
        values = ("ada.example@polyu.edu.hk@polyu.edu.hk", "grace.example@connect .polyu.hk",
                  "mira.example@connect.polyu,hk")
        for value in values:
            raw = {"name": "Ada Example", "email": value, "profile_url": "https://www.polyu.edu.hk/people/ada/"}
            with self.subTest(value=value):
                record = self.normalize(raw)
                self.assertEqual(record.email, value)
                self.assertEqual(record.observation["email"], value)
                self.assertEqual(record.identifiers["email"], "")
                self.assertEqual(record.relation_key, "https://www.polyu.edu.hk/people/ada")
                self.assertEqual(record.observation["validation_issues"][0]["reason_code"], "invalid_published_email_not_identity")
                self.assertEqual(record.raw_digest, digest(raw))

    def test_valid_visitor_email_casefolds_without_changing_published_email(self):
        record = self.normalize({"name": "Ada Visitor", "email": "Ada.Visitor@CBS.DK"})
        self.assertEqual(record.email, "Ada.Visitor@CBS.DK")
        self.assertEqual(record.identifiers["email"], "ada.visitor@cbs.dk")
        self.assertEqual(record.relation_key, "email:ada.visitor@cbs.dk")
        self.assertNotIn("validation_issues", record.observation)


class TeacherUpstreamURLHoldTests(SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.raw = {"name": "Ada Example", "dept_name": "Science", "email": "ada@polyu.edu.hk",
                    "source_url": "https://www.polyu.edu.hk/science/people/",
                    "website": {"name": "Curriculum Vitae", "url": "https://www.polyu.edu.hk/science/Ada Example.pdf"}}
        excerpt = '<a href="https://www.polyu.edu.hk/science/Ada Example.pdf">Curriculum Vitae</a>'
        self.hold = {"file": "teachers/people.json", "row": 0, "raw_digest": digest(self.raw),
                     "field": "website_url", "value": self.raw["website"]["url"], "source_url": self.raw["source_url"],
                     "reason": "Synthetic explicit review: official href contains spaces; retain the source without guessing an encoded replacement.",
                     "evidence": [{"source_url": self.raw["source_url"], "observed_at": "2026-10-06T09:00:00+00:00",
                                   "excerpt": excerpt, "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(),
                                   "reviewer_kind": "agent_investigated"}]}

    def normalize(self, raw=None, hold=None):
        return normalize_teacher(raw or self.raw, namespace="test", file="teachers/people.json", row=0,
                                 upstream_value_holds={"website_url": self.hold if hold is None else hold})

    def write_source(self, holds):
        teachers = self.root / "teachers"
        teachers.mkdir(exist_ok=True)
        content = json.dumps({"dept_name": "Science", "role_label": "Academic and Teaching Staff",
                              "source_url": self.raw["source_url"], "teachers": [self.raw]}, ensure_ascii=False).encode()
        (teachers / "people.json").write_bytes(content)
        manifest = {"version": 1, "namespace": "test", "release": "fixture", "total_records": 1,
                    "files": [{"path": "teachers/people.json", "sha256": hashlib.sha256(content).hexdigest(), "records": 1}],
                    "upstream_value_holds": holds}
        path = self.root / "manifest.json"
        path.write_text(json.dumps(manifest))
        return path, content

    def test_explicit_hold_preserves_exact_raw_source_and_excludes_only_bad_write_candidate(self):
        before = copy.deepcopy(self.raw)
        record = self.normalize()
        self.assertNotIn("website_url", record.fields)
        self.assertNotIn("website_name", record.fields)
        self.assertEqual(record.presence["website_url"], "value")
        issue = record.observation["validation_issues"][0]
        self.assertEqual(issue["value"], self.raw["website"]["url"])
        self.assertEqual(issue["reason_code"], "reviewed_upstream_invalid_url_held")
        self.assertEqual(issue["evidence"], self.hold["evidence"])
        self.assertEqual(issue["paired_fields_held"], ["website_name"])
        self.assertEqual(issue["paired_field_values"], {"website_name": ["Curriculum Vitae"]})
        self.assertEqual(issue["paired_source_values"], {"website": self.raw["website"]})
        self.assertEqual(record.raw_digest, digest(before))
        self.assertEqual(self.raw, before)

    def test_invalid_url_without_policy_still_fails(self):
        with self.assertRaisesRegex(TeacherSyncError, "invalid absolute URL"):
            normalize_teacher(self.raw, namespace="test", file="teachers/people.json", row=0)

    def test_single_value_hold_cannot_discard_a_conflicting_valid_candidate(self):
        raw = copy.deepcopy(self.raw)
        raw["website_url"] = self.raw["website"]["url"]
        raw["website"]["url"] = "https://www.polyu.edu.hk/science/ada.pdf"
        hold = copy.deepcopy(self.hold)
        hold["raw_digest"] = digest(raw)
        with self.assertRaisesRegex(TeacherSyncError, "cannot discard conflicting"):
            self.normalize(raw, hold)

    def test_url_hold_cannot_silently_drop_conflicting_flat_and_nested_website_labels(self):
        raw = copy.deepcopy(self.raw)
        raw["website_name"] = "Personal Website"
        hold = copy.deepcopy(self.hold)
        hold["raw_digest"] = digest(raw)
        with self.assertRaisesRegex(TeacherSyncError, "cannot discard conflicting website labels"):
            self.normalize(raw, hold)

    def test_matching_flat_and_nested_website_labels_are_both_preserved_as_held_evidence(self):
        raw = copy.deepcopy(self.raw)
        raw["website_name"] = raw["website"]["name"]
        hold = copy.deepcopy(self.hold)
        hold["raw_digest"] = digest(raw)
        record = self.normalize(raw, hold)
        self.assertNotIn("website_name", record.fields)
        self.assertNotIn("website_url", record.fields)
        issue = record.observation["validation_issues"][0]
        self.assertEqual(issue["paired_source_values"], {"website": raw["website"], "website_name": raw["website_name"]})

    def test_stale_hold_cannot_suppress_changed_values_or_identity(self):
        changes = ({"raw_digest": "0" * 64}, {"value": "other"}, {"row": 1}, {"file": "teachers/other.json"},
                   {"field": "profile_url"}, {"source_url": "https://www.polyu.edu.hk/other/"})
        for values in changes:
            hold = copy.deepcopy(self.hold)
            hold.update(values)
            with self.subTest(values=values), self.assertRaisesRegex(TeacherSyncError, "stale upstream URL hold"):
                self.normalize(hold=hold)

    def test_nonofficial_or_credentialed_source_cannot_authorize_invalid_values(self):
        for url in ("https://polyu.edu.hk.example.org/people/", "https://@polyu.edu.hk/people/", "https://example.org/people/"):
            raw = copy.deepcopy(self.raw)
            raw["source_url"] = url
            hold = copy.deepcopy(self.hold)
            hold.update(raw_digest=digest(raw), source_url=url)
            hold["evidence"][0]["source_url"] = url
            with self.subTest(url=url), self.assertRaisesRegex(TeacherSyncError, "official.*source"):
                self.normalize(raw, hold)

    def test_missing_review_and_corrupt_or_naive_evidence_refuses_hold(self):
        changes = ({"excerpt_sha256": "0" * 64}, {"observed_at": "2026-10-06T09:00:00"},
                   {"reviewer_kind": "unreviewed"}, {"source_url": "https://www.polyu.edu.hk/another/"})
        for values in changes:
            hold = copy.deepcopy(self.hold)
            hold["evidence"][0].update(values)
            with self.subTest(values=values), self.assertRaises(TeacherSyncError):
                self.normalize(hold=hold)
        hold = copy.deepcopy(self.hold)
        hold["evidence"] = []
        with self.assertRaisesRegex(TeacherSyncError, "reviewed evidence"):
            self.normalize(hold=hold)

    def test_exact_official_personal_detail_can_evidence_its_field_but_unrelated_page_cannot(self):
        raw = copy.deepcopy(self.raw)
        raw["profile_url"] = "https://www.polyu.edu.hk/science/people/ada-example/"
        hold = copy.deepcopy(self.hold)
        hold["raw_digest"] = digest(raw)
        hold["evidence"][0]["source_url"] = raw["profile_url"]
        record = self.normalize(raw, hold)
        self.assertEqual(record.observation["validation_issues"][0]["evidence"][0]["source_url"], raw["profile_url"])
        self.assertNotIn("website_url", record.fields)
        hold["evidence"][0]["source_url"] = "https://www.polyu.edu.hk/science/people/somebody-else/"
        with self.assertRaisesRegex(TeacherSyncError, "exact personal profile"):
            self.normalize(raw, hold)

    def test_nonofficial_personal_profile_cannot_become_hold_evidence(self):
        raw = copy.deepcopy(self.raw)
        raw["profile_url"] = "https://polyu.edu.hk.example.org/ada/"
        hold = copy.deepcopy(self.hold)
        hold["raw_digest"] = digest(raw)
        hold["evidence"][0]["source_url"] = raw["profile_url"]
        with self.assertRaisesRegex(TeacherSyncError, "exact personal profile"):
            self.normalize(raw, hold)

    def test_hold_cannot_hide_a_valid_url_or_an_absent_field(self):
        raw = copy.deepcopy(self.raw)
        raw["website"]["url"] = "https://www.polyu.edu.hk/science/ada.pdf"
        hold = copy.deepcopy(self.hold)
        hold.update(raw_digest=digest(raw), value=raw["website"]["url"])
        with self.assertRaisesRegex(TeacherSyncError, "actual invalid URL"):
            self.normalize(raw, hold)
        raw.pop("website")
        hold["raw_digest"] = digest(raw)
        with self.assertRaisesRegex(TeacherSyncError, "actual invalid URL"):
            self.normalize(raw, hold)

    def test_manifest_scope_and_holds_leave_copied_input_bytes_unchanged(self):
        path, original = self.write_source([self.hold])
        source = load_teacher_source(path)
        self.assertEqual((self.root / "teachers/people.json").read_bytes(), original)
        self.assertEqual(source.records[0].raw_digest, digest(self.raw))
        self.assertEqual(source.records[0].observation["role_category"], "Academic and Teaching Staff")
        self.assertNotIn("website_url", source.records[0].fields)
        self.assertNotIn("website_name", source.records[0].fields)

    def test_duplicate_or_absent_manifest_hold_refuses(self):
        for holds, pattern in (([self.hold, self.hold], "Duplicate"),
                               ([{**self.hold, "row": 2}], "invalid absolute URL")):
            path, _ = self.write_source(holds)
            with self.subTest(pattern=pattern), self.assertRaisesRegex(TeacherSyncError, pattern):
                load_teacher_source(path)

    def test_preparation_failure_publishes_no_partial_release_and_can_retry(self):
        _, original = self.write_source([])
        destination = self.root / "prepared"
        with self.assertRaisesRegex(CommandError, "invalid absolute URL"):
            call_command("prepare_teacher_source", input_dir=self.root / "teachers", output_dir=destination,
                         release="fixture", stdout=io.StringIO())
        self.assertFalse(destination.exists())
        self.assertEqual(list(self.root.glob(".teacher-source-*")), [])
        policy = self.root / "validation-policy.json"
        policy.write_text(json.dumps({"version": 1, "upstream_value_holds": [self.hold]}))
        call_command("prepare_teacher_source", input_dir=self.root / "teachers", output_dir=destination,
                     validation_policy=policy, release="fixture", stdout=io.StringIO())
        self.assertEqual((destination / "teachers/people.json").read_bytes(), original)
        self.assertEqual(len(load_teacher_source(destination / "manifest.json").records), 1)
        with self.assertRaisesRegex(CommandError, "already exists"):
            call_command("prepare_teacher_source", input_dir=self.root / "teachers", output_dir=destination,
                         release="fixture", stdout=io.StringIO())


class TeacherHeldWebsitePlanTests(TestCase):
    """The pair guard must survive planning and applying on existing teachers."""

    def test_held_website_keeps_old_label_and_url_for_both_empty_and_unrelated_old_url(self):
        from core.models import CatalogDatabaseIdentity
        from teachers.models import Teacher
        from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers

        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, old_url in enumerate(("", "https://example.org/old-research-site/")):
                email = f"held-website-{index}@polyu.edu.hk"
                teacher = Teacher.objects.create(name=f"Ada Example {index}", email=email, department="Science",
                                                 website_name="Existing reviewed website", website_url=old_url)
                source_url = "https://www.polyu.edu.hk/science/people/"
                raw = {"name": teacher.name, "email": email, "department": "Science", "title": "Updated official title",
                       "source_url": source_url, "website": {"name": "Personal Website", "url": "https://www.polyu.edu.hk/Ada Example.pdf"}}
                excerpt = '<a href="https://www.polyu.edu.hk/Ada Example.pdf">Personal Website</a>'
                hold = {"file": "teachers.json", "row": 0, "raw_digest": digest(raw), "field": "website_url",
                        "value": raw["website"]["url"], "source_url": source_url, "reason": "Synthetic reviewed literal-space href; retain the original pair.",
                        "evidence": [{"source_url": source_url, "observed_at": "2026-10-06T09:00:00+00:00",
                                      "excerpt": excerpt, "excerpt_sha256": hashlib.sha256(excerpt.encode()).hexdigest(),
                                      "reviewer_kind": "agent_investigated"}]}
                content = json.dumps({"teachers": [raw]}).encode()
                (root / "teachers.json").write_bytes(content)
                manifest = {"version": 1, "namespace": "paired-website-test", "release": "fixture", "total_records": 1,
                            "files": [{"path": "teachers.json", "sha256": hashlib.sha256(content).hexdigest(), "records": 1}],
                            "upstream_value_holds": [hold]}
                (root / "manifest.json").write_text(json.dumps(manifest))
                source = load_teacher_source(root / "manifest.json")
                plan = build_teacher_plan(source)
                self.assertEqual(plan["payload"]["counts"]["matched_teachers"], 1)
                self.assertEqual(plan["payload"]["changes"][0]["after"], {"title": "Updated official title"})
                synchronize_teachers(source, reviewed_plan=plan)
                teacher.refresh_from_db()
                self.assertEqual(teacher.website_name, "Existing reviewed website")
                self.assertEqual(teacher.website_url, old_url)
