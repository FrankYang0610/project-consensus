"""Release successors keep original course IDs without exposing duplicate pages."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.management.base import CommandError
from django.db import connections, transaction
from django.test import TransactionTestCase
from django.utils.timezone import now
from rest_framework.test import APIClient

from accounts.models import Profile
from core.catalog_sync import compensation_plan, content_hash
from core.models import CatalogSyncRun
from courses.models import Course, CourseReview, CourseVote
from courses.services.course_history import offering_digest, repair_history
from courses.services.course_review_create import create_course_review
from courses.services.course_sync import CourseSyncError, synchronize_courses
from courses.services.course_voting import toggle_course_vote
from courses.tests.test_course_release import CourseReleaseFixture, instructor, key
from teachers.models import Teacher, TeacherSourceBinding


class OfferingTests(CourseReleaseFixture, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.person = instructor("Lee, JL", "roster")
        self.document["teachers"] = {key(self.a): self.a, key(self.person): self.person}
        for part in self.document["terms"].values():
            part["subjects"][0]["teacher_sets"] = [[key(self.person), key(self.a)]]
        assignment = {
            "subject_code": self.course.subject_code, "title": self.course.title,
            "initial_term": "20251", "reason": "assignment", "catalog": {},
            "evidence": {"20251": {"seed_index": 0, "staff": [self.person["name"]]}},
            "before": [[self.teacher.name, self.teacher.email, self.teacher.department]],
            "after": [key(self.person)],
        }
        self.unknown = Teacher.objects.create(name="Unknown", department="A")
        self.old = self.offering(2025)
        self.old.teachers.add(self.unknown)
        self.keep = self.offering(2026)
        before = [["Unknown", "", "A"]]
        self.pair = {
            "duplicate": {
                "subject_code": self.old.subject_code, "title": self.old.title,
                "initial_term": "20251", "reason": "unlisted", "catalog": {},
                "evidence": {"20251": {"seed_index": 1, "staff": []}},
                "before": before, "after": [],
            },
            "duplicate_sha256": offering_digest(self.old, before),
            "retain": [], "retain_sha256": offering_digest(self.keep, []),
        }
        base = {"sha256": "e" * 64, "terms": ["20251", "20253", "20261"]}
        self.document.update(schema="course-update-v3", base=base, history=[assignment], consolidations=[self.pair])
        for term in [None, *base["terms"]]:
            source = {"sha256": base["sha256"], **({"term": term} if term else self.document["source"])}
            CatalogSyncRun.objects.create(
                kind="courses" if term else "course_history", status="applied", postprocess_status="completed",
                plan={"source": source}, counts={"skipped": 0}, completed_at=now(),
            )
        self.url = f"/api/courses/{self.old.pk}/"
        self.user = get_user_model().objects.create_user(username="reader")
        Profile.objects.create(user=self.user, nickname="Reader")
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    @staticmethod
    def offering(year):
        return Course.objects.create(
            subject_code="EMPTY1", title="Project", level="3", term_year=year, term_semester="fall",
            terms=[{"year": year, "semester": "fall"}],
        )

    def repair(self, plan=None):
        source = self.load()
        return repair_history(source.path, source.sha256, reviewed=plan)

    def test_old_links_resolve_without_listing_a_duplicate_or_losing_the_old_roster(self):
        run = self.repair(self.repair())
        self.assertEqual(run["counts"]["terms_transferred"], 1)
        self.assertEqual(self.repair()["already_applied"], run["run_id"])
        self.assertEqual(Course.all_objects.count(), 3)
        self.assertEqual(Course.objects.count(), 2)
        self.assertEqual(self.old.teachers.get(), self.unknown)
        self.assertFalse(self.unknown.courses.exists())
        self.assertFalse(self.keep.teachers.exists())
        self.assertFalse(compensation_plan(run["run_id"])["payload"]["actions"])
        self.keep.refresh_from_db()
        self.assertEqual(self.keep.term_year, 2026)
        self.assertEqual([t["year"] for t in self.keep.terms], [2026, 2025])
        detail = self.api.get(self.url).json()
        self.assertEqual(detail["courseId"], str(self.keep.pk))
        self.assertEqual(detail["otherTeacherCourses"], [])
        self.assertEqual(self.api.get("/api/courses/?subjectCode=EMPTY1").json()["count"], 1)
        self.assertEqual(self.api.get(f"/api/teachers/{self.unknown.pk}/courses/").json(), [])
        plan = synchronize_courses(self.load())
        self.assertEqual(plan.counts["teacher_created"], 0)

    def test_direct_and_nested_reviews_votes_and_filters_share_canonical_identity(self):
        self.repair(self.repair())
        data = {"courseId": str(self.old.pk), "onlyText": True, "content": "Useful", "term": self.old.terms[0]}
        created = self.api.post("/api/reviews/", data, format="json")
        self.assertEqual(created.status_code, 201, created.json())
        self.assertEqual(created.json()["courseId"], str(self.keep.pk))
        self.assertEqual(self.api.post(self.url + "reviews/", data, format="json").status_code, 400)
        self.assertEqual(self.api.get(f"/api/reviews/?courseId={self.old.pk}").json()["count"], 1)
        vote = self.api.post(self.url + "vote/", {"voteType": "recommend"}, format="json")
        self.assertEqual(vote.json()["courseId"], str(self.keep.pk))
        self.assertEqual(CourseVote.objects.get().course_id, self.keep.pk)
        self.assertEqual(CourseReview.objects.get().term_year, 2025)
        self.assertEqual(CourseReview.objects.get().course_id, self.keep.pk)

    def test_requests_loaded_before_commit_resolve_again_at_write_time(self):
        self.repair(self.repair())
        create_course_review(self.user, self.old, {"content": "Great", "only_text": True})
        toggle_course_vote(user=self.user, course=self.old, vote_type="recommend")
        self.assertEqual(CourseVote.objects.get().course_id, self.keep.pk)
        self.assertEqual(CourseReview.objects.get().course_id, self.keep.pk)

    def test_missing_receipts_or_incomplete_history_block_the_entire_batch(self):
        with self.assertRaisesRegex(CourseSyncError, "repair_course_history"):
            synchronize_courses(self.load())
        CatalogSyncRun.objects.filter(kind="course_history").update(counts={"skipped": 1})
        with self.assertRaisesRegex(CourseSyncError, "base inventory"):
            self.repair()
        CatalogSyncRun.objects.filter(kind="course_history").update(counts={"skipped": 0})
        CatalogSyncRun.objects.filter(plan__source__term="20251").update(postprocess_status="failed")
        with self.assertRaisesRegex(CourseSyncError, "term receipts"):
            self.repair()

    def test_both_sides_are_protected_and_no_other_correction_commits(self):
        plan = self.repair()
        for course in (self.old, self.keep):
            with self.subTest(course=course.pk):
                vote = CourseVote.objects.create(user=self.user, course=course, value="recommend")
                with self.assertRaisesRegex(CourseSyncError, "activity"):
                    self.repair(plan)
                vote.delete()
                Course.objects.filter(pk=course.pk).update(curriculum=[{"id": 1}])
                with self.assertRaisesRegex(CourseSyncError, "protected content"):
                    self.repair(plan)
                Course.objects.filter(pk=course.pk).update(curriculum=[])
        self.assertEqual(self.course.teachers.get(), self.teacher)
        self.assertEqual(Course.objects.count(), 3)

    def test_changed_metadata_wrong_roster_or_existing_alias_fail_closed(self):
        plan = self.repair()
        Course.objects.filter(pk=self.keep.pk).update(credits="6")
        with self.assertRaisesRegex(CourseSyncError, "catalog"):
            self.repair(plan)
        Course.objects.filter(pk=self.keep.pk).update(credits="")
        self.keep.teachers.add(self.teacher)
        with self.assertRaisesRegex(CourseSyncError, "ambiguous"):
            self.repair(plan)
        self.keep.teachers.clear()
        Course.all_objects.filter(pk=self.course.pk).update(merged_into_id=self.old.pk)
        with self.assertRaises(CourseSyncError):
            self.repair(plan)

    def test_forged_evidence_overlap_and_duplicate_target_are_rejected(self):
        self.pair["duplicate"]["evidence"]["20251"]["staff"] = ["Someone"]
        with self.assertRaisesRegex(CourseSyncError, "Invalid history"):
            self.repair()
        self.pair["duplicate"]["evidence"]["20251"]["staff"] = []
        self.document["consolidations"].append(deepcopy(self.pair))
        with self.assertRaisesRegex(CourseSyncError, "Invalid consolidation"):
            self.repair()
        self.document["consolidations"].pop()
        self.keep.terms += self.old.terms
        self.keep.save(update_fields=["terms"])
        self.pair["retain_sha256"] = offering_digest(self.keep, [])
        with self.assertRaisesRegex(CourseSyncError, "overlapping"):
            self.repair()

    def test_failure_after_both_writes_rolls_back_and_allows_retry(self):
        plan = self.repair()
        with patch("courses.services.course_history.finalize_run", side_effect=RuntimeError("simulated")):
            with self.assertRaisesRegex(RuntimeError, "simulated"):
                self.repair(plan)
        self.assertEqual(CatalogSyncRun.objects.count(), 4)
        self.assertEqual(Course.objects.count(), 3)
        self.assertEqual(Teacher.objects.count(), 2)
        self.keep.refresh_from_db()
        self.assertEqual(len(self.keep.terms), 1)
        self.assertEqual(self.repair(plan)["counts"]["courses_consolidated"], 1)

    def test_new_roster_stays_separate_and_warnings_follow_verified_bindings(self):
        person = self.person
        other = Teacher.objects.create(name=person["name"], department="Other")
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            self.repair()
        person["namesakes_sha256"] = content_hash([[other.name, "", other.department]])
        self.repair(self.repair())
        teacher = self.course.teachers.get()
        self.assertNotEqual(teacher.pk, other.pk)
        self.assertFalse(teacher.email)
        self.assertIn("rosterOnly", self.api.get(f"/api/teachers/{teacher.pk}/").json())
        self.assertTrue(self.api.get(f"/api/courses/{self.course.pk}/").json()["teachers"][0]["rosterOnly"])
        self.assertFalse(self.api.get(f"/api/teachers/{other.pk}/").json()["rosterOnly"])
        TeacherSourceBinding.objects.create(teacher=teacher, namespace="profile", relation_key="official",
                                            context_digest="f" * 64)
        self.assertFalse(self.api.get(f"/api/teachers/{teacher.pk}/").json()["rosterOnly"])

    def test_independent_web_lock_and_subsequent_review_prevent_consolidation(self):
        plan = self.repair()
        locked, resume = Event(), Event()

        def write_review():
            try:
                with transaction.atomic():
                    course = Course.objects.select_for_update(no_key=True).get(pk=self.old.pk)
                    locked.set()
                    self.assertTrue(resume.wait(10))
                    CourseReview.objects.create(course=course, author_id=self.user.pk, content="Keep this", only_text=True)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as pool:
            writer = pool.submit(write_review)
            try:
                self.assertTrue(locked.wait(10))
                with self.assertRaisesRegex(CourseSyncError, "fresh preview"):
                    self.repair(plan)
            finally:
                resume.set()
            writer.result(timeout=10)
        with self.assertRaisesRegex(CourseSyncError, "activity"):
            self.repair(plan)
        self.assertEqual(CourseReview.objects.get().course_id, self.old.pk)
        self.assertEqual(Course.objects.count(), 3)

    def test_sealed_plan_cannot_be_retargeted(self):
        plan = self.repair()
        plan["payload"]["consolidations"][0]["target"] = str(self.course.pk)
        with self.assertRaisesRegex(CommandError, "fingerprint"):
            self.repair(plan)
        self.assertEqual(Course.objects.count(), 3)

    def test_two_misattributions_require_the_same_timetable_label_in_every_term(self):
        keep = Teacher.objects.create(name="Earlier mismatch", department="B")
        self.keep.teachers.add(keep)
        self.pair["retain"] = [["Earlier mismatch", "", "B"]]
        self.pair["retain_sha256"] = offering_digest(self.keep, self.pair["retain"])
        self.pair["duplicate"].update(
            reason="assignment", after=[key(self.person)],
            evidence={"20251": {"seed_index": 1, "staff": [self.person["name"]]}},
        )
        row = dict(self.pair["duplicate"], before=self.pair["retain"], initial_term="20261",
                   evidence={"20261": {"seed_index": 2, "staff": ["Another person"]}})
        self.document["history"].append(row)
        with self.assertRaisesRegex(CourseSyncError, "timetable label"):
            self.repair()
        row["evidence"]["20261"]["staff"] = [self.person["name"]]
        self.repair(self.repair())
        self.assertEqual(self.keep.teachers.get(), self.course.teachers.get())
        self.assertEqual(self.keep.teachers.get().name, self.person["name"])
        self.assertEqual(self.old.teachers.get(), self.unknown)

    def test_same_department_namesake_cannot_be_approved_by_digest(self):
        other = Teacher.objects.create(name="JL Lee", department=self.person["department"])
        self.person["namesakes_sha256"] = content_hash([[other.name, "", other.department]])
        with self.assertRaisesRegex(CourseSyncError, "namesake"):
            self.repair()
