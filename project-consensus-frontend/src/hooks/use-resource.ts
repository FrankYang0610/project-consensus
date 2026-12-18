import { useEffect, useEffectEvent, useState } from 'react';

type Result<T> = { key: string; data: T; error: false } | { key: string; data?: never; error: true };

/** Read one resource. A null key means no request. A changed key cancels the previous read. */
export function useResource<T>(key: string | null, request: (init: RequestInit) => Promise<T>) {
  const [result, setResult] = useState<Result<T>>();
  const fetchData = useEffectEvent(request);
  // A disabled resource must not reuse the last response when re-enabled.
  if (result && result.key !== key) setResult(undefined);
  const current = result?.key === key ? result : undefined;
  const loading = key !== null && !current;

  useEffect(() => {
    if (!loading || key === null) return;
    const controller = new AbortController();
    const { signal } = controller;
    fetchData({ signal }).then(
      data => { if (!signal.aborted) setResult({ key, data, error: false }); },
      () => { if (!signal.aborted) setResult({ key, error: true }); },
    );
    return () => controller.abort();
  }, [key, loading]);

  return {
    data: current?.data,
    loading,
    error: current?.error === true,
    retry: () => setResult(undefined),
  };
}
