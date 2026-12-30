# Project Consensus web client

Use Node 26 to match CI. Supported engine ranges are in [package.json](package.json).
From the repository root, start the [backend](../project-consensus-backend/README.md)
and run the following commands.

```bash
cd project-consensus-frontend
npm ci --ignore-scripts --no-audit --no-fund
npm run dev
```

The development server uses `http://localhost:3000` and defaults to the API
at `http://localhost:8000`. Use a consistent hostname for cookies.

## Deployment

Configure public variables **before** building. They are part of the client
bundle. Only use public values.

| Variable | Use |
| --- | --- |
| `NEXT_PUBLIC_API_BASE_URL` | Absolute API origin such as `https://api.example.com`, without `/api`. An empty value in production routes browser requests through the same origin |
| `NEXT_PUBLIC_SITE_URL` | Public HTTPS site origin for metadata. Required for server-rendered Wiki pages when the API base is empty or relative |
| `NEXT_PUBLIC_ALLOWED_IMAGE_HOSTS` | Comma-separated HTTPS image hosts matching the backend. Unset or blank values use `image.polyu.life`. A nonempty list replaces the default. |
| `NEXT_PUBLIC_CKEDITOR_LICENSE_KEY` | Client license key when required for your distribution. Confirm licensing before relying on the GPL default |

Only the configured API origin is added to the browser connection policy.
See the [CSRF guide](../documentations/CSRF.md) before changing cookie
domains, API origins or native clients.

```bash
npm run typecheck
npm run lint
npm test
npm run build
npm run test:routes
npm run start
```

`test:routes` starts the production build on a temporary loopback port. It checks
the first HTML response for course and forum pages with Node's synchronous
ES module loading through `require()` disabled. No backend or test account is needed.

## Code map

- [App Router](src/app/) owns the page URLs. [AppContext](src/contexts/README-APP.md)
  resolves the session and exposes shared controls.
- [API modules](src/lib/api/) share request and CSRF handling. Use
  [resource loading](src/hooks/use-resource.ts) for details and
  [infinite lists](src/hooks/use-infinite-list.ts) for paginated views.
- [Rich text](src/lib/rich-text.ts) applies the approved rendering policy.
  [The editor](src/components/RichTextEditor/RichTextEditor.tsx) loads on demand.
  Keep drafts until the server confirms creation. Wait for uploads to finish.
- [Wiki](src/components/wiki/README.md) renders content as Markdown on the server.
- [Locales](src/locales/) contain all supported UI translations.
  [Tests](tests/) cover API behavior, content, Wiki rendering and locale keys.
