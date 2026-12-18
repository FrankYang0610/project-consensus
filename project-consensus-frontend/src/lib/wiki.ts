import type { LanguageCode, WikiPageQuery } from '@/types/wiki';

type QueryValue = string | string[] | undefined;

export interface WikiRouteProps {
  searchParams: Promise<Record<string, QueryValue>>;
}

function first(value: QueryValue) {
  return Array.isArray(value) ? value[0] : value;
}

export function wikiQuery(params: Record<string, QueryValue>): WikiPageQuery {
  const language = first(params.language);
  return {
    language: language === 'zh-CN' || language === 'zh-HK' || language === 'en' ? language : undefined,
    category: first(params.category),
    search: first(params.search),
    tags: Array.isArray(params.tags) ? params.tags.join(',') : params.tags,
  };
}

export function wikiPageHref(page: { slug: string; language: LanguageCode }) {
  return `/wiki/${encodeURIComponent(page.slug)}?language=${page.language}`;
}
