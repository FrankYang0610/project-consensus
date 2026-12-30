from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from io import StringIO
from threading import Event
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.db.models import F
from django.test import TransactionTestCase

from core.catalog_sync import compensation_plan, content_hash
from core.models import CatalogDatabaseIdentity, CatalogSyncChange, CatalogSyncRun
from courses.models import Course, CourseReview, CourseVote
from courses.services import course_sync
from courses.services.course_sync import CourseSyncError, load_course_source, synchronize_courses
from courses.tests._fixtures import write_json_source
from courses.tests.test_course_sync import TemporarySourceMixin
from teachers.models import Teacher


def instructor(name, kind="existing", **extra):
    return {
        "kind": kind,
        "name": name,
        "department": "Department A",
        "email": "",
        "labels": [f"A: {name}"],
        **extra,
    }


def key(row):
    return content_hash([row[f] for f in ("name", "email", "department")])[:16]


class CourseReleaseFixture(TemporarySourceMixin):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.a = instructor("Existing Person", email="existing@example.edu")
        self.b = instructor(
            "New Instructor",
            "directory",
            email="new@polyu.edu.hk",
            title="Lecturer",
            directory_url="https://www.polyu.edu.hk/people/",
        )
        self.teacher = Teacher.objects.create(
            name=self.a["name"], email=self.a["email"], department=self.a["department"]
        )
        self.course = Course.objects.create(
            subject_code="TEST123",
            title="Earlier title",
            department="Department A",
            teaching_type="LEC",
            term_year=2025,
            term_semester="fall",
            terms=[],
        )
        self.course.teachers.add(self.teacher)
        self.subject = {
            "metadata": dict(
                subject_code="TEST123",
                title="Updated title",
                department="Department A",
                offering_department="Department A",
                level="3",
                credits="3.0",
                course_category="",
                teaching_type="",
                selection_category="",
            ),
            "variants": 3,
            "teacher_sets": [[key(self.a)], [key(self.b)], [key(self.b), key(self.a)]],
        }
        self.section = dict(
            raw_records=5,
            unchanged_records=1,
            subjects=[self.subject],
            deferred=[
                {"subject_code": "HOLD234", "variants": 1, "reasons": ["ambiguous staff"]},
            ],
        )
        self.document = {
            "schema": "course-update-v1",
            "source": dict(
                archive_sha256="1" * 64,
                raw_sha256="2" * 64,
                merged_sha256="3" * 64,
                seed_sha256="4" * 64,
                reference_raw_sha256="5" * 64,
                raw_records=10,
                merged_records=4,
            ),
            "teachers": {key(t): t for t in [self.a, self.b]},
            "terms": {"20253": self.section, "20261": deepcopy(self.section)},
        }

    def load(self, term="20253", document=None):
        data = document or self.document
        path, sha = write_json_source(
            self.source_path(),
            {**data, "content_sha256": content_hash(data)},
        )
        return load_course_source(path, term, sha, 5)

    @staticmethod
    def apply(source, plan):
        return synchronize_courses(
            source,
            apply=True,
            reviewed=plan.reviewed,
            expected_course_created=plan.counts["course_created"],
            expected_course_updated=plan.counts["course_updated"],
            expected_teacher_created=plan.counts["teacher_created"],
        )


class CourseReleaseTests(CourseReleaseFixture, TransactionTestCase):
    def test_reviewed_identities_are_sets_and_cross_term_replay_is_empty(self):
        summer = self.load()
        preview = synchronize_courses(summer)
        self.assertEqual(preview.counts["course_created"], 2)
        self.assertEqual(preview.counts["course_updated"], 1)
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertEqual(Teacher.objects.count(), 1)
        run = self.apply(summer, preview)
        created = Teacher.objects.get(name=self.b["name"])
        self.assertEqual((created.email, created.title), ("new@polyu.edu.hk", "Lecturer"))
        identities = {
            frozenset(c.teachers.values_list("pk", flat=True)): c.pk for c in Course.objects.all()
        }
        self.assertEqual(identities[frozenset([self.teacher.pk])], self.course.pk)
        self.assertIn(frozenset([created.pk]), identities)
        self.assertIn(frozenset([self.teacher.pk, created.pk]), identities)
        self.assertFalse(Course.objects.filter(subject_code="HOLD234").exists())
        self.assertEqual(CatalogSyncChange.objects.filter(run_id=run.run_id).count(), 4)
        fall = self.load("20261")
        later = synchronize_courses(fall)
        self.assertEqual(later.counts["teacher_created"], 0)
        self.assertEqual(later.counts["course_updated"], 3)
        self.apply(fall, later)
        self.course.refresh_from_db()
        self.assertEqual(self.course.teaching_type, "LEC")
        self.assertEqual((self.course.term_year, self.course.term_semester), (2025, "fall"))
        self.assertEqual(
            self.course.terms,
            [
                {"year": 2025, "semester": "fall"},
                {"year": 2026, "semester": "summer"},
                {"year": 2026, "semester": "fall"},
            ],
        )
        for source in (summer, fall):
            again = synchronize_courses(source)
            self.assertEqual(again.counts["course_unchanged"], 3)
            self.assertIsNone(self.apply(source, again).run_id)
        self.assertEqual(CatalogSyncRun.objects.count(), 2)
        self.assertEqual(Teacher.objects.count(), 2)
        self.assertSetEqual(
            set(identities.values()), set(Course.objects.values_list("pk", flat=True))
        )

    def test_later_terms_are_checked_but_do_not_create_teachers_early(self):
        self.subject["teacher_sets"] = [[key(self.a)]]
        later = instructor("Later Lecturer")
        self.document["teachers"][key(later)] = later
        self.document["terms"]["20261"]["subjects"][0]["teacher_sets"].append([key(later)])
        summer = self.load()
        with self.assertRaisesRegex(CourseSyncError, "Expected one existing teacher"):
            synchronize_courses(summer)
        self.assertFalse(CatalogSyncRun.objects.exists())
        Teacher.objects.create(name=later["name"], department=later["department"])
        preview = synchronize_courses(summer)
        self.assertEqual(preview.counts["teacher_created"], 0)
        self.apply(summer, preview)
        self.assertFalse(Teacher.objects.filter(name=self.b["name"]).exists())
        self.assertEqual(synchronize_courses(self.load("20261")).counts["teacher_created"], 1)

    def test_unreviewed_duplicate_of_an_approved_creation_is_blocked(self):
        source = self.load()
        Teacher.objects.create(
            name=self.b["name"], email=self.b["email"], department=self.b["department"]
        )
        with self.assertRaisesRegex(CourseSyncError, "Unreviewed existing teacher"):
            synchronize_courses(source)
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_receipt_cannot_be_reused_after_manual_teacher_change(self):
        source = self.load()
        self.apply(source, synchronize_courses(source))
        Teacher.objects.filter(name=self.b["name"]).update(department="Transferred")
        with self.assertRaisesRegex(CourseSyncError, "Previously created teacher changed"):
            synchronize_courses(source)
        self.assertEqual(Teacher.objects.count(), 2)

    def test_homonym_outside_the_department_requires_independent_review(self):
        old = Teacher.objects.create(name="Instructor New", department="Unrelated unit")
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.load())
        self.b["namesakes_sha256"] = content_hash([[old.name, old.email, old.department]])
        source = self.load()
        self.apply(source, synchronize_courses(source))
        self.assertEqual(synchronize_courses(source).counts["teacher_created"], 0)
        self.assertFalse(old.courses.exists())

    def test_unknown_occupied_and_ambiguous_targets_are_not_created_or_reassigned(self):
        source = self.load()
        Teacher.objects.create(name="Unrelated Person", email=self.b["email"].upper())
        with self.assertRaisesRegex(CourseSyncError, "Identifier already belongs"):
            synchronize_courses(source)
        Teacher.objects.exclude(pk=self.teacher.pk).delete()
        self.teacher.name = "Renamed"
        self.teacher.save(update_fields=["name"])
        with self.assertRaises(CourseSyncError):
            synchronize_courses(source)
        self.teacher.name = self.a["name"]
        self.teacher.save(update_fields=["name"])
        other = Teacher.objects.create(
            name=self.teacher.name, email=self.teacher.email, department=self.teacher.department
        )
        with self.assertRaisesRegex(CourseSyncError, "Expected one existing teacher"):
            synchronize_courses(source)
        owner = [self.teacher.name, self.teacher.email, self.teacher.department, ""]
        self.a.update(
            anchor_subject=self.course.subject_code, owners_sha256=content_hash([owner, owner])
        )
        anchored = self.load()
        self.assertEqual(synchronize_courses(anchored).counts["course_created"], 2)
        self.course.teachers.add(other)
        with self.assertRaisesRegex(CourseSyncError, "Ambiguous course anchor"):
            synchronize_courses(anchored)

    def test_invalid_fields_duplicate_set_and_miscount_fail_before_planning(self):
        for mutate in (
            lambda t: t["teachers"][key(self.b)].update(rating_overall=10),
            lambda t: t["teachers"][key(self.b)].update(name="Edited"),
            lambda t: t["terms"]["20261"]["subjects"][0]["metadata"].update(curriculum=[]),
            lambda t: t["terms"]["20253"]["subjects"][0].update(teacher_sets=[["missing"]]),
            lambda t: t["terms"]["20253"]["subjects"][0]["teacher_sets"].append(
                [key(self.a), key(self.b)]
            ),
            lambda t: t["terms"]["20253"].update(unchanged_records=0),
        ):
            data = deepcopy(self.document)
            mutate(data)
            with self.assertRaises(CourseSyncError):
                self.load(document=data)
        self.assertFalse(CatalogSyncRun.objects.exists())

    def test_unchanged_counts_cannot_mask_database_or_plan_drift(self):
        source = self.load()
        plan = synchronize_courses(source)
        copy = deepcopy(plan.reviewed)
        plan.reviewed["payload"]["courses"].clear()
        with self.assertRaisesRegex(CommandError, "fingerprint"):
            self.apply(source, plan)
        plan.reviewed = copy
        self.course.title = "Administrator edit"
        self.course.save(update_fields=["title"])
        with self.assertRaisesRegex(CommandError, "drift"):
            self.apply(source, plan)
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertEqual(Teacher.objects.count(), 1)

    def test_transaction_failure_during_ledger_write_and_safe_retry(self):
        source = self.load()
        plan = synchronize_courses(source)
        with patch.object(course_sync, "finalize_run", side_effect=RuntimeError("fault")):
            with self.assertRaisesRegex(RuntimeError, "fault"):
                self.apply(source, plan)
        self.assertFalse(CatalogSyncChange.objects.exists())
        self.assertFalse(CatalogSyncRun.objects.exists())
        self.assertEqual(
            (
                Course.objects.count(),
                Teacher.objects.count(),
                Course.teachers.through.objects.count(),
            ),
            (1, 1, 1),
        )
        self.course.refresh_from_db()
        self.assertEqual(self.course.terms, [])
        self.apply(source, plan)
        self.assertEqual(Course.objects.count(), 3)

    def test_committed_cache_error_is_not_reported_as_a_rollback(self):
        source = self.load()
        with patch.object(course_sync, "invalidate_catalog", side_effect=RuntimeError("offline")):
            with self.assertRaisesRegex(CommandError, "committed.*cache processing failed"):
                self.apply(source, synchronize_courses(source))
        run = CatalogSyncRun.objects.get()
        self.assertEqual((run.status, run.postprocess_status), ("applied", "failed"))
        self.assertEqual(Course.objects.count(), 3)
        actions = compensation_plan(run.pk)["payload"]["actions"]
        self.assertEqual([a["object_id"] for a in actions], [str(self.course.pk)])
        self.assertNotIn("terms", actions[0]["after"])

    def test_cli_rejects_missing_plan_and_cross_database_plan(self):
        source = self.load()
        args = [
            "--source",
            str(source.path),
            "--term",
            "20253",
            "--expected-records",
            "5",
            "--expected-sha256",
            source.sha256,
            "--apply",
            "--expect-course-created",
            "2",
            "--expect-course-updated",
            "1",
            "--expect-teacher-created",
            "1",
        ]
        with self.assertRaisesRegex(CommandError, "--apply-plan"):
            call_command("sync_courses", *args, stdout=StringIO())
        plan = synchronize_courses(source)
        with patch.dict("os.environ", CATALOG_TARGET_REALM="a-different-catalog"):
            with self.assertRaisesRegex(CommandError, "database_identity"):
                self.apply(source, plan)

    def test_concurrent_review_and_vote_survive_catalog_write(self):
        self.assertEqual(connection.vendor, "postgresql")
        user = get_user_model().objects.create_user(username="reviewer")
        course_id = self.course.pk
        source = self.load()
        plan = synchronize_courses(source)
        ready = Event()
        write = course_sync._apply_plan

        def web_request():
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '8s'")
                CourseReview.objects.create(
                    course_id=course_id,
                    author_id=user.pk,
                    overall_rating=9,
                    content="Concurrent review",
                )
                CourseVote.objects.create(
                    course_id=course_id, user_id=user.pk, value=CourseVote.Value.RECOMMEND
                )
                ready.set()
                Course.objects.filter(pk=course_id).update(
                    rating_score=9,
                    rating_reviews_count=F("rating_reviews_count") + 1,
                    rating_recommend_count=F("rating_recommend_count") + 1,
                )
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:

            def concurrent_apply(*args):
                nonlocal future
                future = executor.submit(web_request)
                self.assertTrue(ready.wait(5), "foreign-key insert blocked by catalog lock")
                return write(*args)

            future = None
            with patch.object(course_sync, "_apply_plan", side_effect=concurrent_apply):
                self.apply(source, plan)
            future.result(timeout=10)
        self.course.refresh_from_db()
        self.assertEqual(
            (
                self.course.rating_score,
                self.course.rating_reviews_count,
                self.course.rating_recommend_count,
            ),
            (9, 1, 1),
        )
        self.assertEqual(CourseReview.objects.get().content, "Concurrent review")
        self.assertEqual(CourseVote.objects.get().value, CourseVote.Value.RECOMMEND)


class CourseReplayTests(CourseReleaseFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.source = self.load()
        result = self.apply(self.source, synchronize_courses(self.source))
        self.run = CatalogSyncRun.objects.get(pk=result.run_id)

    def add_namesake(self, department="Department B"):
        # A later release explicitly reviewed the existing instructor in A.
        namesakes = Teacher.objects.exclude(pk=self.teacher.pk).values_list(
            "name", "email", "department"
        )
        person = instructor(
            "Instructor New", "roster", department=department,
            namesakes_sha256=content_hash(sorted(namesakes)),
        )
        section = deepcopy(self.section)
        section["subjects"][0]["metadata"]["subject_code"] = "SECOND234"
        section["subjects"][0]["teacher_sets"] = [[key(person)]]
        document = {**self.document, "teachers": {key(person): person}, "terms": {"20262": section}}
        source = self.load("20262", document)
        return self.apply(source, synchronize_courses(source))

    def test_later_reviewed_namesake_does_not_reopen_a_completed_term(self):
        self.add_namesake()
        before = set(Course.teachers.through.objects.values_list("course_id", "teacher_id"))
        preview = synchronize_courses(self.source)
        self.assertEqual(preview.as_dict()["verified_run"], str(self.run.pk))
        self.assertEqual(preview.counts["course_unchanged"], 3)
        self.assertIsNone(self.apply(self.source, preview).run_id)
        self.assertEqual(CatalogSyncRun.objects.count(), 2)
        self.assertSetEqual(before, set(Course.teachers.through.objects.values_list("course_id", "teacher_id")))
        # An unprocessed term and a different file still require fresh review.
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.load("20261"))
        self.document["source"]["archive_sha256"] = "a" * 64
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.load())

    def test_two_later_reviews_preserve_the_original_identity(self):
        self.add_namesake()
        self.add_namesake("Department C")
        preview = synchronize_courses(self.source)
        self.assertEqual(preview.verified_run, str(self.run.pk))
        self.assertEqual(preview.counts["course_unchanged"], 3)
        self.assertEqual(Teacher.objects.count(), 4)

    def test_replay_only_checks_the_selected_term_but_new_import_checks_everyone(self):
        first = deepcopy(self.document)
        course = first["terms"]["20253"]["subjects"][0]
        course["metadata"]["subject_code"] = "EARLY123"
        course["teacher_sets"] = [[key(self.a)]]
        source = self.load(document=first)
        run = self.apply(source, synchronize_courses(source))
        Teacher.objects.create(name=self.b["name"], department="Unreviewed")
        self.assertEqual(synchronize_courses(source).verified_run, run.run_id)
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.load("20261", first))

    def test_replay_cannot_hide_changed_identifier_ownership(self):
        self.add_namesake()
        Teacher.objects.create(name="Another Person", department="Other", email=self.b["email"])
        with self.assertRaisesRegex(CourseSyncError, "Identifier already belongs"):
            synchronize_courses(self.source)

    def test_subsequent_unreviewed_or_same_department_namesake_still_blocks(self):
        self.add_namesake()
        other = Teacher.objects.create(name="Instructor New", department="Third department")
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.source)
        Teacher.objects.filter(pk=other.pk).update(department=self.b["department"])
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.source)

    def test_later_namesake_requires_intact_review_evidence_and_completed_cache(self):
        run = self.add_namesake()
        change = CatalogSyncChange.objects.get(run_id=run.run_id, model_label="teachers.teacher")
        change.run.postprocess_status = "failed"
        change.run.save(update_fields=["postprocess_status"])
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.source)
        change.run.postprocess_status = "completed"
        change.run.save(update_fields=["postprocess_status"])
        change.evidence["source"]["namesakes_sha256"] = "0" * 64
        change.save(update_fields=["evidence"])
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.source)

    def test_replay_blocks_lost_term_or_roster_after_preview(self):
        plan = synchronize_courses(self.source)
        self.course.refresh_from_db()
        Course.objects.filter(pk=self.course.pk).update(terms=self.course.terms[:1])
        with self.assertRaisesRegex(CourseSyncError, "offering"):
            self.apply(self.source, plan)
        Course.objects.filter(pk=self.course.pk).update(terms=self.course.terms)
        self.course.teachers.clear()
        with self.assertRaisesRegex(CourseSyncError, "offering"):
            synchronize_courses(self.source)
        self.assertEqual(CatalogSyncRun.objects.count(), 1)

    def test_replay_keeps_later_metadata_but_requires_original_terms(self):
        self.document["terms"]["20261"]["subjects"][0]["metadata"]["title"] = "New title"
        later = self.load("20261")
        self.apply(later, synchronize_courses(later))
        self.assertEqual(synchronize_courses(self.source).counts["course_unchanged"], 3)
        self.course.refresh_from_db()
        self.assertEqual(self.course.title, "New title")
        Course.objects.filter(pk=self.course.pk).update(terms=self.course.terms[1:])
        with self.assertRaisesRegex(CourseSyncError, "offering"):
            synchronize_courses(self.source)

    def test_same_course_identity_on_a_replacement_uuid_is_not_a_replay(self):
        self.course.refresh_from_db()
        original = self.course.pk
        self.course.pk = None
        self.course.save()
        self.course.teachers.add(self.teacher)
        Course.objects.filter(pk=original).update(merged_into=self.course)
        with self.assertRaisesRegex(CourseSyncError, "offering"):
            synchronize_courses(self.source)

    def test_replay_rejects_missing_creation_ledger_and_tampered_plan(self):
        self.run.changes.filter(model_label="courses.course", before={}).first().delete()
        with self.assertRaisesRegex(CourseSyncError, "offering"):
            synchronize_courses(self.source)
        self.run.plan["payload"]["courses"].clear()
        self.run.save(update_fields=["plan"])
        with self.assertRaisesRegex(CourseSyncError, "fingerprint"):
            synchronize_courses(self.source)

    def test_replay_requires_the_original_recorded_teacher_set(self):
        change = self.run.changes.filter(model_label="courses.course", before={}).first()
        change.after["teachers"] = []
        change.save(update_fields=["after"])
        with self.assertRaisesRegex(CourseSyncError, "offering"):
            synchronize_courses(self.source)

    def test_namesake_creation_must_match_its_recorded_identity(self):
        run = self.add_namesake()
        change = CatalogSyncChange.objects.get(run_id=run.run_id, model_label="teachers.teacher")
        change.after["department"] = "Different department"
        change.save(update_fields=["after"])
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            synchronize_courses(self.source)

    def test_replay_still_binds_its_preview_to_the_current_database(self):
        preview = synchronize_courses(self.source)
        with patch.dict("os.environ", CATALOG_TARGET_REALM="restored-copy"):
            self.assertEqual(synchronize_courses(self.source).verified_run, str(self.run.pk))
            with self.assertRaisesRegex(CommandError, "database_identity"):
                self.apply(self.source, preview)
        self.assertEqual(CatalogSyncRun.objects.count(), 1)

    def test_another_catalog_cannot_use_the_original_receipt(self):
        CatalogDatabaseIdentity.objects.update(identity="00000000-0000-4000-8000-000000000001")
        with self.assertRaisesRegex(CourseSyncError, "catalog"):
            synchronize_courses(self.source)

    def test_replay_cannot_restore_a_compensated_change(self):
        change = self.run.changes.get(object_id=str(self.course.pk))
        change.compensated_fields = ["title"]
        change.save(update_fields=["compensated_fields"])
        with self.assertRaisesRegex(CourseSyncError, "offering"):
            synchronize_courses(self.source)

    def test_duplicate_receipts_or_failed_cache_cannot_signal_success(self):
        self.run.postprocess_status = "failed"
        self.run.save(update_fields=["postprocess_status"])
        with self.assertRaisesRegex(CourseSyncError, "incomplete"):
            synchronize_courses(self.source)
        self.run.pk = None
        self.run.save()
        with self.assertRaisesRegex(CourseSyncError, "Multiple"):
            synchronize_courses(self.source)
