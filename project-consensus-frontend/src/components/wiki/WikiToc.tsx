import type { TocItem } from '@/lib/markdown';

export default function WikiToc({ headings }: { headings: TocItem[] }) {
  if (!headings.length) return null;
  return (
    <nav aria-label="Table of contents">
      <div className="text-sm font-semibold mb-2">On this page</div>
      <ul className="space-y-1 text-sm">
        {headings.map((h) => (
          <li key={h.id} style={{ paddingLeft: (h.depth - 1) * 8 }}>
            <a href={`#${h.id}`} className="text-neutral-600 hover:text-neutral-900 dark:text-neutral-300 dark:hover:text-white">
              {h.text}
            </a>
          </li>
        ))}
      </ul>
    </nav>
  );
}
