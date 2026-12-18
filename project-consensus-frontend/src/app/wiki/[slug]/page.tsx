import { parseWiki } from '@/lib/markdown';
import { fetchWikiPageDetail } from '@/lib/api/wiki';
import { notFound } from 'next/navigation';
import { wikiQuery, type WikiRouteProps } from '@/lib/wiki';
import WikiFrame from '@/components/wiki/WikiFrame';
import WikiPageHeader from '@/components/wiki/WikiPageHeader';
import WikiLanguageSwitcher from '@/components/wiki/WikiLanguageSwitcher';
import MarkdownRenderer from '@/components/wiki/MarkdownRenderer';
import WikiToc from '@/components/wiki/WikiToc';

export default async function WikiDetailPage({ params, searchParams }: WikiRouteProps & {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const { language } = wikiQuery(await searchParams);
  const page = await fetchWikiPageDetail(slug, language);
  if (!page) return notFound();
  const { tree, headings } = parseWiki(page.content);

  return (
    <WikiFrame language={page.language}>
      <div className="grid grid-cols-12 gap-6">
        <div className="col-span-12 lg:col-span-9">
          <div className="flex items-center mb-2">
            <WikiLanguageSwitcher currentLanguage={page.language} translations={page.translations} />
          </div>
          <WikiPageHeader page={page} />
          <MarkdownRenderer
            tree={tree}
            className="prose dark:prose-invert max-w-none prose-base sm:prose-lg md:prose-xl lg:prose-2xl"
          />
        </div>
        <aside className="col-span-12 lg:col-span-3">
          <div className="sticky top-20">
            <WikiToc headings={headings} />
          </div>
        </aside>
      </div>
    </WikiFrame>
  );
}
