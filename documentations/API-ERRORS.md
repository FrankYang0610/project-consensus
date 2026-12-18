# API errors and retries

[The API helpers](../project-consensus-frontend/src/lib/api/api-utils.ts) send
session cookies and attach CSRF tokens to writes. An unsuccessful HTTP response
raises `HttpError`. Inspect `status` for control flow. The URL can contain search
terms and the response body can include private data or an HTML proxy error.
Keep both out of public messages, logs and telemetry.

## Reads

- A detail helper may map **404** to `null` so its page can render a missing item. This can also mean the viewer lacks access.
- A network failure, unexpected JSON or a **5xx** response leaves the resource in an error state. Give the user a retry action. The About page requests each count independently so a failed request cannot report a false zero.
- [useResource](../project-consensus-frontend/src/hooks/use-resource.ts) takes a key and a request function. Pass `null` to disable it. A key change cancels the old read. Pass the supplied `RequestInit` to the API helper.
- [Paginated lists](./README-INFINITE-LIST.md) keep earlier results on failure. Call `loadMore()` to retry that page or `reload()` to refresh the list.
- Discard cancelled reads. A request superseded by new filters does not need an error toast.

```ts
const { data, loading, error, retry } = useResource(
  courseId, init => fetchCourseById(courseId, init),
);
```

Check `error` and `loading` before handling `data === null`. An unavailable
edit target must stay in edit mode. Creating an item requires a separate
user action.

## Writes

- For account forms, [accountErrors](../project-consensus-frontend/src/lib/api/error-utils.ts) maps validation codes to localized messages. Use text rendering.
- A **401** on the initial session check means the visitor is signed out. A **403** can indicate a permission or [CSRF](./CSRF.md) failure. The client discards its cached API token after a 403. It obtains a current token for the next write.
- A **429** calls for a wait. Keep the draft visible for validation failures, throttling and transient service errors.
- A network timeout may occur after commit. Check current state before repeating a vote, toggle, review submission or other mutation. The client does not replay writes automatically.
- After a failed upload, keep the editor usable and show a localized failure. Remove temporary previews and send only confirmed storage URLs.
