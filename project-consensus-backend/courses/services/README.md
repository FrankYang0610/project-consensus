# Course services

## Catalog

- [course_sync.py](course_sync.py) validates a frozen term input, resolves teachers and matches courses by normalized subject code and the **complete** teacher set. Teacher order does not matter. A different teacher set means a different course. Preserve historical terms, reviews, aggregates, curriculum and links. Course import is separate from teacher profile updates.
- [course_release.py](course_release.py) validates reviewed releases, resolves identities against the target and verifies completed imports. Timetable parsing and identity review happen offline before publication.
- [course_filters.py](course_filters.py) parses course and review filters. [course_queries.py](course_queries.py) provides department and level counts. [course_get_teachers.py](course_get_teachers.py) formats and orders teacher summaries.
- [course_utils.py](course_utils.py) provides related courses and per-viewer state. [course_voting.py](course_voting.py) handles new, switched and retracted votes.

## Reviews and replies

The [review serializer](../serializers.py) passes validated fields to the service.

```python
course = validated_data.pop("course")
review = create_course_review(user=request.user, course=course, payload=validated_data)
```

- Apply [visibility filters](../../accounts/services/privacy_service.py) to reads, including lookups by reply ID. Public author details and permission to view the text are separate decisions.
- `course_review_create.py` rejects duplicate reviews with `AlreadyReviewedError`. Create, update and delete services keep aggregates in sync using [course_aggregates.py](course_aggregates.py). Private reviews still contribute to ratings.
- Replies allow formatted text without images. `course_review_reply_delete.py` clears the text, marks the reply deleted and updates the reply count. Images in reviews use [course_image_cleanup.py](course_image_cleanup.py) and the shared reference check in [core/utils.py](../../core/utils.py).
- `course_review_like.py` and `course_review_reply_like.py` manage likes. [course_notification.py](course_notification.py) handles reply and like notifications.
