from __future__ import annotations

import uuid
from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.db import models, transaction
from django.db.models import Avg, BooleanField, Count, Case, Exists, When, Value, IntegerField, F, OuterRef, Q
from django.utils import timezone


class CourseCatalog(models.Manager):
    """An archived UUID is a link to a course, never a second teaching group."""

    def get_queryset(self):
        return super().get_queryset().filter(merged_into_id__isnull=True)


class Course(models.Model):
    """Course basic info + aggregated rating.

    Aligns with the frontend Course type:
    - course_id, subject_code, title
    - term: year + semester (choices)
    - rating: score (0–10) and reviews_count
    - attributes: difficulty/workload/grading/gain (choices)
    - teachers: ManyToMany to teachers.Teacher
    - department/last_updated, etc.
    """

    class Semester(models.TextChoices):
        SPRING = "spring", "spring"
        SUMMER = "summer", "summer"
        FALL = "fall", "fall"

    class Difficulty(models.TextChoices):
        VERY_EASY = "veryEasy", "veryEasy"
        EASY = "easy", "easy"
        MEDIUM = "medium", "medium"
        HARD = "hard", "hard"
        VERY_HARD = "veryHard", "veryHard"

    class Workload(models.TextChoices):
        LIGHT = "light", "light"
        MODERATE = "moderate", "moderate"
        HEAVY = "heavy", "heavy"
        VERY_HEAVY = "veryHeavy", "veryHeavy"

    class Grading(models.TextChoices):
        LENIENT = "lenient", "lenient"
        BALANCED = "balanced", "balanced"
        STRICT = "strict", "strict"
        KILLER = "killer", "killer"

    class Gain(models.TextChoices):
        LOW = "low", "low"
        DECENT = "decent", "decent"
        HIGH = "high", "high"

    course_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    merged_into = models.ForeignKey(
        "self", null=True, editable=False, on_delete=models.PROTECT, related_name="old_offerings",
    )
    objects = CourseCatalog()
    all_objects = models.Manager()

    @classmethod
    def canonical_id(cls, course_id):
        """Resolve an old link in the same SQL statement as the read."""
        from django.db.models.functions import Coalesce

        return models.Subquery(
            cls.all_objects.filter(pk=course_id).values(
                target=Coalesce("merged_into_id", "pk", output_field=models.UUIDField())
            )
        )

    subject_code = models.CharField(max_length=64)
    title = models.CharField(max_length=200)

    term_year = models.PositiveIntegerField()
    term_semester = models.CharField(max_length=10, choices=Semester.choices)

    rating_score = models.FloatField(default=0)
    rating_reviews_count = models.PositiveIntegerField(default=0)
    deleted_reviews_count = models.PositiveIntegerField(default=0)  # Counter of how many reviews have been deleted for this course.
    # Extra rating counters used by frontend voting UI
    rating_recommend_count = models.PositiveIntegerField(default=0)
    rating_not_recommend_count = models.PositiveIntegerField(default=0)

    attr_difficulty = models.CharField(max_length=10, choices=Difficulty.choices, null=True, blank=True)
    attr_workload = models.CharField(max_length=10, choices=Workload.choices, null=True, blank=True)
    attr_grading = models.CharField(max_length=10, choices=Grading.choices, null=True, blank=True)
    attr_gain = models.CharField(max_length=10, choices=Gain.choices, null=True, blank=True)

    # Terms history: list of {year:int, semester:"spring|summer|fall"}
    terms = models.JSONField(default=list, blank=True, help_text="List of offered terms")

    teachers = models.ManyToManyField('teachers.Teacher', related_name='courses', blank=True)
    department = models.CharField(max_length=200, blank=True)
    last_updated = models.DateTimeField(default=timezone.now)

    # Optional metadata used by CourseDetailCard
    ai_summary = models.TextField(blank=True)
    selection_category = models.CharField(max_length=100, blank=True)
    teaching_type = models.CharField(max_length=100, blank=True)
    course_category = models.CharField(max_length=100, blank=True)
    offering_department = models.CharField(max_length=200, blank=True)
    # PolyU also publishes transfer-credit subjects at level 0.
    class Level(models.TextChoices):
        L0 = "0", "0"
        L1 = "1", "1"
        L2 = "2", "2"
        L3 = "3", "3"
        L4 = "4", "4"
        L5 = "5", "5"
        L6 = "6", "6"

    level = models.CharField(max_length=1, choices=Level.choices, blank=True)
    # credits can be number or string on the frontend, store as string for flexibility
    credits = models.CharField(max_length=20, blank=True)
    course_homepage_url = models.URLField(blank=True)
    syllabus_url = models.URLField(blank=True)
    # Curriculum: list of colleges -> majors -> semesters
    # Shape (camelCase) aligns with frontend expectations:
    # [
    #   { id, name, majors: [ { id, name, semesters: [ { id, year, semester, url, yearLevel? } ] } ] }
    # ]
    curriculum = models.JSONField(default=list, blank=True, help_text="List of curriculum colleges with majors and semesters")

    class Meta:
        constraints = [
            models.CheckConstraint(condition=~Q(merged_into_id=F("course_id")), name="course_not_own_alias"),
        ]
        indexes = [
            models.Index(
                fields=["-last_updated"],
                name="course_last_updated_idx",
            ),
            GinIndex(
                fields=["subject_code"],
                name="courses_subject_code_trgm_idx",
                opclasses=["gin_trgm_ops"],
            ),
            GinIndex(
                fields=["title"],
                name="courses_title_trgm_idx",
                opclasses=["gin_trgm_ops"],
            ),
            GinIndex(
                fields=["department"],
                name="courses_department_trgm_idx",
                opclasses=["gin_trgm_ops"],
            ),
        ]
        verbose_name = "Course"
        verbose_name_plural = "Courses"

    def __str__(self) -> str:  # pragma: no cover
        return f"{self.subject_code} {self.title}"

    def increment_deleted_reviews_count(self) -> None:
        # Atomically increment deleted_reviews_count for this course.
        Course.objects.filter(pk=self.pk).update(deleted_reviews_count=F("deleted_reviews_count") + 1)

    RATING_DIMENSIONS = {
        "attr_difficulty": Difficulty.values,
        "attr_workload": Workload.values,
        "attr_grading": Grading.values,
        "attr_gain": Gain.values,
    }

    @classmethod
    def review_metrics(cls):
        """Use the same review population for individual edits and catalog reconciliation."""
        rated = Q(only_text=False)
        return {
            "review_count": Count("id"),
            "mean_score": Avg("overall_rating", filter=rated),
            **{
                f"mean_{field}": Avg(
                    Case(*(When(**{field: value}, then=Value(rank)) for rank, value in enumerate(values, 1))),
                    filter=rated,
                )
                for field, values in cls.RATING_DIMENSIONS.items()
            },
        }

    @classmethod
    def rating_values(cls, stats):
        # The original scales are one-based. Keep Python's round-to-even
        # tie-breaking after averaging, including exactly half-way scores.
        ratings = {
            "rating_reviews_count": stats["review_count"],
            "rating_score": round(float(stats["mean_score"] or 0), 1),
        }
        for field, values in cls.RATING_DIMENSIONS.items():
            mean = stats[f"mean_{field}"]
            ratings[field] = values[round(mean) - 1] if mean is not None else None
        return ratings

    def recompute_aggregates(self) -> None:
        """Recalculate all review dimensions in one query inside the caller's transaction."""
        Course.objects.select_for_update(no_key=True).only("pk").get(pk=self.pk)
        stats = self.reviews.aggregate(**self.review_metrics())
        Course.objects.filter(pk=self.pk).update(**self.rating_values(stats))


class CourseReviewQuerySet(models.QuerySet):
    """
    Custom queryset for CourseReview to encapsulate common select/annotate patterns.

    This keeps list/detail/user-activity views DRY and ensures that any future
    changes to the eager-loading strategy only need to be updated in one place.
    """

    def with_details(self) -> "CourseReviewQuerySet":
        """
        Attach common related objects used by serializers and views:
        - course
        - author and author.profile
        """
        return self.select_related("course", "author__profile")

    def with_user_interaction(self, user) -> "CourseReviewQuerySet":
        """
        Annotate is_liked for a given user.

        - For authenticated users: exists subquery on CourseReviewLike
        - For anonymous users: constant False (BooleanField)
        """
        if user is not None and user.is_authenticated:
            return self.annotate(
                is_liked=Exists(
                    CourseReviewLike.objects.filter(
                        review_id=OuterRef("id"),
                        user=user,
                    )
                )
            )
        return self.annotate(is_liked=Value(False, output_field=BooleanField()))


class CourseReview(models.Model):
    """Course review model."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="reviews")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="course_reviews")
    overall_rating = models.FloatField(default=0)

    attr_difficulty = models.CharField(max_length=10, choices=Course.Difficulty.choices, default=Course.Difficulty.MEDIUM)
    attr_workload = models.CharField(max_length=10, choices=Course.Workload.choices, default=Course.Workload.MODERATE)
    attr_grading = models.CharField(max_length=10, choices=Course.Grading.choices, default=Course.Grading.BALANCED)
    attr_gain = models.CharField(max_length=10, choices=Course.Gain.choices, default=Course.Gain.DECENT)

    content = models.TextField()
    is_anonymous = models.BooleanField(default=False)
    only_text = models.BooleanField(default=False, help_text="If true, only text reviews (no rating and attributes)")
    likes_count = models.PositiveIntegerField(default=0)
    is_edited = models.BooleanField(default=False)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    term_year = models.PositiveIntegerField(null=True, blank=True)
    term_semester = models.CharField(max_length=10, choices=Course.Semester.choices, blank=True)

    replies_count = models.PositiveIntegerField(default=0)

    objects: CourseReviewQuerySet = CourseReviewQuerySet.as_manager()

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(
                fields=["created_at"],
                name="coursereview_created_idx",
            ),
            models.Index(
                fields=["updated_at"],
                name="coursereview_updated_idx",
            ),
            GinIndex(
                fields=["content"],
                name="coursereview_content_trgm_idx",
                opclasses=["gin_trgm_ops"],
            ),
        ]
        constraints = [
            models.UniqueConstraint(fields=["author", "course"], name="unique_course_review_per_user"),
            models.CheckConstraint(
                # Text-only reviews must have rating = 0
                condition=Q(only_text=False) | Q(overall_rating=0),
                name="coursereview_only_text_zero_rating",
            ),
            models.CheckConstraint(
                # Rated reviews (only_text=false) must have rating in [1, 10]
                condition=Q(only_text=True) | (Q(overall_rating__gte=1) & Q(overall_rating__lte=10)),
                name="coursereview_rated_rating_range_1_10",
            ),
        ]
        verbose_name = "Course review"
        verbose_name_plural = "Course reviews"

    @transaction.atomic
    def recompute_replies_count(self) -> None:
        CourseReview.objects.select_for_update(no_key=True).only("pk").get(pk=self.pk)
        cnt = self.replies.filter(is_deleted=False).count()
        CourseReview.objects.filter(pk=self.pk).update(replies_count=cnt)

    def increment_like(self) -> None:
        """Atomically increment likes_count for this review."""
        CourseReview.objects.filter(pk=self.pk).update(likes_count=F("likes_count") + 1)

    def decrement_like(self) -> None:
        """Atomically decrement likes_count for this review without going below zero."""
        CourseReview.objects.filter(pk=self.pk).update(
            likes_count=Case(
                When(likes_count__gt=0, then=F("likes_count") - 1),
                default=Value(0),
                output_field=IntegerField(),
            )
        )


class CourseReviewReplyQuerySet(models.QuerySet):
    """
    Custom queryset for CourseReviewReply to share common eager-loading
    and per-user interaction annotations.
    """

    def with_details(self) -> "CourseReviewReplyQuerySet":
        """Load the public byline without loading likes or related discussions."""
        return self.select_related("author__profile")

    def with_user_interaction(self, user) -> "CourseReviewReplyQuerySet":
        """
        Annotate is_liked for a given user.

        - For authenticated users: exists subquery on CourseReviewReplyLike
        - For anonymous users: constant False (BooleanField)
        """
        if user is not None and user.is_authenticated:
            return self.annotate(
                is_liked=Exists(
                    CourseReviewReplyLike.objects.filter(
                        reply_id=OuterRef("id"),
                        user=user,
                    )
                )
            )
        return self.annotate(is_liked=Value(False, output_field=BooleanField()))


class CourseReviewReply(models.Model):
    """Single-level course review reply model."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    review = models.ForeignKey(CourseReview, on_delete=models.CASCADE, related_name="replies")
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    content = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)
    likes_count = models.PositiveIntegerField(default=0)
    reply_to = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="replies_to_this")
    is_deleted = models.BooleanField(default=False)
    is_anonymous = models.BooleanField(default=False)  # Whether the reply should display the author as Anonymous on the client

    objects: CourseReviewReplyQuerySet = CourseReviewReplyQuerySet.as_manager()

    class Meta:
        ordering = ["created_at"]
        constraints = [
            models.CheckConstraint(
                condition=Q(is_deleted=False) | Q(content=""),
                name="coursereviewreply_deleted_content_empty",
            ),
        ]
        indexes = [
            models.Index(
                fields=["is_deleted", "created_at"],
                name="crreply_del_created_idx",
            ),
            models.Index(
                fields=["created_at"],
                name="crreply_created_idx",
            ),
        ]
        verbose_name = "Course review reply"
        verbose_name_plural = "Course review replies"

    def increment_like(self) -> None:
        """Atomically increment likes_count for this reply."""
        CourseReviewReply.objects.filter(pk=self.pk).update(likes_count=F("likes_count") + 1)

    def decrement_like(self) -> None:
        """Atomically decrement likes_count for this reply without going below zero."""
        CourseReviewReply.objects.filter(pk=self.pk).update(
            likes_count=Case(
                When(likes_count__gt=0, then=F("likes_count") - 1),
                default=Value(0),
                output_field=IntegerField(),
            )
        )


class CourseReviewLike(models.Model):
    """User like for a CourseReview (for per-user isLiked and counting)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    review = models.ForeignKey(CourseReview, on_delete=models.CASCADE, related_name="likes")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "review"], name="unique_review_like"),
        ]
        indexes = [
            models.Index(
                fields=["review", "user"],
                name="crlike_review_user_idx",
            ),
            models.Index(
                fields=["created_at"],
                name="crlike_created_idx",
            ),
        ]
        verbose_name = "Course review like"
        verbose_name_plural = "Course review likes"


class CourseReviewReplyLike(models.Model):
    """User like for a CourseReviewReply."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    reply = models.ForeignKey(CourseReviewReply, on_delete=models.CASCADE, related_name="likes")
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "reply"], name="unique_reply_like"),
        ]
        indexes = [
            models.Index(
                fields=["reply", "user"],
                name="crrplike_reply_user_idx",
            ),
            models.Index(
                fields=["created_at"],
                name="crrplike_created_idx",
            ),
        ]
        verbose_name = "Course review reply like"
        verbose_name_plural = "Course review reply likes"


class CourseVote(models.Model):
    """Per-user vote for a course: recommend or notRecommend.

    Enforces one active vote per (user, course). Used to update Course.rating_* counters.
    """

    class Value(models.TextChoices):
        RECOMMEND = "recommend", "recommend"
        NOT_RECOMMEND = "notRecommend", "notRecommend"

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="votes")
    value = models.CharField(max_length=20, choices=Value.choices)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "course"], name="unique_course_vote"),
        ]
        indexes = [
            models.Index(
                fields=["course", "user"],
                name="coursevote_course_user_idx",
            ),
            models.Index(
                fields=["created_at"],
                name="coursevote_created_idx",
            ),
        ]
        verbose_name = "Course vote"
        verbose_name_plural = "Course votes"
