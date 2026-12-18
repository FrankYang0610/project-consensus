# Forum feed filtering

The [home page](../project-consensus-frontend/src/app/page.tsx) reads
`ordering`, `search` and repeated `tags` values from the URL. The filter
bar writes them back using `URLSearchParams`. Passing new `params` into
[useInfiniteList](./README-INFINITE-LIST.md) cancels stale reads and starts
a new first page.

## GET /api/forum/posts/

| Key | Meaning |
| --- | --- |
| `search` | DRF SearchFilter over title, content and tags. |
| `tags` | Repeat the key for each tag. Posts must include every requested tag. The server strips whitespace, empty entries and duplicates. |
| `ordering` | Sort by `created_at`, `updated_at`, `likes_count`, `comments_count` or `id`. Prefix a field with `-` for descending order. |
| `author` | Positive account ID. Excludes anonymous items. |
| `mine` | Pass `1` to select the current user's posts, including their anonymous posts when the author filter is absent. |

The [backend](../project-consensus-backend/forum/views.py) applies visibility
before filtering. Default ordering is `-created_at,-likes_count,-id`. A custom
ordering also breaks ties by primary key. Counts and sort positions can
change as new comments and likes arrive.

## Example

The home URL `/?tags=analysis&tags=bug&search=cache&ordering=-likes_count`
requests posts matching both tags and the search text, with the most liked
posts first. The API accepts the same parameters plus `page` and `page_size`.
