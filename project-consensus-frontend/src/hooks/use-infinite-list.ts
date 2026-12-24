import { useCallback, useEffect, useEffectEvent, useReducer, useState, type SetStateAction } from 'react';
import type { PaginatedResponse } from '@/types';

type Page<T> = Pick<PaginatedResponse<T>, 'results' | 'next' | 'count'>;

interface Options<T, P> {
  params: P;
  pageFetcher: (args: P & { page: number; pageSize: number }, init: RequestInit) => Promise<Page<T>>;
  pageSize: number;
  dedupeKey: (item: T) => string;
  sortFn?: (a: T, b: T) => number;
  enabled?: boolean;
  cacheKey?: string; // Public lists only. Private results never leave the component.
}

interface ListState<T> {
  key: string;
  items: T[];
  nextPage: number | null;
  totalCount: number | null;
  loading: boolean;
  error: boolean;
}

// Keep just the last public list in memory for back navigation. Never persist
// profiles or search history in browser storage.
let lastList: { key: string; state: ListState<unknown>; scrollY: number; expires: number } | undefined;

function firstPage<T>(key: string, enabled: boolean): ListState<T> {
  return { key, items: [], nextPage: 1, totalCount: null, loading: enabled, error: false };
}

export function useInfiniteList<T, P>(options: Options<T, P>) {
  const { params, pageFetcher, pageSize, dedupeKey, sortFn, enabled = true, cacheKey } = options;
  const [revision, reload] = useReducer((value: number) => value + 1, 0);
  const key = JSON.stringify([cacheKey, enabled, pageSize, params, revision]);
  const [snapshot] = useState(() => cacheKey && lastList?.key === key && lastList.expires > Date.now()
    ? lastList : undefined);
  const [state, setState] = useState(() =>
    (snapshot?.state as ListState<T> | undefined) ?? firstPage<T>(key, enabled));
  const [loader, loaderRef] = useState<HTMLDivElement | null>(null);

  if (state.key !== key) setState(firstPage<T>(key, enabled));

  useEffect(() => {
    if (snapshot) window.scrollTo(0, snapshot.scrollY);
  }, [snapshot]);

  const saveList = useEffectEvent(() => {
    if (cacheKey && state.items.length && !state.error) {
      lastList = {
        key,
        state: { ...state, loading: false },
        scrollY: window.scrollY,
        expires: Date.now() + 300_000,
      };
    }
  });
  useEffect(() => () => saveList(), []);

  const setItems = useCallback((update: SetStateAction<T[]>) => {
    setState(prev => prev.key !== key ? prev : {
      ...prev,
      items: typeof update === 'function' ? update(prev.items) : update,
    });
  }, [key]);
  const loadMore = useCallback(() => {
    if (!enabled) return;
    setState(prev => prev.key === key && prev.nextPage && !prev.loading ? { ...prev, loading: true, error: false } : prev);
  }, [enabled, key]);

  const fetchPage = useEffectEvent((page: number, signal: AbortSignal) =>
    pageFetcher({ ...params, page, pageSize }, { signal }));

  const appendPage = useEffectEvent((page: number, data: Page<T>) => {
    setState(prev => {
      if (prev.key !== key) return prev;
      const seen = new Set(prev.items.map(dedupeKey));
      const items = [...prev.items];
      for (const item of data.results) {
        const id = dedupeKey(item);
        if (seen.has(id)) continue;
        seen.add(id);
        items.push(item);
      }
      return {
        key, items: sortFn ? items.sort(sortFn) : items,
        totalCount: data.count, nextPage: data.next ? page + 1 : null,
        loading: false, error: false,
      };
    });
  });

  const { nextPage, loading, error } = state;
  useEffect(() => {
    if (!loading || !nextPage) return;
    const controller = new AbortController();
    const { signal } = controller;
    fetchPage(nextPage, signal).then(
      data => { if (!signal.aborted) appendPage(nextPage, data); },
      () => { if (!signal.aborted) setState(prev => ({ ...prev, loading: false, error: true })); },
    );
    return () => controller.abort();
  }, [key, nextPage, loading]);

  const hasMore = nextPage !== null && nextPage > 1;
  useEffect(() => {
    if (!loader || !hasMore || loading || error) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) loadMore();
    }, { rootMargin: '200px 0px' });
    observer.observe(loader);
    return () => observer.disconnect();
  }, [loader, hasMore, loading, error, loadMore]);

  return {
    items: state.items, totalCount: state.totalCount, setItems, hasMore, nextPage, loading,
    error, loaderRef, loadMore, reload,
  };
}
