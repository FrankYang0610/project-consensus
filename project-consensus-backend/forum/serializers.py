"""Forum API fields and authenticated writes."""
from html import unescape

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils.html import strip_tags
from rest_framework import serializers

from accounts.presentation import public_author
from accounts.services import increment_forum_post_comments_count, increment_forum_posts_count
from accounts.services.privacy_service import visible_comments, visible_posts
from .models import ForumPost, ForumPostComment
from .security.html import sanitize_forum_html
from .services.forum_miscellaneous import cleanup_removed_images_for_post, mark_post_edited_if_fields_changed
from .services.forum_notification import emit_notifications_for_new_comment
from .utils import generate_anonymous_id


class ForumContentSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(read_only=True)
    author = serializers.SerializerMethodField()
    likesCount = serializers.IntegerField(source="likes_count", read_only=True)
    isLiked = serializers.SerializerMethodField()
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    isAnonymous = serializers.BooleanField(source="is_anonymous", required=False)

    def validate_content(self, value):
        html = sanitize_forum_html(value)
        if "<img " not in html and not unescape(strip_tags(html)).strip():
            raise serializers.ValidationError("Enter text or an image.")
        return html

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Older posts and admin edits may predate the current HTML policy.
        data["content"] = sanitize_forum_html(data["content"])
        return data

    def get_author(self, obj):
        if obj.is_anonymous and self.context["request"].user.pk != obj.author_id:
            return {"id": generate_anonymous_id(), "name": "Anonymous", "avatar": None}
        return public_author(obj.author)

    def get_isLiked(self, obj) -> bool:
        if hasattr(obj, "is_liked"):
            return obj.is_liked
        user = self.context["request"].user
        return user.is_authenticated and obj.likes.filter(user=user).exists()


class ForumPostSerializer(ForumContentSerializer):
    commentsCount = serializers.SerializerMethodField()
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    isEdited = serializers.BooleanField(source="is_edited", read_only=True)
    tags = serializers.ListField(child=serializers.CharField(max_length=20), max_length=10, required=False)

    class Meta:
        model = ForumPost
        fields = [
            "id", "title", "content", "author", "createdAt", "updatedAt",
            "tags", "likesCount", "commentsCount", "isLiked", "isAnonymous", "isEdited",
        ]

    def get_commentsCount(self, obj: ForumPost) -> int:
        if hasattr(obj, "comments_count"):
            return obj.comments_count
        # Include the same deleted placeholders as the paginated discussion.
        return obj.comments.filter(visible_comments(self.context["request"].user)).count()

    @transaction.atomic
    def create(self, validated_data):
        user = self.context["request"].user
        post = ForumPost.objects.create(author=user, **validated_data)
        increment_forum_posts_count(user_id=user.pk)
        return post

    @transaction.atomic
    def update(self, instance, validated_data):
        post = get_object_or_404(
            ForumPost.objects.select_for_update(no_key=True), pk=instance.pk, author=self.context["request"].user
        )
        before_html = post.content
        fields = set(validated_data)
        mark_post_edited_if_fields_changed(post=post, incoming_keys=fields)
        for key, value in validated_data.items():
            setattr(post, key, value)
        post.save(update_fields=fields | {"is_edited", "updated_at"})
        if "content" in fields:
            cleanup_removed_images_for_post(before_html=before_html, post_after_update=post)
        return post


class ForumPostCommentSerializer(ForumContentSerializer):
    replyTo = serializers.UUIDField(source="reply_to_id", allow_null=True, required=False)
    postId = serializers.UUIDField(source="post_id")
    isDeleted = serializers.BooleanField(source="is_deleted", read_only=True)
    repliesCount = serializers.IntegerField(source="replies_count", read_only=True)

    class Meta:
        model = ForumPostComment
        fields = [
            "id", "content", "author", "createdAt", "likesCount", "isLiked",
            "isDeleted", "replyTo", "postId", "repliesCount", "isAnonymous",
        ]

    def get_author(self, obj):
        if obj.is_deleted:
            return {"id": "", "name": "", "avatar": None}
        return super().get_author(obj)

    @transaction.atomic
    def create(self, validated_data):
        user = self.context["request"].user
        # Lock in post -> comment order. A parent can't disappear between validation and insert.
        posts = ForumPost.objects.filter(visible_posts(user)).select_for_update(of=("self",), no_key=True)
        try:
            post = posts.get(pk=validated_data.pop("post_id"))
        except ForumPost.DoesNotExist:
            raise serializers.ValidationError({"postId": "invalid post id"}) from None

        target = validated_data.pop("reply_to_id", None)
        parent = None
        if target is not None:
            comments = post.comments.filter(visible_comments(user), is_deleted=False)
            try:
                parent = comments.select_for_update(of=("self",), no_key=True).get(pk=target)
            except ForumPostComment.DoesNotExist:
                raise serializers.ValidationError({"replyTo": "invalid reply target for this post"}) from None

        comment = ForumPostComment.objects.create(author=user, post=post, reply_to=parent, **validated_data)
        increment_forum_post_comments_count(user_id=user.pk)
        emit_notifications_for_new_comment(comment=comment, actor=user)
        comment.replies_count = 0
        return comment
