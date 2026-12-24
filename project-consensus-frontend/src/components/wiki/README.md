# Wiki rendering

The App Router pages await `params` and `searchParams` and pass only
[public filters](../../lib/wiki.ts) to the server API calls. The list,
categories and detail views render [WikiFrame](WikiFrame.tsx) with the current
language, so navigation updates the sidebar. The unfiltered list can contain
several languages. Always build detail links from the item's own slug and
language. A translation can have a different slug.

[Wiki requests](../../lib/api/wiki.ts) use `cache: 'no-store'` on the server.
Supply an absolute API origin or the explicit public site origin for a
same-origin proxy. The server does not forward private browser cookies.
A missing page maps to the Next.js 404 view. Other service errors propagate.

[parseWiki](../../lib/markdown.ts) parses Markdown and GFM, converts raw HTML
into the syntax tree and sanitizes it. Heading IDs and the table of contents
come from that same tree. [MarkdownRenderer](MarkdownRenderer.tsx) converts it
to React elements using the fixed [component map](WikiElements.tsx). The only
extra tags are `callout`, `note` and `warning`. Inline expressions remain text.

Run `npm test` after modifying the parser, rendering rules or links. Verify
the index with a category and language, a page with duplicate headings, and
two translations with different slugs against the local backend.
