from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase

from courses.models import Course, CourseReview
from courses.services.course_aggregates import recompute_teacher_aggregates
from teachers.models import Teacher
from wiki.models import WikiPage

from .services import perform_global_search, search_teachers
from .utils import validate_and_sanitize_search_query


class SearchTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def test_search_uses_plain_text_without_entity_conversion(self):
        self.assertEqual(validate_and_sanitize_search_query("  R&D  Lab "), "R&D Lab")
        teacher = Teacher.objects.create(name="R&D Lab")
        result = perform_global_search("R&D Lab", {"teacher"})["results"][0]
        self.assertEqual(result["id"], str(teacher.pk))
        self.assertEqual(result["title"], "R&D Lab")

    def test_search_opens_the_language_that_matched_even_when_slugs_are_shared(self):
        author = get_user_model().objects.create(username="editor")
        for language in ("en", "zh-HK"):
            WikiPage.objects.create(
                slug="campus", language=language, author=author,
                title="Campus", content="Locations", status="published",
            )
        rows = self.client.get("/api/search/", {"q": "Campus", "types": "wiki"}).json()["results"]
        self.assertCountEqual([row["url"] for row in rows], [
            "/wiki/campus?language=en", "/wiki/campus?language=zh-HK",
        ])

    def test_invalid_control_and_oversized_input_are_rejected(self):
        for query in ("term\0code", "<tag>", "x" * 501):
            response = self.client.get("/api/search/", {"q": query})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json()["results"], [])

    def test_cached_teacher_metadata_tracks_changes_without_caching_user_content(self):
        teacher = Teacher.objects.create(name="Moon Light", department="Math")
        def search():
            return perform_global_search("Moon Light", {"teacher"})["results"][0]["metadata"]

        with patch("search.services.search_teachers", wraps=search_teachers) as lookup:
            self.assertEqual(search()["department"], "Math")
            search()
            self.assertEqual(lookup.call_count, 1)
            teacher.department = "Science"
            teacher.save()
            self.assertEqual(search()["department"], "Science")
            self.assertEqual(lookup.call_count, 2)

        course = Course.objects.create(subject_code="CLASS", title="Science", term_year=2025, term_semester="fall")
        course.teachers.add(teacher)
        author = get_user_model().objects.create(username="reviewer")
        CourseReview.objects.create(course=course, author=author, overall_rating=9, only_text=False)
        with self.captureOnCommitCallbacks(execute=True):
            recompute_teacher_aggregates(teacher)
        self.assertEqual(search()["rating"], 9)
        self.assertEqual(search()["reviews_count"], 1)
