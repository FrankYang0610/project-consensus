from core.utils import cleanup_removed_images
from ..models import CourseReview


def cleanup_removed_images_for_review(*, before_html: str, review_after_update: CourseReview) -> None:
    cleanup_removed_images(before_html, review_after_update.content, owner_user_id=review_after_update.author_id)


def delete_review_images(*, review: CourseReview) -> None:
    cleanup_removed_images(review.content, "", owner_user_id=review.author_id)
