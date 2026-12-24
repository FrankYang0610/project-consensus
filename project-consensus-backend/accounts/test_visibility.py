"""Privacy contracts that span profiles, discussion, reviews, search and notifications."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from courses.models import Course, CourseReview, CourseReviewReply
from courses.services.course_notification import emit_notifications_for_new_reply
from forum.models import ForumPost, ForumPostComment
from forum.services.forum_notification import emit_notifications_for_new_comment
from notifications.models import Notification
from wiki.models import WikiPage

from .models import Profile

User = get_user_model()


class VisibilityTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = User.objects.create(username="legacy@example.org")
        cls.profile = Profile.objects.create(user=cls.owner, nickname="ZxCloud")
        cls.other = User.objects.create(username="reader")
        Profile.objects.create(user=cls.other, nickname="Reader")
        cls.post = ForumPost.objects.create(author=cls.owner, title="Autumn", content="Autumn")
        cls.comment = ForumPostComment.objects.create(post=cls.post, author=cls.owner, content="Autumn")
        cls.course = Course.objects.create(subject_code="TEST", title="Class", term_year=2025, term_semester="fall")
        cls.review = CourseReview.objects.create(
            course=cls.course, author=cls.owner, content="Autumn", only_text=True, term_year=2025, term_semester="fall",
        )
        cls.reply = CourseReviewReply.objects.create(review=cls.review, author=cls.other, content="Reply")
        cls.endpoints = [
            ("forum/posts", cls.post), ("forum/comments", cls.comment),
            ("reviews", cls.review), ("replies", cls.reply),
        ]

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.client = APIClient()

    def hide_activity(self):
        Profile.objects.filter(pk=self.profile.pk).update(
            show_forum_posts_publicly=False, show_forum_post_comments_publicly=False,
            show_course_reviews_publicly=False,
        )

    def test_hidden_activity_has_the_same_policy_for_direct_and_indirect_reads(self):
        self.hide_activity()
        for viewer in (None, self.other):
            self.client.force_authenticate(user=viewer)
            for path, obj in self.endpoints:
                with self.subTest(path=path, viewer=viewer):
                    self.assertEqual(self.client.get(f"/api/{path}/").json()["count"], 0)
                    self.assertEqual(self.client.get(f"/api/{path}/{obj.pk}/").status_code, 404)
            for path in ("posts", "comments", "reviews"):
                response = self.client.get(f"/api/accounts/users/{self.owner.pk}/{path}/")
                self.assertEqual(response.status_code, 403)
            self.assertEqual(self.client.get("/api/forum/posts/", {"author": self.owner.pk}).json()["count"], 0)
            result = self.client.get("/api/search/", {"q": "Autumn", "types": "forum_post,forum_comment,course_review"})
            self.assertEqual(result.json()["results"], [])
            self.assertEqual(self.client.get("/api/replies/find-review/", {"replyId": self.reply.pk}).status_code, 404)
            self.assertEqual(self.client.get("/api/forum/comments/position/", {
                "postId": self.post.pk, "commentId": self.comment.pk,
            }).status_code, 404)

        self.client.force_authenticate(self.owner)
        for path, obj in self.endpoints:
            self.assertEqual(self.client.get(f"/api/{path}/{obj.pk}/").status_code, 200)
        for path in ("posts", "comments", "reviews"):
            self.assertEqual(self.client.get(f"/api/accounts/my-{path}/").json()["count"], 1)

    def test_only_visible_comments_count_toward_the_position(self):
        Profile.objects.filter(pk=self.profile.pk).update(show_forum_post_comments_publicly=False)
        second = ForumPostComment.objects.create(post=self.post, author=self.other, content="Second")
        self.assertEqual(self.client.get(f"/api/forum/posts/{self.post.pk}/").json()["commentsCount"], 1)
        position = self.client.get("/api/forum/comments/position/", {
            "postId": self.post.pk, "commentId": second.pk,
        }).json()
        self.assertEqual((position["index"], position["totalCount"]), (0, 1))

    def test_hidden_parents_do_not_accept_new_replies(self):
        self.hide_activity()
        self.client.force_authenticate(self.other)
        for path, key, parent in (("forum/comments", "postId", self.post), ("replies", "reviewId", self.review)):
            response = self.client.post(f"/api/{path}/", {key: str(parent.pk), "content": "reply"}, format="json")
            self.assertEqual(response.status_code, 400)

    def test_public_content_and_short_search_never_attribute_anonymous_items(self):
        for obj in (self.post, self.comment, self.review):
            obj.is_anonymous = True
            obj.save(update_fields=["is_anonymous"])
        self.assertEqual(self.client.get("/api/forum/posts/", {"author": self.owner.pk}).json()["count"], 0)
        for query in ("zx", "ZxCloud"):
            result = self.client.get("/api/search/", {"q": query, "types": "forum_post,forum_comment,course_review"})
            self.assertEqual(result.json()["results"], [])
        matches = self.client.get("/api/search/", {"q": "Autumn", "types": "forum_post,forum_comment,course_review"})
        self.assertEqual(len(matches.json()["results"]), 3)
        for match in matches.json()["results"]:
            self.assertEqual(match["metadata"]["author"], "Anonymous")
        self.client.force_authenticate(self.owner)
        self.assertEqual(self.client.get("/api/forum/posts/", {"mine": 1}).json()["count"], 1)

    def test_public_profile_excludes_account_metadata_even_when_viewed_by_owner(self):
        self.client.force_authenticate(self.owner)
        profile = self.client.get(f"/api/accounts/users/{self.owner.pk}/").json()
        private = self.client.get("/api/accounts/me/").json()
        for key in ("username", "email", "isAccountActive", "lastProfileUpdatedAt", "daysUntilNextUpdate"):
            self.assertNotIn(key, profile)
            self.assertIn(key, private)
        self.assertEqual(profile["nickname"], private["nickname"])

    def test_public_activity_counts_include_only_visible_attributed_items(self):
        Profile.objects.filter(pk=self.profile.pk).update(
            forum_posts_count=55, forum_post_comments_count=66, course_reviews_count=77,
        )
        profile_url = f"/api/accounts/users/{self.owner.pk}/"

        def verify(post_count, comment_count, review_count):
            with self.assertNumQueries(1):
                stats = self.client.get(profile_url).json()["stats"]
            self.assertEqual(stats["forumPostsCount"], post_count)
            self.assertEqual(stats["forumPostCommentsCount"], comment_count)
            self.assertEqual(stats["courseReviewsCount"], review_count)
            result = self.client.get("/api/search/", {"q": "ZxCloud", "types": "user"})
            metadata = result.json()["results"][0]["metadata"]
            self.assertEqual(metadata["forum_posts_count"], post_count)
            self.assertEqual(metadata["course_reviews_count"], review_count)

        verify(1, 1, 1)
        ForumPost.objects.update(is_anonymous=True)
        CourseReview.objects.update(is_anonymous=True)
        verify(0, 1, 0)
        Profile.objects.filter(pk=self.profile.pk).update(show_forum_posts_publicly=False)
        verify(0, 0, 0)
        self.client.force_authenticate(User.objects.get(pk=self.owner.pk))
        private = self.client.get("/api/accounts/me/").json()
        self.assertEqual(private["stats"]["forumPostsCount"], 55)

    def test_public_display_name_never_falls_back_to_login_email(self):
        self.profile.delete()
        for path, obj in self.endpoints[:3]:
            result = self.client.get(f"/api/{path}/{obj.pk}/")
            self.assertEqual(result.status_code, 200)
            self.assertNotContains(result, self.owner.username)

    def test_wiki_hides_unpublished_translations_and_login_identifier(self):
        page = WikiPage.objects.create(author=self.owner, title="Guide", slug="guide", content="Text", status="published")
        draft = WikiPage.objects.create(author=self.owner, title="Unreleased", slug="new", content="Text",
                                        status="draft", translation_group=page.translation_group, language="en")
        result = self.client.get("/api/wiki/pages/guide/")
        self.assertEqual(result.json()["author_name"], self.profile.nickname)
        self.assertEqual(result.json()["translations"], [])
        self.assertNotContains(result, self.owner.username)
        self.assertEqual(self.client.get(f"/api/wiki/pages/{draft.slug}/").status_code, 404)
        self.other.user_permissions.add(Permission.objects.get(codename="view_wikipage"))
        self.other.is_staff = True
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get("/api/wiki/pages/guide/").json()["translations"][0]["slug"], draft.slug)

    def test_notification_anonymity_including_legacy_rows_and_missing_target(self):
        self.reply.is_anonymous = True
        self.reply.save(update_fields=["is_anonymous"])
        emit_notifications_for_new_reply(reply=self.reply, actor=self.other)
        row = Notification.objects.get()
        self.assertTrue(row.actor_is_anonymous)
        Notification.objects.update(actor_is_anonymous=False)  # Legacy stored event
        self.client.force_authenticate(self.owner)
        result = self.client.get("/api/notifications/").json()["results"][0]
        self.assertEqual(result["actor"]["name"], "Anonymous")
        self.reply.delete()
        result = self.client.get("/api/notifications/").json()["results"][0]
        self.assertIsNone(result["actor"])
        self.assertEqual(result["contentPreview"], "")

    def test_notifications_keep_recipient_scope_and_do_not_reveal_hidden_comments(self):
        comment = ForumPostComment.objects.create(post=self.post, author=self.other, content="Visible")
        emit_notifications_for_new_comment(comment=comment, actor=self.other)
        row = Notification.objects.get()
        self.client.force_authenticate(self.other)
        self.client.post("/api/notifications/mark_read/", {"id": row.pk})
        row.refresh_from_db()
        self.assertFalse(row.is_read)
        self.client.force_authenticate(self.owner)
        Profile.objects.filter(user=self.other).update(show_forum_post_comments_publicly=False)
        self.assertNotContains(self.client.get("/api/notifications/"), "Visible")

    def test_forum_and_notifications_have_constant_query_counts(self):
        for i in range(10):
            post = ForumPost.objects.create(author=self.owner, title=f"Topic {i}", content="Body")
            comment = ForumPostComment.objects.create(post=post, author=self.other, content="Notes")
            emit_notifications_for_new_comment(comment=comment, actor=self.other)
        self.client.force_authenticate(self.owner)
        with self.assertNumQueries(2):
            self.client.get("/api/forum/posts/").json()
        with self.assertNumQueries(3):
            self.client.get("/api/notifications/").json()
