# Paginated React lists

[useInfiniteList](../project-consensus-frontend/src/hooks/use-infinite-list.ts)
reads one page at a time. The API supplies `results`, `count` and `next`.
The hook follows the presence of `next` and requests the next page number
through the same API helper. Teacher search can return a lower bound for
`count` while more matches are available.

## Example

```tsx
const { items, loading, error, loaderRef, loadMore } = useInfiniteList<
  Teacher, { q?: string; ordering?: string }
>({
  pageFetcher: fetchTeachers,
  params: { q, ordering },
  pageSize: 20,
  dedupeKey: teacher => teacher.id,
});

return (
  <>
    {items.map(teacher => <p key={teacher.id}>{teacher.name}</p>)}
    <div ref={loaderRef} />
    {loading && <p aria-live="polite">{t('common.loading')}</p>}
    {error && <Button onClick={loadMore}>{t('common.loadFailedRetry')}</Button>}
  </>
);
```

See the [directory page](../project-consensus-frontend/src/app/teachers/page.tsx)
for its URL parameters and controls.

## Behavior

- Pass JSON-serializable filters through `params`. When they change, the previous request is cancelled and pagination starts on page 1. The fetcher must forward its second argument, a `RequestInit` with the abort signal.
- Set `enabled` to false until required filters are ready. To refresh the same filters from the beginning, call `reload()`.
- A visible sentinel loads subsequent pages. A manual “load more” button can call `loadMore()` without a sentinel. A failure pauses automatic paging. Keep a retry button even on the first page, when `hasMore` is false.
- `setItems` updates the local list. Changes that shift page boundaries can require a reload. The server must break ties consistently across pages. Client-side de-duplication cannot recover a skipped row.
- Only the public teacher directory opts into `cacheKey`. One list and its scroll position stay in memory for up to five minutes. Leave this option unset for personalized feeds and private data.

See [API errors](./API-ERRORS.md) for failure and retry behavior.
