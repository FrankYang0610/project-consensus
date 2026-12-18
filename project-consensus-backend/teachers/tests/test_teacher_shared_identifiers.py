"""Current-source ownership disagreements cannot borrow one legacy identity."""
from dataclasses import replace

from django.test import SimpleTestCase, TestCase

from core.models import CatalogDatabaseIdentity
from teachers.models import Teacher, TeacherSourceBinding
from teachers.services.teacher_source import TeacherSyncError, canonical_url, normalize_teacher, personal_profile_identifier
from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers
from teachers.tests.test_teacher_sync import SourceMixin


class TeacherPersonalProfileIdentifierTests(SimpleTestCase):
    def test_official_personal_pages_can_nominate_but_do_not_certify_ownership(self):
        values = ("https://www.polyu.edu.hk/science/people/academic-staff/ada/",
                  "http://polyu.edu.hk/science/people/research-staff/ada/",
                  "https://research.polyu.edu.hk/en/persons/ada-example/")
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(personal_profile_identifier(value), canonical_url(value))

    def test_generic_official_rosters_and_non_personal_paths_are_not_identifiers(self):
        values = ("https://www.polyu.edu.hk/science/people/academic-staff/",
                  "https://www.polyu.edu.hk/science/people/",
                  "https://research.polyu.edu.hk/en/persons/",
                  "https://research.polyu.edu.hk/en/persons/ada/publications/",
                  "https://www.polyu.edu.hk/science/news/ada/", "")
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(personal_profile_identifier(value), "")

    def test_external_lookalike_and_credentials_are_not_official_identity(self):
        values = ("https://example.org/science/people/academic-staff/ada/",
                  "https://polyu.edu.hk.example.org/science/people/academic-staff/ada/",
                  "https://notpolyu.edu.hk/science/people/academic-staff/ada/",
                  "https://reader:synthetic@www.polyu.edu.hk/science/people/academic-staff/ada/",
                  "https://reader@research.polyu.edu.hk/en/persons/ada/")
        for value in values:
            with self.subTest(value=value):
                self.assertEqual(personal_profile_identifier(value), "")

    def test_external_reference_keeps_source_field_context_and_explicit_issue(self):
        raw = {"name": "Ada Visitor", "department": "Science", "profile_url": "http://visitor.example.org/ada/"}
        record = normalize_teacher(raw, namespace="test-polyu", file="teachers.json", row=0)
        self.assertEqual(record.fields["profile_url"], raw["profile_url"])
        self.assertEqual(record.relation_key, canonical_url(raw["profile_url"]))
        self.assertEqual(record.identifiers["profile_url"], "")
        self.assertEqual(record.observation["validation_issues"][0]["reason_code"], "profile_reference_not_automatic_identity")


class TeacherSharedIdentifierTests(SourceMixin, TestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org", department="Historical department")

    def row(self, **extra):
        return {"name": "Ada Example", "email": "ada@example.org", "department": "Current department",
                "role_category": "academic", "title": "Professor", **extra}

    def decisions(self, rows, targets):
        decisions = {}
        for index, (row, teacher) in enumerate(zip(rows, targets, strict=True)):
            record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=index)
            decisions[record.source_key] = {"raw_digest": record.raw_digest, "teacher_id": str(teacher.pk),
                "reason": "Synthetic fixture: independently reviewed this exact name, shared identifier and historical UUID"}
        return decisions

    def assert_all_deferred(self, plan, count):
        payload = plan["payload"]
        self.assertEqual(payload["counts"]["deferred_records"], count)
        self.assertEqual(payload["counts"]["matched_teachers"], 0)
        self.assertEqual(payload["changes"], [])
        self.assertEqual(payload["bindings"], [])
        self.assertEqual(payload["observations"], [])
        self.assertTrue(all(row["source_identifier_collisions"] for row in payload["deferred"]))

    def test_shared_mailbox_does_not_bind_the_matching_old_name(self):
        # A one-letter name difference cannot be resolved by a shared mailbox.
        self.teacher.name = "Dr Sample Lin"
        self.teacher.email = "shared.lab@example.org"
        self.teacher.save(update_fields=["name", "email"])
        rows = [self.row(name="Dr Sample Lin", email=self.teacher.email, department="ABCT", role_category="research"),
                self.row(name="Dr Sample Lun", email=self.teacher.email, department="ABCT", role_category="research")]
        plan = build_teacher_plan(self.source(rows))
        self.assert_all_deferred(plan, 2)
        collision = plan["payload"]["source_identifier_collisions"][0]
        self.assertEqual((collision["kind"], collision["value"]), ("email", self.teacher.email))
        self.assertEqual(collision["names"], ["Dr Sample Lin", "Dr Sample Lun"])
        self.assertEqual(collision["existing_teacher_ids"], [str(self.teacher.pk)])
        self.assertEqual([(row["file"], row["row"]) for row in collision["occurrences"]],
                         [("teachers.json", 0), ("teachers.json", 1)])
        self.assertEqual(plan["payload"]["counts"]["source_identifier_collisions"], 1)

    def test_all_external_identifier_kinds_block_even_independent_unique_email(self):
        other = Teacher.objects.create(name="Grace Example", email="grace@example.org", department="Historical other")
        identifiers = {"orcid": "0000-0000-0000-0001", "scopus": "123456789", "researcherid": "A-1234-2024"}
        for kind, value in identifiers.items():
            with self.subTest(kind=kind):
                setattr(self.teacher, f"{kind}_id", value)
                self.teacher.save(update_fields=[f"{kind}_id"])
                rows = [self.row(**{f"{kind}_id": value}),
                        self.row(name=other.name, email=other.email, **{f"{kind}_id": value})]
                plan = build_teacher_plan(self.source(rows))
                self.assert_all_deferred(plan, 2)
                collision = plan["payload"]["source_identifier_collisions"][0]
                self.assertEqual((collision["kind"], collision["value"]), (kind, value))

    def test_multiple_legacy_owners_are_reported_without_picking_one(self):
        other = Teacher.objects.create(name="Grace Example", email=self.teacher.email, department="Historical other")
        plan = build_teacher_plan(self.source([self.row(), self.row(name=other.name, department="Other current unit")]))
        self.assert_all_deferred(plan, 2)
        collision = plan["payload"]["source_identifier_collisions"][0]
        self.assertEqual(collision["existing_teacher_ids"], sorted([str(self.teacher.pk), str(other.pk)]))

    def test_existing_binding_does_not_waive_current_identifier_disagreement(self):
        row = self.row()
        record = normalize_teacher(row, namespace="test-polyu", file="teachers.json", row=0)
        TeacherSourceBinding.objects.create(namespace="test-polyu", binding_kind="profile", teacher=self.teacher,
                                            relation_key=record.relation_key, context_digest=record.context_digest, evidence={})
        plan = build_teacher_plan(self.source([row, self.row(name="Another Published Person")]))
        self.assert_all_deferred(plan, 2)

    def test_one_review_resolves_only_that_exact_occurrence(self):
        rows = [self.row(), self.row(name="Ada Published Alias", department="Other current unit")]
        decisions = self.decisions(rows[1:], [self.teacher])
        # The source key/raw digest are independent of the helper's row number.
        plan = build_teacher_plan(self.source(rows, identity_decisions=decisions))
        self.assertEqual(plan["payload"]["counts"]["matched_source_records"], 1)
        self.assertEqual(plan["payload"]["deferred"][0]["name"], "Ada Example")
        evidence = plan["payload"]["bindings"][0]["evidence"]
        self.assertEqual(evidence["method"], "reviewed")
        self.assertEqual(evidence["matched_kinds"], [])
        self.assertEqual(evidence["reviewed_source_identifier_collisions"][0]["kind"], "email")

    def test_distinct_context_aliases_need_each_review_and_keep_uuid_identity(self):
        rows = [self.row(), self.row(name="Ada Published Alias", department="Other current unit")]
        source = self.source(rows, identity_decisions=self.decisions(rows, [self.teacher, self.teacher]))
        plan = build_teacher_plan(source)
        self.assertEqual(plan["payload"]["deferred"], [])
        self.assertEqual(plan["payload"]["counts"]["matched_source_records"], 2)
        self.assertEqual(plan["payload"]["counts"]["matched_teachers"], 1)
        self.assertEqual(plan["payload"]["counts"]["source_identifier_collisions"], 1)
        synchronize_teachers(source, reviewed_plan=plan)
        self.teacher.refresh_from_db()
        self.assertEqual((self.teacher.name, self.teacher.email, self.teacher.department),
                         ("Ada Example", "ada@example.org", "Historical department"))
        repeat = build_teacher_plan(source)
        self.assertEqual(repeat["payload"]["changes"], [])
        self.assertEqual(repeat["payload"]["bindings"], [])
        self.assertEqual(repeat["payload"]["observations"], [])

    def test_colliding_source_context_cannot_borrow_a_review_for_another_raw_record(self):
        rows = [self.row(), self.row(name="Another Published Person")]
        source = self.source(rows, identity_decisions=self.decisions(rows[:1], [self.teacher]))
        with self.assertRaisesRegex(TeacherSyncError, "Invalid or stale identity decision"):
            build_teacher_plan(source)
        self.assertEqual(TeacherSourceBinding.objects.count(), 0)

    def test_duplicate_and_reordered_name_tokens_are_not_cross_person_collisions(self):
        self.teacher.name = "Prof. Mira SAMPLE"
        self.teacher.email = "mira.sample@example.org"
        self.teacher.save(update_fields=["name", "email"])
        row = self.row(name="Prof. Mira SAMPLE", email=self.teacher.email)
        rows = [row, dict(row), self.row(name="Prof. Sample Mira", email=self.teacher.email)]
        plan = build_teacher_plan(self.source(rows))
        self.assertEqual(plan["payload"]["source_identifier_collisions"], [])
        self.assertEqual(plan["payload"]["deferred"], [])
        self.assertEqual(plan["payload"]["counts"]["matched_source_records"], 3)
        self.assertEqual(plan["payload"]["counts"]["matched_teachers"], 1)
        self.assertEqual(plan["payload"]["counts"]["bindings_created"], 1)

    def test_row_reordering_cannot_change_shared_identifier_ownership_decision(self):
        rows = [self.row(), self.row(name="Another Published Person", department="Other current unit")]
        for ordered in (rows, list(reversed(rows))):
            plan = build_teacher_plan(self.source(ordered))
            self.assert_all_deferred(plan, 2)
            self.assertEqual(plan["payload"]["source_identifier_collisions"][0]["names"],
                             ["Ada Example", "Another Published Person"])

    def test_validation_issues_remain_visible_for_matched_and_deferred_records(self):
        source = self.source([self.row(), self.row(name="Unmatched Person", email="", department="Other unit")])
        issues = [[{"reason_code": "reviewed_upstream_url_hold", "field": "profile_url"}],
                  [{"reason_code": "malformed_upstream_email"}, {"reason_code": "reviewed_upstream_url_hold"}]]
        records = tuple(replace(record, observation={**record.observation, "validation_issues": issue})
                        for record, issue in zip(source.records, issues, strict=True))
        plan = build_teacher_plan(replace(source, records=records))
        self.assertEqual(plan["payload"]["counts"]["source_validation_issue_records"], 2)
        self.assertEqual(plan["payload"]["counts"]["source_validation_issues"], 3)
        self.assertEqual([item["issues"] for item in plan["payload"]["source_validation_issues"]], issues)
        matched_only = build_teacher_plan(replace(source, records=records[:1]))
        self.assertEqual(matched_only["payload"]["coverage"], "complete")
        self.assertEqual(matched_only["payload"]["counts"]["source_validation_issues"], 1)

    def test_old_external_reference_alone_does_not_automatically_identify_teacher(self):
        url = "https://visitors.example.org/members/example-ada/"
        self.teacher.profile_url = url
        self.teacher.save(update_fields=["profile_url"])
        plan = build_teacher_plan(self.source([self.row(email="", profile_url=url)]))
        self.assertEqual(plan["payload"]["counts"]["matched_teachers"], 0)
        self.assertEqual(plan["payload"]["changes"], [])
        self.assertEqual(plan["payload"]["bindings"], [])
        self.assertIn("profile reference is not eligible for automatic identity", plan["payload"]["deferred"][0]["reason"])
        self.assertEqual(plan["payload"]["source_validation_issues"][0]["issues"][0]["value"], url)

    def test_independent_email_can_preserve_external_reference_field_without_fetch(self):
        url = "https://visitor.example.org/ada/"
        plan = build_teacher_plan(self.source([self.row(profile_url=url)]))
        self.assertEqual(plan["payload"]["deferred"], [])
        self.assertEqual(plan["payload"]["bindings"][0]["evidence"]["matched_kinds"], ["email"])
        self.assertEqual(plan["payload"]["changes"][0]["after"]["profile_url"], url)
        self.assertEqual(plan["payload"]["source_validation_issues"][0]["issues"][0]["reason_code"],
                         "profile_reference_not_automatic_identity")

    def test_shared_external_reference_still_cannot_replace_distinct_personal_fields(self):
        other = Teacher.objects.create(name="Grace Example", email="grace@example.org", department="Historical other",
                                       profile_url="https://old.example.org/grace/")
        url = "https://visitor.example.org/roster/"
        plan = build_teacher_plan(self.source([self.row(profile_url=url),
                                              self.row(name=other.name, email=other.email, profile_url=url)]))
        self.assertEqual(plan["payload"]["counts"]["matched_teachers"], 2)
        self.assertEqual(len(plan["payload"]["field_conflicts"]), 2)
        self.assertTrue(all("profile_url" not in change["after"] for change in plan["payload"]["changes"]))

    def test_official_personal_profile_can_supply_unique_automatic_identifier(self):
        url = "https://www.polyu.edu.hk/science/people/academic-staff/ada-example/"
        self.teacher.profile_url = url
        self.teacher.save(update_fields=["profile_url"])
        plan = build_teacher_plan(self.source([self.row(email="", profile_url=url)]))
        self.assertEqual(plan["payload"]["deferred"], [])
        self.assertEqual(plan["payload"]["bindings"][0]["evidence"]["matched_kinds"], ["profile_url"])
