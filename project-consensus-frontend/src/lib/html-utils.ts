import type { ForumPost, ForumPostComment } from '@/types/forum';
import { decodeHTML } from 'entities/decode';

// Text previews are rendered as React text nodes, never as HTML.
export function stripHtmlTags(html: string, imagePlaceholder?: string) {
  const text = imagePlaceholder
    ? html.replace(/<img\b[^>]*>/gi, () => imagePlaceholder)
    : html;
  return decodeHTML(text.replace(/<[^>]*>/g, '')).trim();
}

export function truncateHtmlContent(html: string, maxLength = 150, imagePlaceholder?: string) {
  const text = stripHtmlTags(html, imagePlaceholder);
  return text.length > maxLength ? text.slice(0, maxLength) + '...' : text;
}

export function forumClipboardText(item: ForumPost | ForumPostComment, anonymousLabel: string) {
  const author = item.isAnonymous ? anonymousLabel : item.author.name;
  const body = stripHtmlTags(item.content.replace(/<br\s*\/?>|<\/(p|li|h[1-6])>/gi, '\n'));
  const title = 'title' in item ? item.title + '\n\n' : '';
  return `${title}${body}\n\n- ${author}`;
}
