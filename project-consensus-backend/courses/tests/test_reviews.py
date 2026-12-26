from unittest.mock import patch
from uuid import UUID

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from accounts.models import Profile
from courses.models import CourseReview, CourseReviewReply
from .test_interactions import create_course


class ReviewWriteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.course = create_course()
        cls.other_course = create_course()
        cls.author = get_user_model().objects.create(username="author")
        cls.reader = get_user_model().objects.create(username="reader")
        Profile.objects.create(user=cls.author, nickname="Writer")
        cls.url = f"/api/courses/{cls.course.pk}/reviews/"
        cls.term = {"year": 2025, "semester": "fall"}
        cls.text_only = {"content": "Helpful explanations", "onlyText": True, "term": cls.term}
        cls.rated = {
            "onlyText": False, "overallRating": 8,
            "attributes": {"difficulty": "easy", "workload": "heavy", "grading": "killer", "gain": "high"},
        }

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.author)

    def create_review(self, **fields):
        response = self.client.post(self.url, self.text_only | fields, format="json")
        self.assertEqual(response.status_code, 201, response.json())
        self.detail = f"/api/reviews/{response.json()['id']}/"
        return response.json()

    def test_transfer_credits_are_readable_but_not_rateable(self):
        transfer = create_course("0")
        url = f"/api/courses/{transfer.pk}/"
        self.assertEqual(self.client.get(url).json()["level"], "0")
        for endpoint, payload in (
            (url + "reviews/", self.text_only),
            ("/api/reviews/", self.text_only | self.rated | {"courseId": str(transfer.pk)}),
            (url + "vote/", {"voteType": "recommend"}),
        ):
            with self.subTest(endpoint=endpoint):
                response = self.client.post(endpoint, payload, format="json")
                self.assertEqual(response.status_code, 400, response.json())
                self.assertIn("courseId", response.json())
        self.assertFalse(transfer.reviews.exists())
        self.assertFalse(transfer.votes.exists())
        self.create_review(**self.rated)

    def test_review_and_reply_pagination_break_ties_by_id(self):
        def pages(path, field):
            rows = []
            for page in [1, 2]:
                response = self.client.get(path, {"page_size": 1, "page": page, "ordering": field})
                self.assertEqual(response.status_code, 200)
                rows.extend(item["id"] for item in response.json()["results"])
            return rows

        review = CourseReview.objects.create(id=UUID(int=2), author=self.author, course=self.course, only_text=True, content="Note")
        CourseReview.objects.create(id=UUID(int=1), author=self.reader, course=self.course, only_text=True, content="Note")
        for pk in [2, 1]:
            CourseReviewReply.objects.create(
                id=UUID(int=pk), author=self.author, review=review, created_at=review.created_at, content="Reply",
            )
        expected = [str(UUID(int=i)) for i in [1, 2]]
        self.assertEqual(pages("/api/reviews/", "-likes_count"), expected)
        self.assertEqual(pages("/api/replies/", "created_at"), expected)

    def test_term_independent_of_rating_and_course_metadata(self):
        data = self.create_review()
        self.assertEqual(data["term"], self.term)
        self.assertIsNone(data["attributes"])
        self.assertEqual(data["overallRating"], 0)
        patch = self.client.patch(self.detail, self.rated, format="json")
        self.assertEqual(patch.status_code, 200, patch.json())
        self.assertEqual(patch.json()["attributes"], self.rated["attributes"])
        self.assertEqual(patch.json()["term"], self.term)
        new_term = {"year": 2024, "semester": "summer"}
        changed = self.client.patch(
            self.detail, {"attributes": {"gain": "decent"}, "term": new_term}, format="json"
        )
        self.assertEqual(changed.json()["attributes"], self.rated["attributes"] | {"gain": "decent"})
        self.assertEqual(changed.json()["term"], new_term)
        self.client.patch(self.detail, {"onlyText": True}, format="json")
        review = self.client.get(self.detail).json()
        self.assertEqual(review["term"], new_term)
        self.assertIsNone(review["attributes"])
        self.assertEqual(review["overallRating"], 0)
        self.course.refresh_from_db()
        self.assertEqual((self.course.term_year, self.course.term_semester), (2025, "fall"))
        self.assertEqual(self.course.rating_score, 0)

    def test_null_term_clears_both_columns_without_changing_ratings(self):
        self.create_review(**self.rated)
        response = self.client.patch(self.detail, {"term": None}, format="json")
        self.assertEqual(response.status_code, 200, response.json())
        self.assertIsNone(response.json()["term"])
        review = CourseReview.objects.get()
        self.assertEqual((review.term_year, review.term_semester), (None, ""))
        self.assertTrue(review.is_edited)
        self.assertEqual(response.json()["overallRating"], self.rated["overallRating"])
        self.assertEqual(response.json()["attributes"], self.rated["attributes"])
        self.course.refresh_from_db()
        self.assertEqual((self.course.term_year, self.course.term_semester), (2025, "fall"))

    def test_null_scores_do_not_supply_or_erase_a_rating(self):
        empty = {"overallRating": None, "attributes": None}
        created = self.create_review(term=None, **empty)
        self.assertIsNone(created["term"])
        self.assertEqual(created["overallRating"], 0)
        self.assertIsNone(created["attributes"])
        for key in empty:
            with self.subTest(field=key):
                payload = self.rated | {key: None}
                self.assertEqual(self.client.patch(self.detail, payload, format="json").status_code, 400)
        self.assertEqual(self.client.patch(self.detail, self.rated, format="json").status_code, 200)
        before = CourseReview.objects.values().get()
        self.assertEqual(self.client.patch(self.detail, empty, format="json").status_code, 200)
        self.assertEqual(CourseReview.objects.values().get(), before)
        text = self.client.patch(self.detail, {"onlyText": True, **empty}, format="json")
        self.assertEqual(text.status_code, 200, text.json())
        self.assertEqual(text.json()["overallRating"], 0)
        self.assertIsNone(text.json()["attributes"])

    def test_empty_html_cannot_create_or_replace_a_review(self):
        for content in ("<p>   </p>", "<p>&nbsp;<br></p>", '<img src="https://other.invalid/a.jpg" alt="photo">'):
            with self.subTest(content=content):
                response = self.client.post(self.url, self.text_only | {"content": content}, format="json")
                self.assertEqual(response.status_code, 400, response.json())
                self.assertIn("content", response.json())
        self.assertFalse(CourseReview.objects.exists())
        self.create_review()
        before = CourseReview.objects.values().get()
        response = self.client.patch(self.detail, {"content": "<p><br></p>"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(CourseReview.objects.values().get(), before)

    def test_review_preserves_text_entities_and_strips_disallowed_image_sources(self):
        text = "<p>R&amp;D · 2 &lt; 3</p>"
        review = self.create_review(content=text + '<img src="https://other.invalid/photo.jpg">')
        self.assertEqual(review["content"], text + "<img>")
        self.assertEqual(CourseReview.objects.get().content, review["content"])

    @override_settings(ALLOWED_IMAGE_HOSTS=["media.example.org"])
    def test_review_accepts_an_allowed_image_but_replies_require_text(self):
        image = '<img src="https://media.example.org/images/example.png">'
        review = self.create_review(content=image)
        self.assertEqual(review["content"], image)
        for content in (image, "<p> &nbsp; </p>"):
            with self.subTest(content=content):
                payload = {"reviewId": review["id"], "content": content}
                response = self.client.post("/api/replies/", payload, format="json")
                self.assertEqual(response.status_code, 400, response.json())
                self.assertIn("content", response.json())
        self.assertFalse(CourseReviewReply.objects.exists())
        self.assertEqual(CourseReview.objects.get().replies_count, 0)
        payload = {"reviewId": review["id"], "content": f"<p>Helpful{image}</p>"}
        response = self.client.post("/api/replies/", payload, format="json")
        self.assertEqual(response.status_code, 201, response.json())
        self.assertEqual(CourseReviewReply.objects.get().content, "<p>Helpful</p>")

    def test_incomplete_transition_and_malformed_inputs_never_write(self):
        self.create_review()
        before = CourseReview.objects.values().get()
        for payload in [
            {"onlyText": False}, {"onlyText": False, "overallRating": 7},
            self.rated | {"overallRating": "NaN"}, self.rated | {"overallRating": 11},
            self.rated | {"attributes": {"gain": "high"}}, self.rated | {"attributes": ["low"]},
            {"term": {"year": 2024}}, {"term": {"semester": "fall"}},
            {"term": {"year": 2024, "semester": "winter"}}, {"term": {}},
            {"overallRating": 9}, {"attributes": {"gain": "low"}},
            {"courseId": str(self.other_course.pk)},
        ]:
            with self.subTest(input=payload):
                reply = self.client.patch(self.detail, payload, format="json")
                self.assertEqual(reply.status_code, 400, reply.content)
                self.assertEqual(CourseReview.objects.values().get(), before)

    def test_text_edits_skip_course_and_teacher_writes_and_stale_mode_is_rejected(self):
        self.create_review(**self.rated)
        loaded = CourseReview.objects.get()
        from courses.services.course_exceptions import InvalidOperationError
        from courses.services import update_course_review

        with patch("courses.services.course_review_update.recompute_course_aggregates_after_review_change") as recompute:
            data = {"content": "New helpful detail"}
            response = self.client.patch(self.detail, data, format="json")
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response.json()["content"], data["content"])
            recompute.assert_not_called()
        self.client.patch(self.detail, {"onlyText": True}, format="json")
        with self.assertRaises(InvalidOperationError):
            update_course_review(self.author, loaded, {"overall_rating": 7})
        self.assertEqual(CourseReview.objects.get().overall_rating, 0)

    def test_nested_course_and_ownership(self):
        mismatch = self.text_only | {"courseId": str(self.other_course.pk)}
        self.assertEqual(self.client.post(self.url, mismatch, format="json").status_code, 400)
        self.create_review(**self.rated)
        self.assertEqual(self.client.post(self.url, self.text_only, format="json").status_code, 400)
        self.client.force_authenticate(self.reader)
        self.assertEqual(self.client.patch(self.detail, {"content": "Updated"}, format="json").status_code, 403)
        self.assertEqual(self.client.delete(self.detail).status_code, 403)
        self.assertEqual(CourseReview.objects.get().content, self.text_only["content"])

    def test_reply_requires_visible_parent_and_live_target_in_same_review(self):
        review = self.create_review()
        other = CourseReview.objects.create(course=self.other_course, author=self.reader, only_text=True)
        self.client.force_authenticate(self.reader)
        payload = {"reviewId": review["id"], "content": "Good context"}
        created = self.client.post("/api/replies/", payload, format="json")
        self.assertEqual(created.status_code, 201, created.json())
        followup = payload | {"replyTo": created.json()["id"]}
        self.assertEqual(self.client.post("/api/replies/", followup, format="json").status_code, 201)
        wrong = followup | {"reviewId": str(other.pk)}
        self.assertEqual(self.client.post("/api/replies/", wrong, format="json").status_code, 400)
        self.assertEqual(self.client.delete(f"/api/replies/{created.json()['id']}/").status_code, 204)
        self.assertEqual(self.client.post("/api/replies/", followup, format="json").status_code, 400)
        Profile.objects.filter(user=self.author).update(show_course_reviews_publicly=False)
        self.assertEqual(self.client.post("/api/replies/", payload, format="json").status_code, 400)
        self.assertEqual(CourseReviewReply.objects.count(), 2)
