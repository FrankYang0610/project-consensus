import Link from 'next/link';
import { fetchWikiPages } from '@/lib/api/wiki';
import { wikiPageHref } from '@/lib/wiki';
import type { WikiPageQuery } from '@/types/wiki';

export default async function WikiPageList(props: WikiPageQuery) {
  const pages = await fetchWikiPages(props);
  if (!pages.length) {
    return <div className="text-sm text-neutral-500">No pages found.</div>;
  }
  return (
    <ul className="space-y-3">
      {pages.map((p) => (
        <li key={p.id} className="border-b border-neutral-200 dark:border-neutral-800 pb-3">
          <div className="flex items-start justify-between">
            <div>
              <Link href={wikiPageHref(p)} className="text-base font-medium hover:underline">
                {p.title}
              </Link>
              {p.summary && <p className="text-sm text-neutral-600 dark:text-neutral-300 mt-1 line-clamp-2">{p.summary}</p>}
              <div className="text-xs text-neutral-500 mt-1">
                {p.category_name && <span className="mr-2">{p.category_name}</span>}
                <span>{new Date(p.updated_at).toLocaleDateString()}</span>
              </div>
            </div>
            <span className="text-xs text-neutral-400">{p.view_count} views</span>
          </div>
        </li>
      ))}
    </ul>
  );
}
