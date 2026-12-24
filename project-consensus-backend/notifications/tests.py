"""Cross-app delivery contracts for changes to the same post or review."""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.db import close_old_connections, connection, connections
from django.test import TestCase, TransactionTestCase, override_settings
from redis.exceptions import ConnectionError as RedisUnavailable
from rest_framework.test import APIClient

from accounts.models import Profile
from courses.models import Course, CourseReview, CourseReviewReply
from courses.services.course_review_like import toggle_course_review_like
from courses.services.course_review_reply_create import create_course_review_reply
from courses.services.course_review_reply_like import toggle_course_review_reply_like
from forum.models import ForumPost, ForumPostComment
from forum.services.forum_like import toggle_forum_comment_like, toggle_forum_post_like

from .models import Notification
from .views import stream_unread

User = get_user_model()


def make_review(author):
    course = Course.objects.create(subject_code="LAB", title="Class", term_year=2025, term_semester="fall")
    return CourseReview.objects.create(course=course, author=author, only_text=True, content="Review")


class NotificationTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create(username="owner")
        self.reader = User.objects.create(username="reader")
        Profile.objects.create(user=self.owner, nickname="Owner")
        Profile.objects.create(user=self.reader, nickname="Reader")
        self.post = ForumPost.objects.create(author=self.owner, title="Title", content="Body")
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def test_read_requires_valid_identifier(self):
        for body in ([], {}, {"id": -1}, {"id": 2**63}, {"id": "text"}):
            response = self.client.post("/api/notifications/mark_read/", body, format="json")
            self.assertEqual(response.status_code, 400)

    def test_old_non_uuid_target_does_not_break_other_notices(self):
        Notification.objects.create(
            type=Notification.Type.FORUM_POST_COMMENTED, recipient=self.owner,
            target_id="legacy", actor=self.reader, content_preview="Old preview",
        )
        toggle_forum_post_like(user=self.reader, post=self.post)
        current, old = self.client.get("/api/notifications/").json()["results"]
        self.assertEqual(current["actor"]["name"], "Reader")
        self.assertIsNone(old["actor"])
        self.assertEqual(old["contentPreview"], "")

    def test_deleted_or_hidden_parent_is_not_revealed_by_like_metadata(self):
        comment = ForumPostComment.objects.create(post=self.post, author=self.reader, content="Comment")
        toggle_forum_comment_like(user=self.owner, comment=comment)
        self.client.force_authenticate(self.reader)
        self.assertContains(self.client.get("/api/notifications/"), "Title")
        Profile.objects.filter(user=self.owner).update(show_forum_posts_publicly=False)
        result = self.client.get("/api/notifications/").json()["results"][0]
        self.assertIsNone(result["forumPostTitle"])
        self.assertIsNone(result["forumPostId"])
        self.assertEqual(result["referencedContentPreview"], "")

    def test_reply_and_counts_rollback_if_notification_cannot_be_stored(self):
        review = make_review(self.owner)
        with patch("courses.services.course_notification.emit", side_effect=RuntimeError("storage error")):
            with self.assertRaisesRegex(RuntimeError, "storage error"):
                create_course_review_reply(self.reader, review.pk, {"content": "Hello"})
        review.refresh_from_db()
        self.assertEqual(review.replies_count, 0)
        self.assertFalse(review.replies.exists())
        self.assertFalse(Notification.objects.exists())

    @override_settings(NOTIFICATIONS_SSE_ENABLED=True)
    def test_live_update_runs_after_commit_and_redis_failure_keeps_inbox(self):
        with patch("notifications.signals.publish", side_effect=RedisUnavailable) as publish:
            with self.assertLogs("notifications.signals", level="WARNING"):
                with self.captureOnCommitCallbacks(execute=True):
                    toggle_forum_post_like(user=self.reader, post=self.post)
                    publish.assert_not_called()
            publish.assert_called_once_with(str(self.owner.pk), {"type": "notification", "unreadCount": 1})
        self.assertEqual(self.client.get("/api/notifications/unread_count/").json(), {"count": 1, "sseEnabled": False})

    @override_settings(NOTIFICATIONS_SSE_ENABLED=True)
    def test_mark_read_publishes_only_committed_changes_to_the_recipient(self):
        for recipient in (self.owner, self.reader):
            Notification.objects.create(recipient=recipient, type=Notification.Type.FORUM_POST_LIKED)
        theirs = Notification.objects.get(recipient=self.reader)
        with patch("notifications.signals.publish") as publish:
            with self.captureOnCommitCallbacks(execute=True):
                self.client.post("/api/notifications/mark_read/", {"id": theirs.pk}, format="json")
                self.client.post("/api/notifications/mark_all_read/", {}, format="json")
                self.client.post("/api/notifications/mark_all_read/", {}, format="json")
                publish.assert_not_called()
            publish.assert_called_once_with(str(self.owner.pk), {"type": "notification", "unreadCount": 0})
        theirs.refresh_from_db()
        self.assertFalse(theirs.is_read)

    @override_settings(NOTIFICATIONS_SSE_ENABLED=True)
    def test_async_stream_unavailable_on_wsgi(self):
        status = self.client.get("/api/notifications/sse_status/")
        self.assertEqual(status.json(), {"sseEnabled": False})
        self.assertEqual(self.client.get("/api/notifications/stream/").status_code, 503)

    @override_settings(NOTIFICATIONS_SSE_ENABLED=True)
    async def test_async_stream_is_get_only_and_requires_an_authenticated_session(self):
        status = await self.async_client.get("/api/notifications/sse_status/")
        self.assertEqual(status.json(), {"sseEnabled": True})
        url = "/api/notifications/stream/"
        self.assertEqual((await self.async_client.get(url)).status_code, 401)
        await self.async_client.aforce_login(self.owner)
        self.assertTrue((await self.async_client.get("/api/notifications/unread_count/")).json()["sseEnabled"])
        self.assertEqual((await self.async_client.post(url)).status_code, 405)
        self.assertEqual((await self.async_client.get(url, headers={"Last-Event-ID": "invalid"})).status_code, 400)
        response = await self.async_client.get(url)
        self.assertTrue(response.is_async)
        self.assertIn("no-store", response["Cache-Control"])
        self.assertEqual(response["Content-Type"], "text/event-stream")


@skipUnless(connection.vendor == "postgresql", "PostgreSQL row locks")
class ConcurrentInteractionTests(TransactionTestCase):
    def setUp(self):
        self.author = User.objects.create(username="author")
        self.reader = User.objects.create(username="reader")
        self.review = make_review(self.author)

    @staticmethod
    def together(action):
        barrier = Barrier(2, timeout=5)

        def run():
            close_old_connections()
            try:
                barrier.wait()
                return action()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run) for _ in range(2)]
            return [future.result(timeout=10) for future in futures]

    def test_two_toggles_restore_each_target_and_emit_one_like(self):
        post = ForumPost.objects.create(author=self.author, title="Title", content="Body")
        comment = ForumPostComment.objects.create(post=post, author=self.author, content="Comment")
        reply = CourseReviewReply.objects.create(review=self.review, author=self.author, content="Reply")
        for target, toggle in (
            (post, partial(toggle_forum_post_like, post=post)),
            (comment, partial(toggle_forum_comment_like, comment=comment)),
            (self.review, partial(toggle_course_review_like, review=self.review)),
            (reply, partial(toggle_course_review_reply_like, reply=reply)),
        ):
            with self.subTest(model=type(target).__name__):
                results = self.together(partial(toggle, user=self.reader))
                self.assertCountEqual(results, [True, False])
                target.refresh_from_db()
                self.assertEqual(target.likes_count, 0)
                self.assertFalse(target.likes.exists())
                self.assertEqual(Notification.objects.filter(target_id=str(target.pk)).count(), 1)

    def test_two_concurrent_replies_are_both_counted(self):
        def reply():
            return create_course_review_reply(self.reader, self.review.pk, {"content": "Hello"})

        self.together(reply)
        self.review.refresh_from_db()
        self.assertEqual(self.review.replies_count, 2)
        self.assertEqual(self.review.replies.count(), 2)
        self.assertEqual(Notification.objects.count(), 2)



class NotificationSessionTests(TransactionTestCase):
    def setUp(self):
        self.recipient = User.objects.create_user(username="recipient")
        Profile.objects.create(user=self.recipient, nickname="Recipient")
        self.client.force_login(self.recipient)
        self.session_key = self.client.session.session_key
        self.current_count = partial(async_to_sync(stream_unread), self.recipient, self.session_key)

    def test_logout_closes_stream_instead_of_returning_another_count(self):
        self.assertEqual(self.current_count(), 0)
        for flags in [{}, {"is_read": True}, {"is_deleted": True}]:
            Notification.objects.create(recipient=self.recipient, type=Notification.Type.FORUM_POST_LIKED, **flags)
        self.assertEqual(self.current_count(), 1)
        self.client.logout()
        self.assertIsNone(self.current_count())

    def test_existing_stream_observes_account_suspension_and_password_reset(self):
        profile = Profile.objects.filter(user=self.recipient)
        profile.update(is_account_active=False)
        self.assertIsNone(self.current_count())
        profile.update(is_account_active=True)
        self.assertEqual(self.current_count(), 0)
        other_request = User.objects.get(pk=self.recipient.pk)
        other_request.set_unusable_password()
        other_request.save(update_fields=["password"])
        self.assertIsNone(self.current_count())
