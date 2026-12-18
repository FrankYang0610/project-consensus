# Sessions and CSRF

The website and the Apple client use a Django session. The
[HttpOnly](HTTPONLY.md) session cookie carries login state. The separate CSRF
token is required on writes, including anonymous account and translation POSTs.

1. Request `GET /api/accounts/csrf/` with credentials. Django sets the CSRF
   cookie and returns a masked `csrfToken`. Do not cache this response.
2. Include cookies and send `X-CSRFToken` on unsafe methods. Browsers send the
   header through [api-utils.ts](../project-consensus-frontend/src/lib/api/api-utils.ts).
   A same-host page can read the CSRF cookie. A different web subdomain uses
   the API's masked response token in memory. Native requests read the cookie
   for the actual API URL.
3. Login and registration rotate the token. Discard cached tokens after session
   changes and on HTTP 403. A rejected write is never automatically replayed.
   Other open tabs reload after a session change.

For a same-site web/API pair, prefer host-only cookies, HTTPS and exact
`CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS`. Browser credentials
must be included on the bootstrap and the subsequent write. Keep both local
servers on the same hostname. Mixing localhost and 127.0.0.1 changes cookie
scope.

During rollout update the clients first, then the API and workers. Test
existing sessions and a clean browser before changing domain-scoped cookies.
If the old domain cookie and its new host-only replacement have the same
name, plan explicit expiration of the old cookie on the old domain and path.

See [Django's CSRF guide](https://docs.djangoproject.com/en/5.2/howto/csrf/)
and [SessionAuthentication in DRF](https://www.django-rest-framework.org/api-guide/authentication/#sessionauthentication).
