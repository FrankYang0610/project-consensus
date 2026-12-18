from __future__ import annotations

from accounts.services.privacy_service import visible_reviews
from ..models import CourseReviewReply
from .course_exceptions import ReviewNotFoundError


def find_review_for_reply_id(reply_id, viewer=None) -> dict:
    """Find review and course information for a given reply ID.
    
    Args:
        reply_id: The UUID of the reply
        
    Returns:
        Dictionary containing replyId, reviewId, and courseId
        
    Raises:
        ReviewNotFoundError: If reply not found or is deleted
    """
    try:
        reply = (
            CourseReviewReply.objects
            .select_related("review")
            .only("id", "review__id", "review__course_id")
            .filter(visible_reviews(viewer, "review__"), pk=reply_id, is_deleted=False)
            .get()
        )
        return {
            "replyId": str(reply.id),
            "reviewId": str(reply.review.id),
            "courseId": str(reply.review.course_id),
        }
    except CourseReviewReply.DoesNotExist:
        raise ReviewNotFoundError(f"Reply with ID {reply_id} not found") from None


