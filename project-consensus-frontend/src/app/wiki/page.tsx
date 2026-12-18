import WikiFrame from '@/components/wiki/WikiFrame';
import WikiPageList from '@/components/wiki/WikiPageList';
import { wikiQuery, type WikiRouteProps } from '@/lib/wiki';

export default async function WikiIndexPage({ searchParams }: WikiRouteProps) {
  const query = wikiQuery(await searchParams);

  return (
    <WikiFrame language={query.language}>
      <div className="mb-6">
        <h1 className="text-xl font-bold">Wiki</h1>
        <p className="text-sm text-neutral-600 dark:text-neutral-300">Browse knowledge base pages.</p>
      </div>
      <WikiPageList {...query} />
    </WikiFrame>
  );
}
