'use client';

import dynamic from 'next/dynamic';
import { memo } from 'react';

type Props = { content: string; className: string };

// Reviews and posts arrive after hydration. Keep jsdom out of server route loading.
const SanitizedText = dynamic<Props>(async () => {
  const { sanitizeHtml } = await import('@/lib/rich-text');
  return function SanitizedText({ content, className }: Props) {
    return <div className={className} dangerouslySetInnerHTML={{ __html: sanitizeHtml(content) }} />;
  };
}, { ssr: false });

export const RichText = memo(SanitizedText);
