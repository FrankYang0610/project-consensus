from __future__ import annotations

from rest_framework import serializers

from .models import Course, CourseReview


def validate_reviewable(course: Course) -> None:
    if course.level == Course.Level.L0:
        raise serializers.ValidationError({"courseId": "Transfer credits cannot be reviewed or rated."})


def validate_curriculum_structure(value):
    """Validate the curriculum structure used by Course.curriculum.

    The curriculum must be a list of colleges, where each college is a dict with a
    "majors" key containing a list of majors. Each major is a dict with a
    "semesters" key containing a list of semesters. Each semester is a dict and
    may contain:
      - "year": int
      - "semester": "spring" | "summer" | "fall"
    """
    if value in (None, ""):
        return []
    if not isinstance(value, list):
        raise serializers.ValidationError("curriculum must be a list of colleges")
    for college in value:
        if not isinstance(college, dict):
            raise serializers.ValidationError("college entries must be objects")
        if "majors" not in college or not isinstance(college.get("majors"), list):
            raise serializers.ValidationError("college.majors must be a list")
        for major in college["majors"]:
            if not isinstance(major, dict):
                raise serializers.ValidationError("major must be an object")
            if "semesters" not in major or not isinstance(major.get("semesters"), list):
                raise serializers.ValidationError("major.semesters must be a list")
            for sem in major["semesters"]:
                if not isinstance(sem, dict):
                    raise serializers.ValidationError("semester must be an object")
                if "year" in sem and not isinstance(sem["year"], int):
                    raise serializers.ValidationError("semester.year must be integer")
                if "semester" in sem and sem["semester"] not in ("spring", "summer", "fall"):
                    raise serializers.ValidationError("semester.semester must be one of: spring, summer, fall")
    return value


RATING_FIELDS = {"attr_difficulty", "attr_workload", "attr_grading", "attr_gain"}


def validate_course_review(attrs: dict, instance: CourseReview | None) -> dict:
    """A term belongs to the review, whether or not the user chooses to rate."""
    validate_reviewable(instance.course if instance else attrs["course"])
    # Null carries no score. Changing the rating mode requires onlyText.
    if attrs.get("overall_rating") is None:
        attrs.pop("overall_rating", None)

    previously_text = instance is not None and instance.only_text
    if attrs.get("only_text", previously_text):
        if "overall_rating" in attrs or RATING_FIELDS.intersection(attrs):
            raise serializers.ValidationError({"onlyText": "omit rating and attributes on text-only reviews"})
        if instance is None or not previously_text:
            attrs["overall_rating"] = 0
        return attrs

    if "overall_rating" in attrs and not 1 <= attrs["overall_rating"] <= 10:
        raise serializers.ValidationError({"overallRating": "must be between 1 and 10"})

    # Never use the model defaults as a user's rating when enabling scores.
    if instance is None or previously_text:
        if "overall_rating" not in attrs:
            raise serializers.ValidationError({"overallRating": "required when rating a course"})
        if not RATING_FIELDS.issubset(attrs):
            raise serializers.ValidationError({"attributes": "all four rating attributes are required"})
    return attrs
