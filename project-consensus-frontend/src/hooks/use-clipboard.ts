import { useEffect, useState } from 'react';

export function useClipboard() {
  const [status, setStatus] = useState<'copied' | 'failed'>();

  useEffect(() => {
    if (!status) return;
    const timer = setTimeout(() => setStatus(undefined), status === 'copied' ? 2000 : 5000);
    return () => clearTimeout(timer);
  }, [status]);

  async function copy(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setStatus('copied');
    } catch {
      setStatus('failed');
    }
  }

  return { copy, isCopySuccess: status === 'copied', copyFailed: status === 'failed' };
}
