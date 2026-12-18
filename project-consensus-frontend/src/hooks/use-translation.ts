'use client';

import { useState } from 'react';
import { HttpError } from '@/lib/api/api-utils';

function translationError(error: unknown): string {
  if (error instanceof HttpError) {
    switch (error.status) {
      case 400: return 'translation.unsupportedLanguage';
      case 404: return 'translation.notFound';
      case 413: return 'translation.tooLong';
      case 429: return 'translation.rateLimited';
    }
  }
  return 'translation.serviceUnavailable';
}

type Translation<T> = {
  key: string;
  data?: T;
  error?: string;
  pending?: boolean;
  visible?: boolean;
};

export function useTranslation<T>(fetchTranslation: () => Promise<T>, key: string) {
  const [state, setState] = useState<Translation<T>>({ key });
  if (state.key !== key) setState({ key });

  async function handleTranslate() {
    if (state.visible || state.data) {
      setState({ key, data: state.data, visible: !state.visible });
      return;
    }
    const pending = { key, pending: true };
    setState(pending);
    try {
      const data = await fetchTranslation();
      setState(current => current === pending ? { key, data, visible: true } : current);
    } catch (err) {
      setState(current => current === pending ? { key, error: translationError(err), visible: true } : current);
    }
  }

  return {
    isTranslated: !!state.visible,
    isTranslating: !!state.pending,
    data: state.data,
    error: state.error,
    handleTranslate,
  };
}
