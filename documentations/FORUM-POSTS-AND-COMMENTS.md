# Forum posts and comments

[Forum views](../project-consensus-backend/forum/views.py) select what the
viewer can see. [Serializers](../project-consensus-backend/forum/serializers.py)
apply the HTML policy and build the viewer's byline and interaction fields.

## Posts

| Path | Methods | Behavior |
| --- | --- | --- |
| `/api/forum/posts/` | GET, POST | List visible posts or create a post while signed in. |
| `/api/forum/posts/{id}/` | GET, PATCH, DELETE | Retrieve one post. Only its author can edit or delete through the API. |
| `/api/forum/posts/{id}/toggle_like/` | POST | Toggle the signed-in viewer's like. |

See [filter parameters](./FORUM-POSTS-FILTERING.md) for the feed.
A post exposes `title`, sanitized `content`, `tags`, `author`,
`createdAt`, `isEdited`, `isAnonymous`, `isLiked`, `likesCount` and
`commentsCount` alongside its ID. The comment count reflects visibility.

## Comments

- Use `GET /api/forum/comments/?postId={id}` to page through a thread. A missing or inaccessible post returns 404. Replies can be filtered with `replyTo={commentId}`.
- Use `GET /api/forum/comments/position/?postId={id}&commentId={commentId}&page_size=20` to locate a visible comment. Use the same page size for the thread.
- Create with `POST /api/forum/comments/` and a `postId`. An optional `replyTo` must point to a visible, live comment on that post.
- PUT and PATCH return 405. The author can delete with `DELETE /api/forum/comments/{id}/`. Show deleted rows as placeholders without a byline, original text or interaction controls.
- A signed-in viewer can use `POST /api/forum/comments/{id}/toggle_like/` on a live comment. For either toggle, use the returned `isLiked` and `likesCount`. Check current state before retrying a write with an unknown outcome.

## Privacy and deletion

Privacy settings control the body of posts and comments. A comment also
requires access to its enclosing post. An anonymous item can be public.
Other viewers receive a masked author with a generated ID, the name
`Anonymous` and a null avatar. An author can see their own profile in the
response. Keep the byline anonymous in shared text. Public author filters
exclude anonymous items.

Hard-deleting a post cascades to its comments, replies and likes. Media
cleanup is scheduled after the transaction commits. It checks storage
ownership and remaining references before deleting an object. Notifications
can survive deletion. The API withholds unavailable targets' previews,
actor information and link metadata.

For implementation details see [forum mutations](../project-consensus-backend/forum/services/forum_miscellaneous.py)
and [notification rendering](../project-consensus-backend/notifications/presentation.py).
