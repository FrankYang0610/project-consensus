"""Real Web service writes survive teacher sync and field compensation."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest import mock

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import TransactionTestCase

from core import catalog_sync
from core.catalog_sync import apply_compensation, compensation_plan
from core.models import CatalogDatabaseIdentity
from courses.models import Course, CourseReview, CourseVote
from courses.services import course_aggregates
from courses.services.course_review_create import create_course_review
from courses.services.course_voting import toggle_course_vote
from teachers.models import Teacher
from teachers.services import teacher_sync
from teachers.services.teacher_sync import build_teacher_plan, synchronize_teachers
from teachers.tests.test_teacher_sync import SourceMixin


class TeacherContentConcurrencyTests(SourceMixin, TransactionTestCase):
    def setUp(self):
        super().setUp()
        CatalogDatabaseIdentity.objects.get_or_create(singleton=1)
        self.teacher = Teacher.objects.create(name="Ada Example", email="ada@example.org", department="Science", title="Original title")
        self.course = Course.objects.create(subject_code="LIVE1", title="Historical course", term_year=2024, term_semester="spring",
                                            terms=[{"year": 2024, "semester": "spring"}], curriculum=[{"id": "preserved"}])
        self.course.teachers.add(self.teacher)
        User = get_user_model()
        self.author = User.objects.create_user(username="concurrent-review-author")
        self.voter = User.objects.create_user(username="concurrent-course-voter")
        self.source_input = self.source([{"name": self.teacher.name, "email": self.teacher.email,
                                         "department": "Science", "title": "Updated title"}])

    def perform_with_concurrent_web_writes(self, action, patch_target, original_record_change):
        if connections["default"].vendor != "postgresql":
            self.skipTest("Requires real PostgreSQL row locks and independent Web connections")
        review_reached_teacher_update, vote_started = Event(), Event()
        futures = []
        original_aggregate = course_aggregates.recompute_teacher_aggregates

        def aggregate_after_review_insert(teacher):
            review_reached_teacher_update.set()
            return original_aggregate(teacher)

        def create_review():
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SET statement_timeout = '10s'")
                review = create_course_review(get_user_model().objects.get(pk=self.author.pk),
                    Course.objects.get(pk=self.course.pk), {"content": "<p>Concurrent preserved review</p>",
                    "overall_rating": 8.0, "only_text": False, "term_year": 2026, "term_semester": "fall"})
                return review.pk
            finally:
                connections["default"].close()

        def create_vote():
            try:
                with connections["default"].cursor() as cursor:
                    cursor.execute("SET statement_timeout = '10s'")
                vote_started.set()
                return toggle_course_vote(user=get_user_model().objects.get(pk=self.voter.pk),
                                          course=Course.objects.get(pk=self.course.pk), vote_type=CourseVote.Value.RECOMMEND)
            finally:
                connections["default"].close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            def during_directory_write(*args, **kwargs):
                if args[1].casefold() == "teachers.teacher" and not futures:
                    futures.append(executor.submit(create_review))
                    futures.append(executor.submit(create_vote))
                    # The real review has been inserted and its aggregation is
                    # now attempting the teacher row held by the directory task.
                    self.assertTrue(review_reached_teacher_update.wait(timeout=5))
                    self.assertTrue(vote_started.wait(timeout=5))
                return original_record_change(*args, **kwargs)

            with mock.patch("courses.services.course_aggregates.recompute_teacher_aggregates", side_effect=aggregate_after_review_insert):
                with mock.patch(patch_target, side_effect=during_directory_write):
                    result = action()
            self.assertEqual(len(futures), 2)
            review_id = futures[0].result(timeout=12)
            vote = futures[1].result(timeout=12)
        self.teacher.refresh_from_db()
        self.course.refresh_from_db()
        review = CourseReview.objects.get(pk=review_id)
        self.assertIn("Concurrent preserved review", review.content)
        self.assertEqual((review.author_id, review.course_id, review.term_year, review.term_semester),
                         (self.author.pk, self.course.pk, 2026, "fall"))
        self.assertEqual((self.teacher.rating_reviews_count, self.teacher.rating_overall), (1, 8.0))
        self.assertEqual((self.course.rating_reviews_count, self.course.rating_score, self.course.rating_recommend_count), (1, 8.0, 1))
        self.assertEqual(CourseVote.objects.get(user=self.voter, course=self.course).value, CourseVote.Value.RECOMMEND)
        self.assertEqual(vote["user_vote"], CourseVote.Value.RECOMMEND)
        self.assertEqual((self.course.title, self.course.terms, self.course.curriculum),
                         ("Historical course", [{"year": 2024, "semester": "spring"}], [{"id": "preserved"}]))
        self.assertEqual(list(self.course.teachers.values_list("pk", flat=True)), [self.teacher.pk])
        return result

    def test_actual_review_vote_and_aggregate_services_survive_teacher_sync(self):
        plan = build_teacher_plan(self.source_input)
        self.perform_with_concurrent_web_writes(lambda: synchronize_teachers(self.source_input, reviewed_plan=plan),
            "teachers.services.teacher_sync.record_change", teacher_sync.record_change)
        self.assertEqual(self.teacher.title, "Updated title")

    def test_actual_review_vote_and_aggregate_services_survive_teacher_compensation(self):
        result = synchronize_teachers(self.source_input, reviewed_plan=build_teacher_plan(self.source_input))
        reviewed = compensation_plan(result["run_id"])
        self.perform_with_concurrent_web_writes(lambda: apply_compensation(result["run_id"], reviewed),
            "core.catalog_sync.record_change", catalog_sync.record_change)
        self.assertEqual(self.teacher.title, "Original title")
