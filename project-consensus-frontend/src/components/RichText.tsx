import { memo } from 'react';
import { sanitizeHtml } from '@/lib/rich-text';

type Props = { content: string; className: string };

// Likes, reply counts and menu state can change without changing the HTML.
export const RichText = memo(function RichText({ content, className }: Props) {
  return <div className={className} dangerouslySetInnerHTML={{ __html: sanitizeHtml(content) }} />;
});
