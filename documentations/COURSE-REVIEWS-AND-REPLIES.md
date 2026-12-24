# Course reviews and replies

The [review serializer](../project-consensus-backend/courses/serializers.py)
and [validation rules](../project-consensus-backend/courses/validators.py)
define the write contract. Course offerings and review terms have different
lifetimes. A directory sync never assigns a new term to an existing review.

## Reviews

- Create with `POST /api/courses/{courseId}/reviews/`. The course in the URL determines the target. Each account can review a given course once. A different teacher set can identify a different course with the same subject code.
- Read with `GET /api/reviews/` or `GET /api/reviews/{id}/`. Only the author can edit or delete through this API. A review cannot move to a different course.
- Supply `term` as a complete `{year, semester}` pair. Valid semester names are `spring`, `summer` and `fall`. Omit the field to preserve the saved term on PATCH. A legacy review may have no term.
- For `onlyText: true`, omit `overallRating` and `attributes`. Text-only reviews do not count toward ratings. Entering this mode sets the stored score to zero.
- Creating a rated review or switching to rated mode requires a score from 1 to 10 and all four attributes. When the saved mode changes concurrently, reload the review before retrying.
- Deleting a review removes the associated replies and likes, updates the deletion count and recomputes course and teacher aggregates.

## Replies and likes

Read replies with `GET /api/replies/?review={id}`. For a reply link,
`GET /api/replies/find-review/?replyId={id}` resolves its visible parent.
Replies belong to a single review. Reply editing returns 405. An author
can delete a reply. The server keeps its row, clears its content, updates
the reply count and excludes it from reply queries.

A signed-in viewer can request `POST /api/reviews/{id}/toggle_like/` or
`POST /api/replies/{id}/toggle_like/`. Use the returned `isLiked` and
`likesCount` fields. A second toggle reverses the action. Refresh the
current state after an uncertain network result.

## Visibility

The course review privacy preference applies to the review and its thread.
Public search excludes hidden reviews. An anonymous byline for another
viewer has an empty ID, the name `Anonymous` and a null `avatarUrl`.
Use `isAnonymous` for the display label. A user's own activity can include
their hidden and anonymous items.

Notification rows may outlive the referenced object. The notification API
checks current visibility and removes previews and link metadata for
unavailable targets. Moderation through Django admin uses separate permissions.
