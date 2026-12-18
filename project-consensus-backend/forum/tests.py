from unittest.mock import patch

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from rest_framework.test import APIClient

from accounts.models import Profile
from .models import ForumPost, ForumPostComment, ForumPostCommentContentBackup


class ForumWriteTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.writer = get_user_model().objects.create(username="writer")
        cls.reader = get_user_model().objects.create(username="reader")
        Profile.objects.create(user=cls.writer, nickname="Writer", forum_posts_count=1)
        Profile.objects.create(user=cls.reader, nickname="Reader", forum_posts_count=1)
        cls.post = ForumPost.objects.create(author=cls.writer, title="First post", content="Welcome")
        cls.other = ForumPost.objects.create(author=cls.reader, title="Other post", content="Another post")
        cls.detail = f"/api/forum/posts/{cls.post.pk}/"

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(self.reader)

    def comment(self, **fields):
        data = {"postId": str(self.post.pk), "content": "This is a comment"}
        return self.client.post("/api/forum/comments/", data | fields, format="json")

    def test_comment_target_must_be_live_in_the_requested_post(self):
        parent = self.comment()
        self.assertEqual(parent.status_code, 201, parent.content)
        self.assertEqual(parent.json()["repliesCount"], 0)
        target = parent.json()["id"]
        self.assertEqual(self.comment(replyTo=target, postId=str(self.other.pk)).status_code, 400)
        self.assertEqual(self.comment(replyTo=target).status_code, 201)
        url = f"/api/forum/comments/{target}/"
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.assertEqual(self.comment(replyTo=target).status_code, 400)
        self.assertEqual(self.client.get(url).json()["author"]["id"], "")
        self.reader.profile.refresh_from_db()
        self.assertEqual(self.reader.profile.forum_post_comments_count, 1)
        self.client.force_authenticate(self.writer)
        self.assertEqual(self.client.delete(self.detail).status_code, 204)
        self.reader.profile.refresh_from_db()
        self.assertEqual(self.reader.profile.forum_post_comments_count, 0)
        self.writer.profile.refresh_from_db()
        self.assertEqual(self.writer.profile.forum_posts_count, 0)

    def test_edit_counts_respect_visibility_and_can_never_reassign_author(self):
        self.assertEqual(self.comment().status_code, 201)
        self.reader.profile.show_forum_post_comments_publicly = False
        self.reader.profile.save(update_fields=["show_forum_post_comments_publicly"])
        self.client.force_authenticate(self.writer)
        data = {"author": self.reader.pk, "content": "<p>Updated</p>", "likesCount": 42}
        response = self.client.patch(self.detail, data, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["commentsCount"], 0)
        self.assertEqual(self.client.get(self.detail).json()["commentsCount"], 0)
        self.post.refresh_from_db()
        self.assertEqual(self.post.author_id, self.writer.pk)
        self.assertEqual(self.post.likes_count, 0)

    def test_bad_tags_and_empty_rich_text_do_not_create_posts(self):
        data = {"title": "A valid title", "content": "This post has text"}
        for tags in [{"key": "foo"}, ["x" * 21], [["nested"]], ["t"] * 11]:
            response = self.client.post("/api/forum/posts/", data | {"tags": tags}, format="json")
            self.assertEqual(response.status_code, 400, response.content)
        self.assertEqual(self.comment(content="<p>&nbsp;</p>").status_code, 400)
        self.assertEqual(ForumPost.objects.count(), 2)
        self.assertEqual(self.client.post("/api/forum/posts/", data | {"tags": ["campus"]}, format="json").status_code, 201)

    def test_comment_moderation_updates_only_affected_users_and_restores_once(self):
        self.comment(content="first")
        self.comment(content="second")
        removed = self.comment(content="removed").json()
        self.client.delete(f"/api/forum/comments/{removed['id']}/")
        self.client.force_authenticate(self.writer)
        self.comment(content="writer")

        moderator = admin.site.get_model_admin(ForumPostComment)
        request = RequestFactory().post("/admin/")
        request.user = self.writer
        queryset = ForumPostComment.objects.all()
        with patch.object(moderator, "message_user"):
            for _ in range(2):
                moderator.soft_delete_comments(request, queryset)
                self.assertEqual(ForumPostCommentContentBackup.objects.count(), 3)
                self.assertEqual(list(Profile.objects.order_by("user_id").values_list(
                    "forum_post_comments_count", flat=True)), [0, 0])
            for _ in range(2):
                moderator.restore_comments(request, queryset)
                self.assertFalse(ForumPostCommentContentBackup.objects.exists())
                self.assertEqual(list(Profile.objects.order_by("user_id").values_list(
                    "forum_post_comments_count", flat=True)), [1, 2])
                self.assertEqual(set(queryset.filter(is_deleted=False).values_list("content", flat=True)),
                                 {"first", "second", "writer"})

    def test_backup_and_content_rollback_together(self):
        self.comment()
        request = RequestFactory().post("/admin/")
        request.user = self.writer
        moderator = admin.site.get_model_admin(ForumPostComment)
        with patch("forum.admin.decrement_forum_post_comments_count", side_effect=RuntimeError("count failed")):
            with self.assertRaisesRegex(RuntimeError, "count failed"):
                moderator.soft_delete_comments(request, ForumPostComment.objects.all())
        self.assertFalse(ForumPostComment.objects.get().is_deleted)
        self.assertFalse(ForumPostCommentContentBackup.objects.exists())
