from __future__ import annotations

from html import unescape
from typing import override

from django.utils.html import strip_tags
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from core.utils import extract_image_srcs_from_html

from .models import Course, CourseReview, CourseReviewReply, CourseVote
from .presentation.author import course_author
from .security.html import sanitize_course_review_html, sanitize_course_text_html
from .services import create_course_review, create_course_review_reply, update_course_review
from .services.course_exceptions import AlreadyReviewedError, InvalidOperationError, ServiceError
from .services.course_get_teachers import sort_teachers_by_surname
from .services.course_get_other_teacher_courses import get_other_teacher_courses_for_course
from .validators import validate_curriculum_structure, validate_course_review


class CourseSerializer(serializers.ModelSerializer):
    """
    Serializer aligning with the frontend Course type (camelCase output).
    
    Context keys expected:
        - include_user_vote: bool - Whether to include userVote field
        - include_user_review: bool - Whether to include userHasReview field  
        - include_other_teachers: bool - Whether to include otherTeacherCourses field
        - otherTeacherCoursesByCourseId: dict[UUID, list] - Precomputed other teacher courses by course ID
        - userVoteByCourseId: dict[UUID, str] - User vote state by course ID ('recommend' | 'notRecommend' | None)
        - userHasReviewByCourseId: dict[UUID, bool] - Whether user has review by course ID
    """

    # This serializer is read-only; all exposed fields are also marked read-only.
    courseId = serializers.CharField(source="course_id", read_only=True)
    subjectCode = serializers.CharField(source="subject_code", read_only=True)
    title = serializers.CharField(read_only=True)
    term = serializers.SerializerMethodField()
    terms = serializers.SerializerMethodField()
    rating = serializers.SerializerMethodField()
    attributes = serializers.SerializerMethodField()
    teachers = serializers.SerializerMethodField()
    department = serializers.CharField(read_only=True)
    lastUpdated = serializers.DateTimeField(source="last_updated", read_only=True)
    aiSummary = serializers.CharField(source="ai_summary", required=False, allow_blank=True, read_only=True)
    teachingType = serializers.CharField(source="teaching_type", required=False, allow_blank=True, read_only=True)
    courseCategory = serializers.CharField(source="course_category", required=False, allow_blank=True, read_only=True)
    offeringDepartment = serializers.CharField(source="offering_department", required=False, allow_blank=True, read_only=True)
    level = serializers.CharField(required=False, allow_blank=True, read_only=True)
    credits = serializers.CharField(required=False, allow_blank=True, read_only=True)
    courseHomepageUrl = serializers.URLField(source="course_homepage_url", required=False, allow_blank=True, read_only=True)
    syllabusUrl = serializers.URLField(source="syllabus_url", required=False, allow_blank=True, read_only=True)
    otherTeacherCourses = serializers.SerializerMethodField()
    curriculum = serializers.JSONField(required=False, read_only=True)
    userVote = serializers.SerializerMethodField()  # Per-user vote state (read-only): 'recommend' | 'notRecommend' | None
    userHasReview = serializers.SerializerMethodField()  # Whether current user has posted a review for this course

    class Meta:
        model = Course
        fields = [
            "courseId", "subjectCode", "title", "term", "terms", "rating",
            "attributes", "teachers", "department", "lastUpdated", "aiSummary",
            "teachingType", "courseCategory", "offeringDepartment", "level",
            "credits", "courseHomepageUrl", "syllabusUrl", "curriculum",
            "otherTeacherCourses", "userVote", "userHasReview",
        ]

    def __init__(self, *args, **kwargs):  # type: ignore[override]
        super().__init__(*args, **kwargs)
        # Only include userVote/userHasReview/otherTeacherCourses in detail responses when explicitly requested
        # This allows for efficient list views that don't need per-user data
        include_user_vote = bool(self.context.get("include_user_vote"))
        include_user_review = bool(self.context.get("include_user_review"))
        include_other_teachers = bool(self.context.get("include_other_teachers"))
        if not include_user_vote:
            self.fields.pop("userVote", None)
        if not include_user_review:
            self.fields.pop("userHasReview", None)
        if not include_other_teachers:
            self.fields.pop("otherTeacherCourses", None)

    def get_term(self, obj: Course):
        return {"year": obj.term_year, "semester": obj.term_semester}

    def get_terms(self, obj: Course):
        # If explicit list exists, return it; otherwise include the current term as a single-item list
        if obj.terms:
            return obj.terms
        return [{"year": obj.term_year, "semester": obj.term_semester}]

    def get_rating(self, obj: Course):
        return {
            "score": obj.rating_score,
            "reviewsCount": obj.rating_reviews_count,
            "recommendCount": obj.rating_recommend_count,
            "notRecommendCount": obj.rating_not_recommend_count,
            "deletedReviewsCount": obj.deleted_reviews_count,
        }

    def get_attributes(self, obj: Course):
        # Return None for each attribute if no reviews exist
        # This allows frontend to display "unknown" instead of misleading defaults
        return {
            "difficulty": obj.attr_difficulty or None,
            "workload": obj.attr_workload or None,
            "grading": obj.attr_grading or None,
            "gain": obj.attr_gain or None,
        }

    def get_teachers(self, obj: Course):
        """
        Returns all teachers associated with this course, sorted by surname (alphabetically).
        Title stripping and name normalization are handled by `services.course_get_teachers`.
        """
        teachers_sorted = sort_teachers_by_surname(obj.teachers.all())
        return [
            {"id": str(t.id), "name": t.name, "avatarUrl": t.avatar_url or None,
             "department": t.department or None, "rosterOnly": t.roster_only}
            for t in teachers_sorted
        ]

    def get_otherTeacherCourses(self, obj: Course):
        """
        Compute other teacher courses for the current course.

        Returns a list of simplified course dicts that the frontend expects,
        matching the shape used in the course detail page. The core query and
        data-shaping logic is implemented in `services.course_get_other_teacher_courses`.
        """
        return get_other_teacher_courses_for_course(obj)

    def validate_curriculum(self, value):
        return validate_curriculum_structure(value)

    def get_userVote(self, obj: Course):
        annotated = getattr(obj, "_user_vote", None)
        if annotated:
            return annotated
        user_vote_map = self.context.get("userVoteByCourseId") or {}
        return user_vote_map.get(obj.course_id)

    def get_userHasReview(self, obj: Course) -> bool:
        annotated = getattr(obj, "_user_has_review", None)
        if annotated is not None:
            return bool(annotated)
        has_review_map = self.context.get("userHasReviewByCourseId") or {}
        return bool(has_review_map.get(obj.course_id, False))


class ReviewAttributesSerializer(serializers.Serializer):
    difficulty = serializers.ChoiceField(source="attr_difficulty", choices=Course.Difficulty.choices)
    workload = serializers.ChoiceField(source="attr_workload", choices=Course.Workload.choices)
    grading = serializers.ChoiceField(source="attr_grading", choices=Course.Grading.choices)
    gain = serializers.ChoiceField(source="attr_gain", choices=Course.Gain.choices)

    def to_internal_value(self, data):
        # source="*" merges these fields into the review. Null supplies no scores.
        return {} if data is None else super().to_internal_value(data)

    def to_representation(self, instance):
        return None if instance.only_text else super().to_representation(instance)


class ReviewTermSerializer(serializers.Serializer):
    year = serializers.IntegerField(source="term_year", min_value=1, max_value=9999)
    semester = serializers.ChoiceField(source="term_semester", choices=Course.Semester.choices)

    def to_internal_value(self, data):
        if data is None:
            return {"term_year": None, "term_semester": ""}
        return super().to_internal_value(data)

    def validate(self, attrs):
        # PATCH can omit the term, but must not mix a new year with the previous semester.
        if not {"term_year", "term_semester"}.issubset(attrs):
            raise serializers.ValidationError("supply both year and semester")
        return attrs

    def to_representation(self, instance):
        if not instance.term_year or not instance.term_semester:
            return None
        return super().to_representation(instance)


class ReviewContentSerializer(serializers.ModelSerializer):
    """Bylines depend on the current viewer, never on a previous use of the model."""
    sanitize_content = staticmethod(sanitize_course_text_html)
    id = serializers.UUIDField(read_only=True)
    author = serializers.SerializerMethodField()
    isLiked = serializers.SerializerMethodField()
    isAnonymous = serializers.BooleanField(source="is_anonymous", required=False)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)

    def validate_content(self, value):
        html = self.sanitize_content(value)
        if not unescape(strip_tags(html)).strip() and not extract_image_srcs_from_html(html):
            raise serializers.ValidationError("Content cannot be empty.")
        return html

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # Older content may predate the current HTML policy.
        data["content"] = self.sanitize_content(data["content"])
        return data

    def get_author(self, obj):
        return course_author(obj, self.context["request"].user)

    def get_isLiked(self, obj) -> bool:
        if hasattr(obj, "is_liked"):
            return obj.is_liked
        user = self.context["request"].user
        return user.is_authenticated and obj.likes.filter(user=user).exists()


class CourseReference(serializers.PrimaryKeyRelatedField):
    def to_internal_value(self, data):
        course = super().to_internal_value(data)
        return course.merged_into or course


class CourseReviewSerializer(ReviewContentSerializer):
    sanitize_content = staticmethod(sanitize_course_review_html)
    courseId = CourseReference(
        # For reads, exposes the course UUID; for writes, accepts `courseId` or uses context-provided `course`.
        queryset=Course.all_objects.select_related("merged_into"),
        source="course",
        required=False,
        error_messages={"does_not_exist": "invalid course courseId"},
    )
    courseSubjectCode = serializers.CharField(source="course.subject_code", read_only=True)
    courseTitle = serializers.CharField(source="course.title", read_only=True)
    attributes = ReviewAttributesSerializer(source="*", required=False, allow_null=True)
    overallRating = serializers.FloatField(source="overall_rating", required=False, allow_null=True)
    likesCount = serializers.IntegerField(source="likes_count", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)
    term = ReviewTermSerializer(source="*", required=False, allow_null=True)
    repliesCount = serializers.IntegerField(source="replies_count", read_only=True)
    isEdited = serializers.BooleanField(source="is_edited", read_only=True)

    onlyText = serializers.BooleanField(source="only_text", required=False)

    class Meta:
        model = CourseReview
        fields = [
            "id", "courseId", "courseSubjectCode", "courseTitle", "author",
            "overallRating", "attributes", "content", "likesCount",
            "createdAt", "updatedAt", "term", "repliesCount", "isLiked",
            "isAnonymous", "onlyText", "isEdited",
        ]

    @override
    def validate(self, attrs):  # type: ignore[override]
        if self.instance is not None:
            if attrs.pop("course", self.instance.course) != self.instance.course:
                raise serializers.ValidationError({"courseId": "cannot change the reviewed course"})
        else:
            course = self.context.get("course")
            if course is not None:
                if attrs.get("course", course) != course:
                    raise serializers.ValidationError({"courseId": "does not match the requested course"})
                attrs["course"] = course
            if "course" not in attrs:
                raise serializers.ValidationError({"courseId": "required"})
        return validate_course_review(attrs, self.instance)

    def create(self, validated_data):
        try:
            return create_course_review(
                user=self.context["request"].user, course=validated_data.pop("course"), payload=validated_data
            )
        except AlreadyReviewedError as exc:
            raise serializers.ValidationError({
                "detail": "You have already reviewed this course.", "code": "already_reviewed",
            }) from exc

    def update(self, instance, validated_data):
        try:
            return update_course_review(user=self.context["request"].user, review=instance, payload=validated_data)
        except InvalidOperationError as exc:
            raise serializers.ValidationError({"onlyText": str(exc)}) from exc
        except PermissionError as exc:
            raise PermissionDenied(detail=str(exc)) from exc


class CourseReviewReplySerializer(ReviewContentSerializer):
    reviewId = serializers.UUIDField(source="review_id")
    replyTo = serializers.UUIDField(source="reply_to_id", allow_null=True, required=False)
    likes = serializers.IntegerField(source="likes_count", read_only=True)
    isDeleted = serializers.BooleanField(source="is_deleted", read_only=True)

    class Meta:
        model = CourseReviewReply
        fields = [
            "id", "reviewId", "author", "content", "createdAt",
            "likes", "isLiked", "replyTo", "isDeleted",
            "isAnonymous",
        ]

    @override
    def create(self, validated_data):
        try:
            return create_course_review_reply(
                user=self.context["request"].user,
                review_id=validated_data.pop("review_id"),
                payload=validated_data,
            )
        except ServiceError as e:
            raise serializers.ValidationError({"detail": str(e)}) from e

    @override
    def update(self, instance: CourseReviewReply, validated_data):  # type: ignore[override]
        # Reply updates are not allowed
        raise serializers.ValidationError({"detail": "reply editing is not allowed"})


class CourseVoteInputSerializer(serializers.Serializer):
    """
    Serializer for course voting input.
    Used for creating/updating course votes. No context keys expected.
    """
    voteType = serializers.ChoiceField(choices=[CourseVote.Value.RECOMMEND, CourseVote.Value.NOT_RECOMMEND])
