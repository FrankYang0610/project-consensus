import WikiCategoryList from '@/components/wiki/WikiCategoryList';
import WikiFrame from '@/components/wiki/WikiFrame';
import { wikiQuery, type WikiRouteProps } from '@/lib/wiki';

export default async function WikiCategoriesPage({ searchParams }: WikiRouteProps) {
  const { language } = wikiQuery(await searchParams);
  return (
    <WikiFrame language={language}>
      <h1 className="mb-6 text-xl font-bold">Categories</h1>
      <WikiCategoryList language={language} />
    </WikiFrame>
  );
}
