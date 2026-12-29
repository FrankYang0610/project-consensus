from __future__ import annotations

import uuid
from django.db import models
from django.contrib.postgres.indexes import GinIndex
from django.db.models.functions import Cast


class TeacherQuerySet(models.QuerySet):
    def with_roster_source(self):
        """Flag only explicit timetable creations without a later directory binding."""
        from core.models import CatalogSyncChange

        creation = CatalogSyncChange.objects.filter(
            model_label="teachers.teacher", object_id=Cast(models.OuterRef("pk"), models.CharField()),
            before={}, run__status="applied", run__kind__in=("course_history", "courses"),
            evidence__source__kind="roster",
        )
        linked = TeacherSourceBinding.objects.filter(teacher_id=models.OuterRef("pk"))
        return self.annotate(roster_only=models.Exists(creation) & ~models.Exists(linked))


class Teacher(models.Model):
    """Teacher entity aligned with frontend Teacher type.

    Fields mirror the frontend expectations where reasonable.
    Rating metrics are stored as flattened fields for simplicity.
    """

    objects = TeacherQuerySet.as_manager()

    class Grading(models.TextChoices):
        LENIENT = "lenient", "lenient"
        BALANCED = "balanced", "balanced"
        STRICT = "strict", "strict"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100)
    title = models.CharField(max_length=1024, blank=True)
    department = models.CharField(max_length=200, blank=True)

    avatar_url = models.URLField(max_length=2048, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=50, blank=True)
    office = models.CharField(max_length=200, blank=True)
    office_hours = models.CharField(max_length=200, blank=True)
    website_name = models.CharField(max_length=200, blank=True)
    website_url = models.URLField(max_length=2048, blank=True)
    profile_url = models.URLField(max_length=2048, blank=True)
    scholars_hub_url = models.URLField(max_length=2048, blank=True)
    biography = models.TextField(blank=True)
    research_interests = models.TextField(blank=True)
    academic_and_professional_experience = models.TextField(blank=True)
    professional_qualifications = models.TextField(blank=True)

    tags = models.JSONField(default=list, blank=True, help_text="List of tags/areas of expertise")
    languages = models.JSONField(default=list, blank=True, help_text="List of teaching languages")
    years_experience = models.PositiveIntegerField(null=True, blank=True)

    # External identifiers
    orcid_id = models.CharField(max_length=100, blank=True)
    orcid_url = models.URLField(max_length=2048, blank=True)
    scopus_id = models.CharField(max_length=100, blank=True)
    scopus_url = models.URLField(max_length=2048, blank=True)
    researcherid_id = models.CharField(max_length=100, blank=True)
    researcherid_url = models.URLField(max_length=2048, blank=True)

    # Rating metrics
    rating_overall = models.FloatField(null=True, blank=True, help_text="Overall rating 0.0-10.0, null if no reviews")
    rating_difficulty = models.FloatField(null=True, blank=True, help_text="Difficulty rating 0.0-10.0")
    rating_friendliness = models.FloatField(null=True, blank=True, help_text="Friendliness rating 0.0-10.0")
    rating_clarity = models.FloatField(null=True, blank=True, help_text="Clarity rating 0.0-10.0")
    rating_grading = models.CharField(max_length=10, choices=Grading.choices, blank=True)
    rating_reviews_count = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["-updated_at"], name="teacher_updated_at_idx"),
            models.Index(fields=["name"], name="teacher_name_idx"),
            models.Index(fields=["department"], name="teacher_dept_idx"),
            GinIndex(fields=["name"], name="teacher_name_trgm_idx", opclasses=["gin_trgm_ops"]),
            GinIndex(fields=["department"], name="teacher_department_trgm_idx", opclasses=["gin_trgm_ops"]),
        ]
        verbose_name = "Teacher"
        verbose_name_plural = "Teachers"

    def __str__(self) -> str:  # pragma: no cover
        return self.name
    
    @property
    def initials(self) -> str:
        """
        Generate initials from teacher name.
        
        Examples:
        - "Wang Yao Wu" -> "WYW"
        - "John Smith" -> "JS"
        - "Li" -> "L"
        
        """
        if not self.name:
            return "?"
        
        # Split name by spaces and get first letter of each part
        parts = self.name.strip().split()
        initials = ''.join(part[0].upper() for part in parts if part)
        
        # Fallback if something went wrong
        return initials if initials else "?"


class TeacherSourceBinding(models.Model):
    """One reviewed source identity/context can refer to only one teacher.

    The target UUID deliberately does not participate in the unique constraint.
    Bindings are evidence, not a substitute for checking contradicting identifiers.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    namespace = models.CharField(max_length=64)
    relation_key = models.CharField(max_length=2048)
    binding_kind = models.CharField(max_length=32, default="profile")
    context_digest = models.CharField(max_length=64)
    teacher = models.ForeignKey(Teacher, on_delete=models.PROTECT, related_name="source_bindings")
    evidence = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["namespace", "relation_key", "binding_kind", "context_digest"],
                name="teacher_source_context_unique",
            ),
        ]


class TeacherAppointmentEvidence(models.Model):
    """Immutable observation; absence from a listing never implies departure."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    binding = models.ForeignKey(TeacherSourceBinding, on_delete=models.PROTECT, related_name="observations")
    source_sha256 = models.CharField(max_length=64)
    observation_digest = models.CharField(max_length=64)
    observation = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["binding", "observation_digest"],
                name="teacher_observation_unique",
            ),
        ]
