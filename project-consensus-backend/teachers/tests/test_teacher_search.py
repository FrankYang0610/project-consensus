"""Directory search regression and public pagination contracts on PostgreSQL."""
from uuid import UUID
from urllib.parse import parse_qs, urlsplit
import sys
from unittest.mock import patch

from django.test import TestCase
from rest_framework.test import APIRequestFactory

from teachers.models import Teacher
from teachers.services import teachers_splink_search as search_service
from teachers.services.teachers_splink_search import search_teachers_with_splink
from teachers.views import TeacherViewSet


class TeacherDirectorySearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.target = Teacher.objects.create(name="Prof. Xiao-lin DEMO", department="Graduate School",
                                            email="old@example.org", tags=["Machine learning"])
        cls.ada = Teacher.objects.create(name="Dr Ada Lovelace", department="Applied Mathematics",
                                         tags=["Analytical engines", "Machine learning"])
        cls.prefix = Teacher.objects.create(name="Adaline Lovelace", department="Computing")
        cls.alice = Teacher.objects.create(name="Alice Lovelace", department="Computing")
        cls.abraham = Teacher.objects.create(name="Abraham Bower", department="Languages")
        cls.chinese = Teacher.objects.create(name="陳大文", department="Languages")
        cls.noise = Teacher.objects.create(name="Other Person", department="Unrelated Unit", tags=["Ada"])

    def ids(self, query, **kwargs):
        return [teacher.id for teacher in search_teachers_with_splink(query, **kwargs).teachers]

    def test_hyphen_joining_and_word_order_find_same_teacher_first(self):
        for query in ("Xiaolin DEMO", "DEMO Xiaolin", "DEMO Xiao lin", "Xiao-lin Demo", "Prof. Xiao lin DEMO"):
            with self.subTest(query=query):
                self.assertEqual(self.ids(query)[0], self.target.pk)

    def test_single_typo_and_adjacent_transposition_are_supported(self):
        for query in ("Xiaolni Demo", "Xialin Demo", "Xiaolinn Demo", "Xiaolun Demo"):
            with self.subTest(query=query):
                self.assertIn(self.target.pk, self.ids(query))

    def test_two_independent_spelling_edits_do_not_match(self):
        self.assertIn(self.alice.pk, self.ids("Ailce Lovelace"))
        self.assertIn(self.alice.pk, self.ids("Alice Lovelcae"))
        self.assertNotIn(self.alice.pk, self.ids("Ailce Lovelcae"))

    def test_full_name_ranks_before_prefix_name(self):
        self.assertEqual(self.ids("Ada Lovelace"), [self.ada.pk, self.prefix.pk])

    def test_all_query_words_must_match_one_field(self):
        self.assertEqual(self.ids("Ada unrelatedzzzz"), [])
        self.assertEqual(self.ids("Analytical learning"), [])

    def test_repeated_query_word_cannot_reuse_one_name_word(self):
        self.assertNotIn(self.ada.pk, self.ids("Ada Ada Lovelace"))

    def test_department_and_tag_search_remain_available(self):
        self.assertEqual(self.ids("Applied Mathematics"), [self.ada.pk])
        self.assertEqual(set(self.ids("Machine learning")), {self.target.pk, self.ada.pk})

    def test_prefixes_are_supported_but_single_latin_letter_is_not_a_wildcard(self):
        self.assertIn(self.target.pk, self.ids("Xiaol De"))
        self.assertNotIn(self.ada.pk, self.ids("A"))
        self.assertNotIn(self.abraham.pk, self.ids("A B"))

    def test_unicode_names_and_width_normalization(self):
        self.assertEqual(self.ids("陳"), [self.chinese.pk])
        self.assertEqual(self.ids("Ａｄａ Ｌｏｖｅｌａｃｅ")[0], self.ada.pk)

    def test_empty_title_punctuation_and_overlong_queries_do_no_sql(self):
        for query in ("", "   ", "Dr. Prof.", "---?!", "x" * 257, " ".join(["word"] * 13)):
            with self.subTest(query=query), self.assertNumQueries(0):
                self.assertEqual(self.ids(query), [])

    def test_nonexistent_query_has_no_weak_candidates(self):
        self.assertEqual(self.ids("Qzxvplm Unrelatedzzzz"), [])

    def test_repeated_tokens_obey_matching_work_budget(self):
        visits = 0
        original_profiler = sys.getprofile()

        def count_states(frame, event, arg):
            nonlocal visits
            if event == "call" and frame.f_code.co_name == "visit" and frame.f_code.co_filename == search_service.__file__:
                visits += 1

        try:
            with patch.object(search_service, "_MAX_MATCH_STATES", 32):
                sys.setprofile(count_states)
                result = search_service._match_tokens(("zzzz",) * 12, ("zzzz",) * 13, typo=True)
                sys.setprofile(original_profiler)
                self.assertLessEqual(visits, 32)
                self.assertEqual(result, search_service._match_tokens(("zzzz",) * 12, ("zzzz",) * 13, typo=True))
        finally:
            sys.setprofile(original_profiler)

    def test_full_instances_are_loaded_without_serializer_n_plus_one(self):
        with self.assertNumQueries(2):
            result = search_teachers_with_splink("Xiaolin Demo")
            for teacher in result.teachers:
                self.assertEqual(teacher.email, "old@example.org")
                self.assertEqual(teacher.rating_reviews_count, 0)
                self.assertEqual(teacher.profile_url, "")

    def test_search_does_not_modify_any_teacher_field(self):
        before = list(Teacher.objects.order_by("pk").values())
        for query in ("Xiaolin DEMO", "Machine learning", "Qzxvplm Unrelatedzzzz"):
            self.ids(query)
        self.assertEqual(list(Teacher.objects.order_by("pk").values()), before)

    def test_bad_json_tag_shape_is_not_used_as_search_text(self):
        Teacher.objects.filter(pk=self.noise.pk).update(tags={"secret": "dictionary-only-marker"})
        self.assertEqual(self.ids("dictionary-only-marker"), [])

    def test_http_response_retains_count_and_pagination_contract(self):
        for i in range(23):
            Teacher.objects.create(id=UUID(int=i + 100), name="Pagination Example", department="Test")
        view = TeacherViewSet.as_view({"get": "search_splink"})
        factory = APIRequestFactory()
        pages = []
        for page in (1, 2, 3):
            response = view(factory.get("/api/teachers/search-splink/", {
                "q": "Pagination Example", "page_size": 10, "page": page,
            }))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(set(response.data), {"count", "next", "previous", "results"})
            self.assertEqual(response.data["count"], 11 if page == 1 else 21 if page == 2 else 23)
            self.assertEqual(bool(response.data["next"]), page < 3)
            self.assertEqual(bool(response.data["previous"]), page > 1)
            pages.extend(row["id"] for row in response.data["results"])
        whole = self.ids("Pagination Example", page_size=30)
        self.assertEqual(pages, [str(pk) for pk in whole])
        self.assertEqual(len(set(pages)), 23)
        self.assertEqual(self.ids("Pagination Example", page=4, page_size=10), [])
        self.assertEqual(self.ids("Pagination Example", page_size=30), whole)

    def test_http_missing_query_is_still_bad_request(self):
        view = TeacherViewSet.as_view({"get": "search_splink"})
        self.assertEqual(view(APIRequestFactory().get("/api/teachers/search-splink/")).status_code, 400)

    def test_explicit_ordering_applies_to_all_candidates_before_pagination(self):
        rows = [Teacher.objects.create(name=f"Ordered Example {i:02d}", department="Test",
                                       rating_reviews_count=i) for i in range(23)]
        view = TeacherViewSet.as_view({"get": "search_splink"})
        ids = []
        for page in (1, 2, 3):
            response = view(APIRequestFactory().get("/api/teachers/search-splink/", {
                "q": "Ordered Example", "ordering": "-rating_reviews_count", "page_size": 10, "page": page,
            }))
            self.assertEqual(response.status_code, 200)
            ids.extend(row["id"] for row in response.data["results"])
            for link in (response.data["next"], response.data["previous"]):
                if link:
                    self.assertEqual(parse_qs(urlsplit(link).query)["ordering"], ["-rating_reviews_count"])
        self.assertEqual(ids, [str(row.pk) for row in reversed(rows)])

    def test_all_supported_sort_fields_match_sql_with_uuid_tie_breaker(self):
        rows = [Teacher.objects.create(name=f"Sorting Example {i % 2}", department=f"Unit {i % 3}",
                                       rating_reviews_count=i % 3, rating_overall=i % 5) for i in range(12)]
        view = TeacherViewSet.as_view({"get": "search_splink"})
        for ordering in ("name", "department", "-rating_overall", "-rating_reviews_count", "-updated_at", "department,-name"):
            with self.subTest(ordering=ordering):
                expected = list(Teacher.objects.filter(pk__in=[row.pk for row in rows])
                                .order_by(*ordering.split(","), "id").values_list("id", flat=True))
                got = []
                for page in (1, 2, 3):
                    response = view(APIRequestFactory().get("/api/teachers/search-splink/", {
                        "q": "Sorting Example", "ordering": ordering, "page_size": 5, "page": page,
                    }))
                    got.extend(row["id"] for row in response.data["results"])
                self.assertEqual(got, [str(pk) for pk in expected])

    def test_invalid_ordering_cannot_expose_private_fields_and_keeps_relevance(self):
        view = TeacherViewSet.as_view({"get": "search_splink"})
        response = view(APIRequestFactory().get("/api/teachers/search-splink/", {
            "q": "Ada Lovelace", "ordering": "email,not_a_field",
        }))
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.data["results"]],
                         [str(pk) for pk in self.ids("Ada Lovelace")])

    def test_explicit_sort_still_loads_complete_models_in_two_queries(self):
        with self.assertNumQueries(2):
            result = search_teachers_with_splink("Xiaolin Demo", ordering=["name"])
            self.assertEqual(result.teachers[0].email, "old@example.org")
