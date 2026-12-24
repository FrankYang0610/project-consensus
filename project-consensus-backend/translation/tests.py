from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
import httpx
from openai import APITimeoutError
from rest_framework.test import APIClient

from accounts.models import Profile
from courses.models import Course, CourseReview, CourseReviewReply
from forum.models import ForumPost, ForumPostComment
from .services import Translator
from .throttles import TranslationUserThrottle


class TranslationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user = get_user_model().objects.create(username="reader")
        cls.profile = Profile.objects.create(user=user, nickname="reader")
        post = ForumPost.objects.create(author=user, title="heading", content="post")
        comment = ForumPostComment.objects.create(post=post, author=user, content="comment")
        course = Course.objects.create(subject_code="TEST", title="test", term_year=2025, term_semester="fall")
        review = CourseReview.objects.create(course=course, author=user, content="review", only_text=True)
        reply = CourseReviewReply.objects.create(review=review, author=user, content="reply")
        cls.urls = [
            f"/api/{route}/{obj.pk}/translate/" for route, obj in (
                ("forum/posts", post), ("forum/comments", comment), ("reviews", review), ("replies", reply)
            )
        ]

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client = APIClient(enforce_csrf_checks=True)
        self.token = self.client.get("/api/accounts/csrf/").json()["csrfToken"]
        self.provider = Mock()
        self.provider.chat.completions.create.return_value = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='<b style="color:red">translation</b>'))]
        )
        self.enterContext(patch.object(Translator, "_client", self.provider))

    def request(self, url, language="en"):
        return self.client.post(url, {"target_language": language}, format="json", HTTP_X_CSRFTOKEN=self.token)

    def test_public_translation_uses_csrf_and_sanitizes_even_cache_hits(self):
        for url in self.urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, {"target_language": "en"}).status_code, 403)
                self.assertEqual(self.request(url, ["en"]).status_code, 400)
                response = self.request(url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()["content"], "<b>translation</b>")
                self.assertEqual(self.request(url).json(), response.json())
        self.assertEqual(self.provider.chat.completions.create.call_count, 5)

    def test_hidden_objects_never_reach_provider(self):
        Profile.objects.filter(pk=self.profile.pk).update(show_forum_posts_publicly=False, show_course_reviews_publicly=False)
        for url in self.urls:
            self.assertEqual(self.request(url).status_code, 404)
        self.provider.chat.completions.create.assert_not_called()

    @override_settings(TRANSLATION_MAX_CHARS=2)
    def test_reject_oversized_source_without_calling_provider(self):
        self.assertEqual(self.request(self.urls[0]).status_code, 413)
        self.provider.chat.completions.create.assert_not_called()

    def test_quota_is_shared_between_endpoints(self):
        with patch.dict(TranslationUserThrottle.THROTTLE_RATES, {"translation": "1/minute"}):
            self.assertEqual(self.request(self.urls[1]).status_code, 200)
            self.assertEqual(self.request(self.urls[2]).status_code, 429)

    def test_provider_errors_are_redacted_and_not_cached(self):
        client = self.provider.chat.completions.create
        client.side_effect = APITimeoutError(request=httpx.Request("POST", "https://provider.invalid/private"))
        with self.assertLogs("translation.services", level="WARNING") as logs:
            self.assertEqual(self.request(self.urls[1]).status_code, 502)
        self.assertNotIn("private", str(logs.output))
        client.side_effect = None
        client.return_value = SimpleNamespace(choices=[])
        self.assertEqual(self.request(self.urls[1]).status_code, 502)
        self.assertEqual(client.call_count, 2)

    @override_settings(TRANSLATION_API_KEY="")
    def test_no_key_means_no_request(self):
        with patch.object(Translator, "_client", None), patch("translation.services.OpenAI") as client:
            self.assertEqual(self.request(self.urls[1]).status_code, 502)
            client.assert_not_called()
