from __future__ import annotations

from rest_framework import serializers

from .models import Teacher


class TeacherSerializer(serializers.ModelSerializer):
    """Serializer mapping to frontend Teacher type (camelCase)."""

    # Coalesce empty string to None for consistent frontend handling
    id = serializers.UUIDField(read_only=True)
    avatarUrl = serializers.SerializerMethodField()
    name = serializers.CharField(read_only=True)
    rosterOnly = serializers.BooleanField(source="roster_only", read_only=True)
    title = serializers.CharField(read_only=True)
    department = serializers.CharField(read_only=True)
    email = serializers.EmailField(read_only=True)
    phone = serializers.CharField(read_only=True)
    office = serializers.CharField(read_only=True)
    officeHours = serializers.CharField(source="office_hours", required=False, allow_blank=True, read_only=True)
    websiteName = serializers.CharField(source="website_name", required=False, allow_blank=True, read_only=True)
    websiteUrl = serializers.URLField(source="website_url", required=False, allow_null=True, read_only=True)
    profileUrl = serializers.URLField(source="profile_url", required=False, allow_null=True, read_only=True)
    scholarsHubUrl = serializers.URLField(source="scholars_hub_url", required=False, allow_null=True, read_only=True)
    biography = serializers.CharField(required=False, allow_blank=True, read_only=True)
    researchInterests = serializers.CharField(source="research_interests", required=False, allow_blank=True, read_only=True)
    academicAndProfessionalExperience = serializers.CharField(source="academic_and_professional_experience", required=False, allow_blank=True, read_only=True)
    professionalQualifications = serializers.CharField(source="professional_qualifications", required=False, allow_blank=True, read_only=True)
    tags = serializers.JSONField(read_only=True)
    languages = serializers.JSONField(read_only=True)
    yearsExperience = serializers.IntegerField(source="years_experience", required=False, allow_null=True, read_only=True)
    createdAt = serializers.DateTimeField(source="created_at", read_only=True)
    updatedAt = serializers.DateTimeField(source="updated_at", read_only=True)

    rating = serializers.SerializerMethodField()
    orcid = serializers.SerializerMethodField()
    scopus = serializers.SerializerMethodField()
    researchId = serializers.SerializerMethodField()

    class Meta:
        model = Teacher
        fields = [
            "id", "name", "title", "department", "avatarUrl", "rosterOnly",
            "email", "phone", "office", "officeHours", "websiteName",
            "websiteUrl", "profileUrl", "scholarsHubUrl", "biography",
            "researchInterests", "academicAndProfessionalExperience",
            "professionalQualifications", "tags", "languages",
            "yearsExperience", "orcid", "scopus", "researchId",
            "rating", "createdAt", "updatedAt",
        ]
        read_only_fields = [  # Computed/derived fields
            "avatarUrl", "rating", "orcid", "scopus", "researchId",
        ]

    def get_rating(self, obj: Teacher):
        return {
            "overall": obj.rating_overall,
            "difficulty": obj.rating_difficulty,
            "friendliness": obj.rating_friendliness,
            "clarity": obj.rating_clarity,
            "grading": obj.rating_grading or None,
            "reviewsCount": obj.rating_reviews_count,
        }

    def get_avatarUrl(self, obj: Teacher):
        """
        Return avatar URL if available, otherwise return initials for default avatar.
        
        Frontend can check if the value is a URL or initials:
        - URL: starts with "http://" or "https://"
        - Initials: uppercase letters generated from the first letter of each name part
          (typically 1-3 characters for most names, e.g., "JS" for "John Smith")
        
        """
        if obj.avatar_url:
            return obj.avatar_url
        return obj.initials

    def _id_url_pair(self, id_value: str | None, url_value: str | None):
        id_clean = (id_value or "").strip()
        url_clean = (url_value or "").strip()
        if not id_clean and not url_clean:
            return None
        return {"id": id_clean or None, "url": url_clean or None}

    def get_orcid(self, obj: Teacher):
        return self._id_url_pair(obj.orcid_id, obj.orcid_url)

    def get_scopus(self, obj: Teacher):
        return self._id_url_pair(obj.scopus_id, obj.scopus_url)

    def get_researchId(self, obj: Teacher):
        return self._id_url_pair(obj.researcherid_id, obj.researcherid_url)


class TeacherCourseRefSerializer(serializers.Serializer):
    # Course reference taught by a teacher, for /teachers/{id}/courses/ endpoint.
    courseId = serializers.CharField(source="course_id")
    subjectCode = serializers.CharField(source="subject_code")
    title = serializers.CharField()
    term = serializers.SerializerMethodField()
    terms = serializers.SerializerMethodField()
    coTeachers = serializers.SerializerMethodField()

    def get_term(self, obj):
        """
        Return the primary term for this course, matching the `CourseSerializer` shape:
        { "year": term_year, "semester": term_semester }
        """
        return {"year": obj.term_year, "semester": obj.term_semester}

    def get_terms(self, obj):
        """
        Return the full list of offered terms for this course.
        If the JSONField `terms` is populated, return it as-is; otherwise, fall back to a single-item list containing the primary term.
        """
        if obj.terms:
            return obj.terms
        return [{"year": obj.term_year, "semester": obj.term_semester}]

    def get_coTeachers(self, obj):
        """
        Return co-teachers (other teachers of this course), excluding the current teacher.
        Returns a list of {id, name} objects.
        """
        current_teacher_id = self.context.get("current_teacher_id")
        if not current_teacher_id:
            return []
        # Use already-fetched teachers (via prefetch_related) and filter in Python
        # to avoid N+1 queries - exclude() would bypass prefetched data
        teachers = obj.teachers.all()
        co_teachers = [t for t in teachers if str(t.id) != str(current_teacher_id)]
        return [{"id": str(t.id), "name": t.name} for t in co_teachers]
