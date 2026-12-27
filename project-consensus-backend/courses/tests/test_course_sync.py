from __future__ import annotations

import copy
import tempfile
import uuid
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.utils import timezone

from core.models import CatalogDatabaseIdentity, CatalogSyncChange
from courses.models import Course, CourseReview, CourseVote
from courses.services.course_sync import (
    COURSE_SYNC_ADVISORY_LOCK_ID,
    CourseSyncError,
    build_sync_plan,
    load_course_source,
    parse_academic_term,
    synchronize_courses,
)
from courses.tests._fixtures import (
    make_course_record,
    write_json_source,
    write_raw_source,
)
from teachers.models import Teacher


class TemporarySourceMixin:
    def setUp(self) -> None:
        super().setUp()
        self._source_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._source_directory.cleanup)

    def source_path(self, name: str = "courses.json") -> Path:
        return Path(self._source_directory.name) / name

    def load_records(self, records: list[dict], *, term: str = "20253"):
        path, checksum = write_json_source(self.source_path(), records)
        return load_course_source(path, term, checksum, len(records))


class CourseSourceTests(TemporarySourceMixin, SimpleTestCase):

    def test_commas_separate_full_names_and_keep_surname_given_pairs(self) -> None:
        cases = [
            ("WONG Ada, WONG Ray", ("WONG Ada", "WONG Ray")),
            ("Alex Li, LEE, Sam, MA, Joy, Kim Ho", ("Alex Li", "LEE Sam", "MA Joy", "Kim Ho")),
            ("DE SILVA, Anna M, M C Lee", ("DE SILVA Anna M", "M C Lee")),
            ("A LEE, LO, Jo, Ben Ho", ("A LEE", "LO Jo", "Ben Ho")),
            ("Kim Man Ng, James, MA, Ann", ("Kim Man Ng James", "MA Ann")),
            ("Amy Wu, Li, Cara, Zoey Ho", ("Amy Wu", "Li Cara", "Zoey Ho")),
            ("TA1, CHAN, Sam", ("TA1", "CHAN Sam")),
            ("TA1, CHAN, Siu Man, WU, Ray", ("TA1", "CHAN Siu Man", "WU Ray")),
            ("CHAN, K, Ada Ho", ("CHAN K", "Ada Ho")),
            ("Class cancelled, LEE, May, N/A", ("LEE May",)),
        ]
        for cell, expected in cases:
            with self.subTest(cell=cell):
                (record,) = self.load_records([make_course_record(staff=[cell])]).records
                self.assertEqual(record.teacher_name_sets, (expected,))

    def test_comma_separated_lecturers_stay_in_their_own_classes(self) -> None:
        row = make_course_record(teacher_sets=[["Ray Ko, Eva Li"], ["TAN, May"]])
        row["details"]["teaching_staff_all"].append("Wu Ben, LAM, Wai")
        (record,) = self.load_records([row]).records
        self.assertEqual(
            record.teacher_name_sets,
            (("Eva Li", "LAM Wai", "Ray Ko", "Wu Ben"), ("LAM Wai", "TAN May", "Wu Ben")),
        )

    def test_assistants_follow_their_group_even_for_the_same_lecturer(self) -> None:
        row = make_course_record(teacher_sets=[["A Ko"], ["B Lee"], ["A Ko"]])
        details = row["details"]
        for section, code in zip(details["teaching_staff_classes"], ("1", "1", "2")):
            section["group_code"] = code
        details["teaching_staff_classes"][2]["staff"] = ["A Ko", "D Ho"]
        details["teaching_staff_groups"] = [
            {"group_code": "1", "staff": ["A Ko", "B Lee", "C Chan"]},
            {"group_code": "2", "staff": ["A Ko", "D Ho"]},
        ]
        details["teaching_staff_all"].extend(["C Chan", "D Ho"])
        (record,) = self.load_records([row]).records
        self.assertEqual(
            record.teacher_name_sets, (("A Ko", "C Chan"), ("B Lee", "C Chan"), ("A Ko", "D Ho"))
        )

    def test_lab_only_groups_do_not_become_one_joint_course(self) -> None:
        row = make_course_record(teacher_sets=[["A Ko"], ["B Lee"], ["A Ko"]])
        for index, section in enumerate(row["details"]["teaching_staff_classes"]):
            section.update(group_code=str(index), main_type="NONE", main_staff=[])
        (record,) = self.load_records([row]).records
        self.assertEqual(record.teacher_name_sets, (("A Ko",), ("B Lee",)))

    def test_ungrouped_summary_does_not_create_an_extra_class(self) -> None:
        row = make_course_record(teacher_sets=[["A Ko"], ["B Lee"]])
        details = row["details"]
        for index, section in enumerate(details["teaching_staff_classes"]):
            section["group_code"] = str(index)
        details["teaching_staff_groups"] = [{"staff": ["A Ko", "B Lee"]}]
        (record,) = self.load_records([row]).records
        self.assertEqual(record.teacher_name_sets, (("A Ko",), ("B Lee",)))

    def test_short_category_codes_match_existing_course_filters(self) -> None:
        row = make_course_record()
        cases = [
            (["UG-CAR-M", "CAR-CSR", "CAR-CHI-READ", "CAR-CHI-WRITE"], "CAR-M+CR/CW+CSR"),
            (["UG-CAR-A", "CAR-ENGL-READ", "CAR-ENGL-WRITE"], "CAR-A+ER/EW"),
            (["UG-LCR-CHI", "UG-LCR-ENGL", "RPG-ENGL"], "Ug CLC+Ug ELC+RPG-ENGL"),
        ]
        for categories, expected in cases:
            with self.subTest(categories=categories):
                row["categories"] = categories
                (record,) = self.load_records([row]).records
                self.assertEqual(record.metadata.course_category, expected)

    def test_unplaced_assistant_is_not_assigned_to_every_group(self) -> None:
        row = make_course_record(teacher_sets=[["A Ko"], ["B Lee"]])
        for index, section in enumerate(row["details"]["teaching_staff_classes"]):
            section["group_code"] = str(index)
        row["details"]["teaching_staff_all"].append("Extra Tutor")
        with self.assertRaisesRegex(CourseSyncError, "specific teaching group"):
            self.load_records([row])

    def test_invalid_group_codes_cannot_change_the_roster(self) -> None:
        row = make_course_record(teacher_sets=[["A Ko"], ["B Lee"]])
        sections = row["details"]["teaching_staff_classes"]
        sections[0]["group_code"] = "1"
        for invalid in (["2"], False, {}):
            sections[1]["group_code"] = invalid
            with self.subTest(code=invalid), self.assertRaisesRegex(CourseSyncError, "group_code"):
                self.load_records([row])

    def test_ungrouped_class_cannot_become_a_separate_offering(self) -> None:
        row = make_course_record(teacher_sets=[["A Ko"], ["B Lee"], ["C Ho"]])
        sections = row["details"]["teaching_staff_classes"]
        sections[0]["group_code"] = "1"
        sections[1]["group_code"] = "2"
        with self.assertRaisesRegex(CourseSyncError, "group_code"):
            self.load_records([row])

    def test_roster_placeholders_and_mixed_name_formats(self) -> None:
        row = make_course_record(
            teacher_sets=[["N/A, CHAN, Ben"], ["Henry HO, LEE, May"], ["Unknown"]],
        )
        row["details"]["teaching_staff_all"].append("N/A + Support Instructor")
        (record,) = self.load_records([row]).records
        self.assertEqual(
            {frozenset(names) for names in record.teacher_name_sets},
            {
                frozenset(["CHAN Ben", "Support Instructor"]),
                frozenset(["Henry HO", "LEE May", "Support Instructor"]),
            },
        )

    def test_transfer_credit_subject_and_institutional_teaching(self) -> None:
        row = make_course_record(level="0", staff=["Unknown", "N/A"])
        row["details"]["component_codes"] = ["NONE"]
        (record,) = self.load_records([row]).records
        self.assertEqual(record.teacher_name_sets, ())
        self.assertEqual((record.metadata.level, record.metadata.teaching_type), ("0", ""))
        row["details"]["co_offering_department"] = "INDUSTRIAL CENTRE"
        (record,) = self.load_records([row]).records
        self.assertEqual(record.teacher_name_sets, (("INDUSTRIAL CENTRE",),))

    def test_parses_supported_academic_terms_strictly(self) -> None:
        fall = parse_academic_term("20251")
        spring = parse_academic_term("20252")
        summer = parse_academic_term("20253")

        self.assertEqual((fall.year, fall.semester), (2025, "fall"))
        self.assertEqual((spring.year, spring.semester), (2026, "spring"))
        self.assertEqual((summer.year, summer.semester), (2026, "summer"))
        for invalid in ("", "2025", "20254", "term-20253", "2025-3"):
            with self.subTest(invalid=invalid):
                with self.assertRaises(CourseSyncError):
                    parse_academic_term(invalid)

    def test_loads_requested_term_and_removes_canonical_duplicates(self) -> None:
        selected = make_course_record(subject_code="ZZSYNC9101")
        duplicate_with_different_key_order = {
            key: copy.deepcopy(selected[key]) for key in reversed(selected)
        }
        other_term = make_course_record(
            term="20252",
            subject_code="ZZSYNC9102",
        )
        path, checksum = write_json_source(
            self.source_path(),
            [selected, duplicate_with_different_key_order, other_term],
        )

        source = load_course_source(path, "20253", checksum, 2)

        self.assertEqual(source.source_records, 3)
        self.assertEqual(source.selected_records, 2)
        self.assertEqual(source.unique_records, 1)
        self.assertEqual(source.duplicate_records, 1)
        self.assertEqual(source.records[0].metadata.subject_code, "ZZSYNC9101")
        self.assertEqual(source.term.as_dict(), {"year": 2026, "semester": "summer"})

    def test_rejects_missing_lfs_and_malformed_sources(self) -> None:
        missing = self.source_path("missing.json")
        with self.assertRaisesRegex(CourseSyncError, "does not exist"):
            load_course_source(missing, "20253", "0" * 64, 1)

        pointer, pointer_hash = write_raw_source(
            self.source_path("pointer.json"),
            b"version https://git-lfs.github.com/spec/v1\n"
            b"oid sha256:0000000000000000000000000000000000000000000000000000000000000000\n"
            b"size 123\n",
        )
        with self.assertRaisesRegex(CourseSyncError, "Git LFS pointer"):
            load_course_source(pointer, "20253", pointer_hash, 1)

        malformed, malformed_hash = write_raw_source(
            self.source_path("malformed.json"), b"[{"
        )
        with self.assertRaisesRegex(CourseSyncError, "Unable to parse"):
            load_course_source(malformed, "20253", malformed_hash, 1)

    def test_rejects_checksum_count_and_selected_record_validation_errors(self) -> None:
        valid = make_course_record(subject_code="ZZSYNC9111")
        path, checksum = write_json_source(self.source_path(), [valid])

        with self.assertRaisesRegex(CourseSyncError, "SHA-256 mismatch"):
            load_course_source(path, "20253", "f" * 64, 1)
        with self.assertRaisesRegex(CourseSyncError, "record count mismatch"):
            load_course_source(path, "20253", checksum, 2)

        invalid = make_course_record(subject_code="ZZSYNC9112")
        invalid["subject_title"] = ""
        invalid_path, invalid_hash = write_json_source(
            self.source_path("invalid.json"), [invalid]
        )
        with self.assertRaisesRegex(CourseSyncError, "subject code and title"):
            load_course_source(invalid_path, "20253", invalid_hash, 1)

        invalid_level = make_course_record(
            subject_code="ZZSYNC9113",
            level="7",
        )
        level_path, level_hash = write_json_source(
            self.source_path("invalid-level.json"), [invalid_level]
        )
        with self.assertRaisesRegex(CourseSyncError, "invalid level"):
            load_course_source(level_path, "20253", level_hash, 1)

        malformed_components = make_course_record(subject_code="ZZSYNC9114")
        malformed_components["details"]["component_codes"] = "LEC"
        components_path, components_hash = write_json_source(
            self.source_path("invalid-components.json"), [malformed_components]
        )
        with self.assertRaisesRegex(CourseSyncError, "component_codes must be a list"):
            load_course_source(components_path, "20253", components_hash, 1)

        falsey_invalid_level = make_course_record(subject_code="ZZSYNC9115")
        falsey_invalid_level["subject_level"] = []
        level_path, level_hash = write_json_source(
            self.source_path("falsey-invalid-level.json"), [falsey_invalid_level]
        )
        with self.assertRaisesRegex(CourseSyncError, "subject_level"):
            load_course_source(level_path, "20253", level_hash, 1)

    def test_distinct_records_with_one_identity_remain_unique_source_records(
        self,
    ) -> None:
        first = make_course_record(
            subject_code="ZZSYNC9121",
            title="Original Synthetic Title",
            staff=(),
        )
        second = make_course_record(
            subject_code="ZZSYNC9121",
            title="Replacement Synthetic Title",
            staff=(),
        )
        source = self.load_records([first, second])

        self.assertEqual(source.unique_records, 2)
        self.assertEqual(source.duplicate_records, 0)


class CourseSynchronizationTests(TemporarySourceMixin, TestCase):
    def test_transfer_credit_level_remains_editable_after_import(self) -> None:
        source = self.load_records([make_course_record(level="0", staff=["N/A"])])
        plan = synchronize_courses(source)
        synchronize_courses(
            source,
            apply=True,
            reviewed=plan.reviewed,
            expected_course_created=1,
            expected_course_updated=0,
            expected_teacher_created=0,
        )
        course = Course.objects.get()
        self.assertEqual(course.level, "0")
        course.full_clean()

    def test_one_record_can_plan_multiple_teacher_set_identities(self) -> None:
        record = make_course_record(
            subject_code="ZZSYNC9201",
            teacher_sets=(
                ("Zephyr Albright 6e1",),
                ("Quartz Benton 9c2",),
            ),
        )
        source = self.load_records([record])

        plan = build_sync_plan(source)

        self.assertEqual(plan.counts["course_created"], 2)
        self.assertEqual(plan.counts["teacher_created"], 2)
        self.assertEqual(len({operation.identity for operation in plan.operations}), 2)

    def test_same_identity_requires_consistent_source_metadata(self) -> None:
        code = "ZZSYNC9202"
        source = self.load_records(
            [
                make_course_record(
                    subject_code=code,
                    title="Original Synthetic Title",
                    staff=(),
                ),
                make_course_record(
                    subject_code=code,
                    title="Replacement Synthetic Title",
                    staff=(),
                ),
            ]
        )

        with self.assertRaisesRegex(CourseSyncError, "Conflicting metadata"):
            build_sync_plan(source)

    def test_planned_fuzzy_candidate_is_not_discarded_by_full_database_slice(
        self,
    ) -> None:
        for index in range(50):
            Teacher.objects.create(
                name=f"Unrelated Candidate {index:02d}",
                email=f"alpha.unique.planned.lecturer.{index}@example.test",
            )
        source = self.load_records(
            [
                make_course_record(
                    subject_code="ZZSYNC9203",
                    staff=("Alpha Unique Planned Lecturer",),
                ),
                make_course_record(
                    subject_code="ZZSYNC9204",
                    staff=("Alpha Unique Planned",),
                ),
            ]
        )

        plan = build_sync_plan(source)

        self.assertEqual(plan.counts["teacher_created"], 1)
        self.assertEqual(plan.counts["teacher_reused_planned"], 1)

    def test_case_only_teacher_variants_collapse_deterministically(self) -> None:
        source = self.load_records(
            [
                make_course_record(
                    subject_code="ZZSYNC9205",
                    teacher_sets=(("SYNC CASE INSTRUCTOR", "Sync Case Instructor"),),
                )
            ]
        )

        plan = build_sync_plan(source)

        self.assertEqual(plan.counts["teacher_created"], 1)
        self.assertEqual(len(plan.teacher_decisions), 1)

    def test_dry_run_apply_and_reapply_are_idempotent(self) -> None:
        teacher_name = "Sync Reuse Instructor 7fbb9c"
        codes = ("ZZSYNC9211", "ZZSYNC9212")
        source = self.load_records(
            [
                make_course_record(subject_code=code, staff=(teacher_name,))
                for code in codes
            ]
        )

        dry_run = synchronize_courses(source)

        self.assertEqual(dry_run.counts["teacher_created"], 1)
        self.assertEqual(dry_run.counts["teacher_reused_planned"], 1)
        self.assertEqual(dry_run.counts["course_created"], 2)
        self.assertFalse(Teacher.objects.filter(name=teacher_name).exists())
        self.assertFalse(Course.objects.filter(subject_code__in=codes).exists())

        applied = synchronize_courses(
            source,
            apply=True,
            reviewed=dry_run.reviewed,
            expected_course_created=2,
            expected_course_updated=0,
            expected_teacher_created=1,
        )

        self.assertTrue(applied.applied)
        self.assertEqual(Teacher.objects.filter(name=teacher_name).count(), 1)
        teacher = Teacher.objects.get(name=teacher_name)
        created_courses = list(Course.objects.filter(subject_code__in=codes))
        self.assertEqual(len(created_courses), 2)
        for course in created_courses:
            self.assertEqual(
                list(course.teachers.values_list("pk", flat=True)), [teacher.pk]
            )

        rerun = synchronize_courses(source)
        self.assertEqual(rerun.counts["course_created"], 0)
        self.assertEqual(rerun.counts["course_updated"], 0)
        self.assertEqual(rerun.counts["course_unchanged"], 2)
        self.assertEqual(rerun.counts["teacher_created"], 0)

        timestamps = {
            course.pk: course.last_updated
            for course in Course.objects.filter(subject_code__in=codes)
        }
        reapplied = synchronize_courses(
            source,
            apply=True,
            reviewed=rerun.reviewed,
            expected_course_created=0,
            expected_course_updated=0,
            expected_teacher_created=0,
        )
        self.assertTrue(reapplied.applied)
        self.assertEqual(reapplied.counts["course_unchanged"], 2)
        self.assertEqual(
            {
                course.pk: course.last_updated
                for course in Course.objects.filter(subject_code__in=codes)
            },
            timestamps,
        )

    def test_apply_count_mismatch_rolls_back_without_writes(self) -> None:
        teacher_name = "Sync Count Guard Instructor e48c"
        code = "ZZSYNC9221"
        source = self.load_records(
            [make_course_record(subject_code=code, staff=(teacher_name,))]
        )

        with self.assertRaisesRegex(CourseSyncError, "Apply count mismatch"):
            synchronize_courses(
                source,
                apply=True,
                reviewed=synchronize_courses(source).reviewed,
                expected_course_created=0,
                expected_course_updated=0,
                expected_teacher_created=1,
            )

        self.assertFalse(Teacher.objects.filter(name=teacher_name).exists())
        self.assertFalse(Course.objects.filter(subject_code=code).exists())

    def test_existing_course_updates_only_catalog_owned_fields(self) -> None:
        code = "ZZSYNC9231"
        teacher = Teacher.objects.create(
            name="Sync Protected Instructor 5aca",
            department="SYNTHETIC TEST DEPARTMENT",
        )
        original_updated = timezone.now() - timedelta(days=30)
        course = Course.objects.create(
            subject_code=f" {code.lower()} ",
            title="Old Synthetic Title",
            term_year=2025,
            term_semester="fall",
            terms=[{"year": 2025, "semester": "fall"}],
            department="OLD DEPARTMENT",
            offering_department="OLD DEPARTMENT",
            level="2",
            credits="1.0",
            teaching_type="SEM",
            selection_category="Old Category",
            course_category="Old Course Category",
            last_updated=original_updated,
            rating_score=8.7,
            rating_reviews_count=4,
            deleted_reviews_count=2,
            rating_recommend_count=3,
            rating_not_recommend_count=1,
            attr_difficulty="hard",
            attr_workload="heavy",
            attr_grading="strict",
            attr_gain="high",
            ai_summary="Keep this generated summary",
            curriculum=[{"id": "keep-curriculum"}],
            course_homepage_url="https://example.test/course",
            syllabus_url="https://example.test/syllabus",
        )
        original_course_id = course.pk
        course.teachers.add(teacher)
        user = get_user_model().objects.create_user(
            username="sync-protected-user",
            password="test-password",
        )
        review = CourseReview.objects.create(
            course=course,
            author=user,
            overall_rating=8,
            content="Keep this review",
        )
        vote = CourseVote.objects.create(
            course=course,
            user=user,
            value=CourseVote.Value.RECOMMEND,
        )
        source = self.load_records(
            [
                make_course_record(
                    subject_code=code,
                    title="Updated Synthetic Title",
                    staff=(teacher.name,),
                    level="3",
                    credits="4.0",
                )
            ]
        )

        dry_run = synchronize_courses(source)
        self.assertEqual(dry_run.counts["course_updated"], 1)
        course.refresh_from_db()
        self.assertEqual(course.pk, original_course_id)
        self.assertEqual(course.last_updated, original_updated)
        self.assertEqual(course.title, "Old Synthetic Title")

        synchronize_courses(
            source,
            apply=True,
            reviewed=synchronize_courses(source).reviewed,
            expected_course_created=0,
            expected_course_updated=1,
            expected_teacher_created=0,
        )

        course.refresh_from_db()
        self.assertEqual(course.title, "Updated Synthetic Title")
        self.assertEqual(course.department, "SYNTHETIC TEST DEPARTMENT")
        self.assertEqual(course.offering_department, "SYNTHETIC TEST DEPARTMENT")
        self.assertEqual(course.level, "3")
        self.assertEqual(course.credits, "4.0")
        self.assertEqual(course.teaching_type, "LEC+LAB")
        self.assertEqual(course.selection_category, "Elective")
        self.assertEqual(course.course_category, "CAR-A")
        self.assertEqual(course.term_year, 2025)
        self.assertEqual(course.term_semester, "fall")
        self.assertEqual(
            course.terms,
            [
                {"year": 2025, "semester": "fall"},
                {"year": 2026, "semester": "summer"},
            ],
        )
        self.assertGreater(course.last_updated, original_updated)
        self.assertEqual(course.rating_score, 8.7)
        self.assertEqual(course.rating_reviews_count, 4)
        self.assertEqual(course.deleted_reviews_count, 2)
        self.assertEqual(course.rating_recommend_count, 3)
        self.assertEqual(course.rating_not_recommend_count, 1)
        self.assertEqual(course.attr_difficulty, "hard")
        self.assertEqual(course.attr_workload, "heavy")
        self.assertEqual(course.attr_grading, "strict")
        self.assertEqual(course.attr_gain, "high")
        self.assertEqual(course.ai_summary, "Keep this generated summary")
        self.assertEqual(course.curriculum, [{"id": "keep-curriculum"}])
        self.assertEqual(course.course_homepage_url, "https://example.test/course")
        self.assertEqual(course.syllabus_url, "https://example.test/syllabus")
        self.assertEqual(
            list(course.teachers.values_list("pk", flat=True)), [teacher.pk]
        )
        self.assertEqual(
            CourseReview.objects.values_list("pk", "content").get(pk=review.pk),
            (review.pk, "Keep this review"),
        )
        self.assertEqual(
            CourseVote.objects.values_list("pk", "value").get(pk=vote.pk),
            (vote.pk, CourseVote.Value.RECOMMEND),
        )

        report = dry_run.as_dict()
        self.assertEqual(report["protected_field_changes"], [])
        self.assertEqual(report["counts"]["protected_field_changes"], 0)

    def test_older_import_appends_history_without_regressing_scalar_term(self) -> None:
        code = "ZZSYNC9241"
        teacher = Teacher.objects.create(name="Sync Future Term Instructor c055")
        course = Course.objects.create(
            subject_code=code,
            title="Synthetic Future Term Course",
            term_year=2027,
            term_semester="fall",
            terms=[{"year": 2027, "semester": "fall"}],
        )
        course.teachers.add(teacher)
        source = self.load_records(
            [
                make_course_record(
                    subject_code=code,
                    title="Outdated title",
                    department="",
                    staff=(teacher.name,),
                )
            ]
        )

        synchronize_courses(
            source,
            apply=True,
            reviewed=synchronize_courses(source).reviewed,
            expected_course_created=0,
            expected_course_updated=1,
            expected_teacher_created=0,
        )

        course.refresh_from_db()
        self.assertEqual(course.title, "Synthetic Future Term Course")
        self.assertEqual((course.term_year, course.term_semester), (2027, "fall"))
        self.assertIn({"year": 2026, "semester": "summer"}, course.terms)

    def test_duplicate_existing_identity_is_a_hard_failure(self) -> None:
        code = "ZZSYNC9251"
        teacher = Teacher.objects.create(name="Sync Collision Instructor 20f9")
        course_ids = []
        for suffix in ("A", "B"):
            course = Course.objects.create(
                subject_code=code,
                title=f"Synthetic Collision {suffix}",
                term_year=2025,
                term_semester="fall",
            )
            course.teachers.add(teacher)
            course_ids.append(str(course.pk))
        source = self.load_records(
            [make_course_record(subject_code=code, staff=(teacher.name,))]
        )

        with self.assertRaises(CourseSyncError) as raised:
            build_sync_plan(source)

        message = str(raised.exception)
        self.assertIn("Multiple existing courses match", message)
        for course_id in course_ids:
            self.assertIn(course_id, message)

    def test_equal_teacher_scores_choose_lowest_uuid_and_report_ambiguity(self) -> None:
        name = "Sync Ambiguous Instructor 12fe"
        lower_id = uuid.UUID("00000000-0000-0000-0000-000000000011")
        higher_id = uuid.UUID("00000000-0000-0000-0000-000000000012")
        lower = Teacher.objects.create(id=lower_id, name=name)
        Teacher.objects.create(id=higher_id, name=name)
        source = self.load_records(
            [make_course_record(subject_code="ZZSYNC9261", staff=(name,))]
        )

        plan = build_sync_plan(source)

        decision = plan.teacher_decisions[0]
        self.assertEqual(decision.teacher_id, str(lower.pk))
        self.assertEqual(
            decision.ambiguous_teacher_ids,
            [str(lower_id), str(higher_id)],
        )
        self.assertEqual(plan.counts["teacher_ambiguous"], 1)

    def test_two_complete_names_are_not_resolved_to_a_combined_legacy_profile(self) -> None:
        first = Teacher.objects.create(name="Zephyr Rao")
        second = Teacher.objects.create(name="Jasper Silva")
        Teacher.objects.create(name="Zephyr Rao Jasper Silva")
        source = self.load_records([make_course_record(staff=["Zephyr Rao, Jasper Silva"])])

        plan = build_sync_plan(source)

        self.assertEqual(plan.counts["teacher_exact"], 2)
        self.assertEqual(plan.counts["teacher_created"], 0)
        self.assertEqual(
            plan.operations[0].teacher_keys,
            tuple(sorted([f"existing:{first.pk}", f"existing:{second.pk}"])),
        )

    def test_reordered_name_is_reported_as_fuzzy_without_creating_teacher(self) -> None:
        teacher = Teacher.objects.create(name="Zephyr Fuzzy Lecturer 91ad")
        source = self.load_records(
            [
                make_course_record(
                    subject_code="ZZSYNC9271",
                    # The timetable uses capitals to mark a multi-word surname.
                    staff=("LECTURER 91AD, Zephyr Fuzzy",),
                )
            ]
        )

        plan = build_sync_plan(source)

        self.assertEqual(plan.counts["teacher_fuzzy"], 1)
        self.assertEqual(plan.counts["teacher_created"], 0)
        self.assertEqual(plan.teacher_decisions[0].teacher_id, str(teacher.pk))
        self.assertGreaterEqual(plan.teacher_decisions[0].score or 0, 0.72)


class CourseSynchronizationTransactionTests(TemporarySourceMixin, TransactionTestCase):

    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)

    def test_exception_after_teacher_creation_rolls_back_all_writes(self) -> None:
        code = "ZZSYNC9301"
        teacher_name = "Sync Rollback Instructor 4df4"
        source = self.load_records(
            [make_course_record(subject_code=code, staff=(teacher_name,))]
        )

        with mock.patch(
            "courses.services.course_sync.finalize_run",
            side_effect=RuntimeError("synthetic apply failure"),
        ):
            with self.assertRaisesRegex(RuntimeError, "synthetic apply failure"):
                synchronize_courses(
                    source,
                    apply=True,
                    reviewed=synchronize_courses(source).reviewed,
                    expected_course_created=1,
                    expected_course_updated=0,
                    expected_teacher_created=1,
                )

        self.assertFalse(Teacher.objects.filter(name=teacher_name).exists())
        self.assertFalse(Course.objects.filter(subject_code=code).exists())

        self.assertFalse(CatalogSyncChange.objects.exists())

    def test_advisory_lock_contention_aborts_without_writes(self) -> None:
        code = "ZZSYNC9311"
        teacher_name = "Sync Lock Instructor 66dd"
        source = self.load_records(
            [make_course_record(subject_code=code, staff=(teacher_name,))]
        )
        connection.ensure_connection()
        lock_holder = connection.Database.connect(**connection.get_connection_params())
        try:
            with lock_holder.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_advisory_xact_lock(%s)",
                    [COURSE_SYNC_ADVISORY_LOCK_ID],
                )

            with self.assertRaisesRegex(
                CourseSyncError,
                "Another course synchronization is already running",
            ):
                synchronize_courses(
                    source,
                    apply=True,
                    reviewed=synchronize_courses(source).reviewed,
                    expected_course_created=1,
                    expected_course_updated=0,
                    expected_teacher_created=1,
                )
        finally:
            lock_holder.rollback()
            lock_holder.close()

        self.assertFalse(Teacher.objects.filter(name=teacher_name).exists())
        self.assertFalse(Course.objects.filter(subject_code=code).exists())
