from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from courses.models import Course, CourseReview, CourseVote
from courses.services import toggle_course_vote


def create_course(level="1"):
    return Course.objects.create(
        subject_code="EXAMPLE", title="Test", department="Sci", level=level,
        term_year=2025, term_semester="fall",
    )


class CourseInteractionTests(TestCase):
    def setUp(self):
        self.course = create_course()
        self.client = APIClient()

    def test_other_level_matches_the_department_summary_and_filters(self):
        other = create_course("0")
        create_course("5")
        response = self.client.get("/api/courses/department-levels/", {"department": "Sci"})
        self.assertEqual(response.json()["levels"][-1], {"level": "Other", "count": 1})
        response = self.client.get("/api/courses/", {"departments": "Sci", "level": "Other"})
        self.assertEqual([c["courseId"] for c in response.json()["results"]], [str(other.pk)])
        response = self.client.get("/api/courses/", {"level": "01,Other"})
        self.assertEqual(response.json()["count"], 2)
        self.assertEqual(self.client.get("/api/courses/", {"teacherId": "invalid"}).status_code, 400)

    def test_ratings_use_rated_reviews_and_original_choice_scales(self):
        for i, rating in enumerate([7, 8, None]):
            CourseReview.objects.create(
                course=self.course, author=get_user_model().objects.create(username=f"r{i}"),
                overall_rating=rating or 0, only_text=rating is None,
                attr_gain=["decent", "high", "low"][i], attr_difficulty=["veryEasy", "medium", "hard"][i],
                attr_grading=["strict", "killer", "lenient"][i],
                attr_workload=["moderate", "heavy", "light"][i],
            )
        with self.assertNumQueries(3):
            self.course.recompute_aggregates()
        self.course.refresh_from_db()
        self.assertEqual((self.course.rating_score, self.course.rating_reviews_count), (7.5, 3))
        self.assertEqual((self.course.attr_gain, self.course.attr_difficulty), ("decent", "easy"))
        self.assertEqual((self.course.attr_grading, self.course.attr_workload), ("killer", "moderate"))
        self.course.reviews.filter(only_text=False).delete()
        self.course.recompute_aggregates()
        self.course.refresh_from_db()
        self.assertEqual((self.course.rating_score, self.course.rating_reviews_count), (0, 1))
        self.assertIsNone(self.course.attr_gain)

    def test_vote_switch_and_retract(self):
        self.client.force_authenticate(user=get_user_model().objects.create(username="voter"))
        for value, expected in [("recommend", (1, 0)), ("notRecommend", (0, 1)), ("notRecommend", (0, 0))]:
            response = self.client.post(f"/api/courses/{self.course.pk}/vote/", {"voteType": value}, format="json")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["rating"], dict(zip(["recommendCount", "notRecommendCount"], expected, strict=True)))
        self.assertFalse(CourseVote.objects.exists())


@skipUnless(connection.vendor == "postgresql", "Requires independent PostgreSQL connections")
class ConcurrentVoteTests(TransactionTestCase):
    def test_simultaneous_first_votes_serialize_as_two_toggles(self):
        course = create_course()
        voter = get_user_model().objects.create(username="voter")
        barrier = Barrier(2, timeout=5)

        def vote():
            close_old_connections()
            try:
                barrier.wait()
                return toggle_course_vote(user=voter, course=course, vote_type="recommend")["recommend_count"]
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(vote) for _ in range(2)]
            self.assertEqual(sorted(f.result(timeout=10) for f in results), [0, 1])
        course.refresh_from_db()
        self.assertEqual(course.rating_recommend_count, 0)
        self.assertFalse(CourseVote.objects.exists())
