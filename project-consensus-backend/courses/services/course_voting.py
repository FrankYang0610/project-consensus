"""Keep the vote and its two cached counts in a single transaction."""
from django.db import transaction

from ..models import Course, CourseVote


@transaction.atomic
def toggle_course_vote(*, user, course: Course, vote_type: str) -> dict:
    # A user's first vote has no row to lock. Serialize changes on the parent
    # course, which every vote must update, without blocking unrelated FK inserts.
    course = Course.objects.select_for_update(no_key=True).only(
        "rating_recommend_count", "rating_not_recommend_count"
    ).get(pk=Course.canonical_id(course.pk))
    vote = CourseVote.objects.filter(user=user, course=course).first()
    old = vote.value if vote else None
    new = None if old == vote_type else CourseVote.Value(vote_type)
    if vote is None:
        CourseVote.objects.create(user=user, course=course, value=new)
    elif new is None:
        vote.delete()
    else:
        vote.value = new
        vote.save(update_fields=["value"])

    def change(value):
        return int(new == value) - int(old == value)

    course.rating_recommend_count += change(CourseVote.Value.RECOMMEND)
    course.rating_not_recommend_count += change(CourseVote.Value.NOT_RECOMMEND)
    course.save(update_fields=["rating_recommend_count", "rating_not_recommend_count"])
    return {
        "course_id": course.pk,
        "user_vote": new,
        "recommend_count": course.rating_recommend_count,
        "not_recommend_count": course.rating_not_recommend_count,
    }
