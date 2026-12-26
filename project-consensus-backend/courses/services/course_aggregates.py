from __future__ import annotations

from collections import defaultdict
from functools import partial

from django.core.cache import cache
from django.db import transaction
from django.db.models import Avg, Count, Q

from ..models import CourseReview, Course, CourseVote
from teachers.models import Teacher
from teachers.services.teachers_stats import TEACHER_SEARCH_VERSION_KEY


def teacher_rating(average=None, count=0):
    return {
        "rating_overall": round(average, 1) if count else None,
        "rating_reviews_count": count,
    }


def teacher_rating_changes(database, replacements):
    """Project every rated review onto the final roster, including teachers losing their last course."""
    rosters = defaultdict(list)
    for course_id, teacher_id in Course.teachers.through.objects.using(database).values_list(
        "course_id", "teacher_id"
    ):
        rosters[str(course_id)].append(str(teacher_id))
    for change in replacements:
        # A new teacher is referenced by the release key until the insert assigns its UUID.
        rosters[change["course_id"]] = [pk or key for key, pk in change["after"].items()]

    ratings = defaultdict(list)
    reviews = CourseReview.objects.using(database).filter(only_text=False).order_by("pk")
    for course_id, score in reviews.values_list("course_id", "overall_rating"):
        for teacher in rosters[str(course_id)]:
            ratings[teacher].append(score)

    current = {
        str(pk): {"rating_overall": score, "rating_reviews_count": count}
        for pk, score, count in Teacher.objects.using(database).values_list(
            "pk", "rating_overall", "rating_reviews_count"
        )
    }
    changes = {}
    empty = teacher_rating()
    for key in sorted(current.keys() | ratings.keys()):
        scores = ratings[key]
        before = current.get(key, empty)
        after = teacher_rating(sum(scores) / len(scores), len(scores)) if scores else empty
        if before != after:
            changes[key] = {"before": before, "after": after}
    return changes


def rating_mismatches(database):
    """Independent SQL check. Joining reviews and votes together would multiply both counts."""
    courses = Course.objects.using(database)
    reviews = CourseReview.objects.using(database).order_by().values("course_id")
    scores = {
        row["course_id"]: Course.rating_values(row)
        for row in reviews.annotate(**Course.review_metrics())
    }
    empty = {"rating_score": 0, "rating_reviews_count": 0, **dict.fromkeys(Course.RATING_DIMENSIONS)}
    stored = courses.values("pk", *empty)
    votes = courses.annotate(
        up=Count("votes", filter=Q(votes__value=CourseVote.Value.RECOMMEND)),
        down=Count("votes", filter=Q(votes__value=CourseVote.Value.NOT_RECOMMEND)),
    )
    rated = Q(courses__reviews__only_text=False)
    teachers = Teacher.objects.using(database).annotate(
        n=Count("courses__reviews", filter=rated), avg=Avg("courses__reviews__overall_rating", filter=rated),
    )
    return {
        "courses": sum(
            any(row[f] != value for f, value in scores.get(row["pk"], empty).items())
            for row in stored.iterator()
        ),
        "votes": sum(
            (up, down) != (yes, no)
            for up, down, yes, no in votes.values_list(
                "up", "down", "rating_recommend_count", "rating_not_recommend_count"
            )
        ),
        "teachers": sum(
            teacher_rating(avg, n) != {"rating_overall": score, "rating_reviews_count": count}
            for n, avg, count, score in teachers.values_list("n", "avg", "rating_reviews_count", "rating_overall")
        ),
    }


@transaction.atomic
def recompute_teacher_aggregates(teacher: Teacher) -> None:
    """Recompute and update teacher's rating metrics from all course reviews.
    """
    # Find all courses taught by this teacher, then get all reviews for those courses
    # Only count reviews with ratings (only_text=False)
    # Different courses can contribute reviews to the same teacher.
    Teacher.objects.select_for_update(no_key=True).only("pk").get(pk=teacher.pk)
    qs = CourseReview.objects.filter(
        course__teachers=teacher,
        only_text=False
    )
    
    agg = qs.aggregate(
        avg=Avg("overall_rating"),
        cnt=Count("id")
    )
    
    Teacher.objects.filter(pk=teacher.pk).update(**teacher_rating(agg["avg"], agg["cnt"]))
    # Rating writes deliberately do not touch the catalog's updated_at timestamp.
    transaction.on_commit(partial(cache.delete, TEACHER_SEARCH_VERSION_KEY), robust=True)


def recompute_course_aggregates_after_review_change(*, course: Course) -> None:
    """Recompute course aggregates after review creation/update/deletion.
    
    This is a centralized function for all course aggregate updates.
    """
    with transaction.atomic():
        course.recompute_aggregates()
        recompute_teachers_aggregates(course)


def recompute_teachers_aggregates(course: Course) -> None:
    """Update rating aggregates for all teachers of the given course.

    This should be called after any course review is created, updated, or deleted
    to keep teacher ratings in sync with their course reviews.
    """

    for teacher in course.teachers.only("pk").order_by("pk"):
        recompute_teacher_aggregates(teacher)


def recompute_review_replies_count(*, review: CourseReview) -> None:
    """Recompute replies count for a review.
    
    This is a centralized function for review replies count updates.
    """
    review.recompute_replies_count()


