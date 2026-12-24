import { stripHtmlTags } from './html-utils';

/**
 * Get localized labels for search result types
 * @param t - Translation function
 * @returns Object mapping search types to localized labels
 */
export function getSearchTypeLabels(t: (key: string) => string): Record<string, string> {
  return {
    course: t('search.types.course'),
    forum_post: t('search.types.forum_post'),
    forum_comment: t('search.types.forum_comment'),
    course_review: t('search.types.course_review'),
    wiki: t('search.types.wiki'),
    teacher: t('search.types.teacher'),
    user: t('search.types.user')
  };
}

/**
 * Get localized label for search result type
 * @param type - Search result type
 * @param t - Translation function
 * @returns Localized type label
 */
export function getSearchTypeLabel(type: string, t: (key: string) => string): string {
  const labels = getSearchTypeLabels(t);
  return labels[type] || type;
}

/**
 * Build localized title for search results based on metadata
 * @param title - Raw title from backend
 * @param metadata - Result metadata containing title_template if needed
 * @param t - Translation function
 * @returns Localized title
 */
export function buildSearchResultTitle(
  title: string, 
  metadata: Record<string, string | number | null | undefined>, 
  t: (key: string, params?: Record<string, string | number>) => string
): string {
  const titleTemplate = metadata.title_template;

  // Use title template from backend to build localized title
  if (titleTemplate === 'commentOn') {
    return `${t('search.commentOn')}: ${title}`;
  }

  if (titleTemplate === 'reviewOn') {
    return `${t('search.reviewOn')}: ${title}`;
  }

  // For regular titles, return as-is
  return title;
}

/**
 * Translate author name for anonymous users
 * @param author - Raw author name from backend
 * @param t - Translation function
 * @returns Translated author name
 */
export function translateAuthorName(author: string, t: (key: string) => string): string {
  if (author === 'Anonymous') {
    return t('common.anonymous');
  }
  return author;
}

/**
 * Strip HTML tags and return plain text (SSR-safe)
 * Uses the existing html-utils stripHtmlTags function
 */
export function stripHtml(html: string): string {
  return stripHtmlTags(html);
}

/**
 * Validation result for search queries
 */
export type SearchQueryValidationResult =
  | { isValid: true; sanitizedValue: string }
  | { isValid: false; error: string };

// The URL parameter is plain text. Never turn punctuation into HTML entities.
export function validateSearchQuery(query: string): SearchQueryValidationResult {
  const value = query.trim().replace(/\s+/gu, ' ');
  if (!value) return { isValid: false, error: 'Search query cannot be empty' };
  if (Array.from(value).length > 500) {
    return { isValid: false, error: 'Search query cannot exceed 500 characters' };
  }
  if (!/[\p{L}\p{N}]/u.test(value)) {
    return { isValid: false, error: 'Search query must contain letters or numbers' };
  }
  return { isValid: true, sanitizedValue: value };
}

export interface TextPart {
  text: string;
  isHighlighted: boolean;
}

/**
 * Split text into parts based on search query for highlighting
 * Returns an array of text parts that can be rendered by components
 * @param text - Text to split
 * @param query - Search query to highlight
 * @returns Array of text parts with highlight information
 */
export function getHighlightParts(text: string, query?: string): TextPart[] {
  if (!query || !text) {
    return [{ text, isHighlighted: false }];
  }
  
  // Escape special regex characters for safety
  const escapedQuery = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const parts = text.split(new RegExp(`(${escapedQuery})`, 'gi'));
  
  return parts.map(part => ({
    text: part,
    isHighlighted: part.toLowerCase() === query.toLowerCase()
  })).filter(part => part.text.length > 0); // Remove empty parts
}

