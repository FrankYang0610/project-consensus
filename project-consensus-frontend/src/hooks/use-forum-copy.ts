import { useState, type MouseEvent } from 'react';
import { useClipboard } from '@/hooks/use-clipboard';
import { useI18n } from '@/hooks/use-i18n';
import { forumClipboardText } from '@/lib/html-utils';
import type { ForumPost, ForumPostComment } from '@/types/forum';

export function useForumCopy(item: ForumPost | ForumPostComment) {
  const { t } = useI18n();
  const [isDropdownOpen, setIsDropdownOpen] = useState(false);
  const { copy, isCopySuccess, copyFailed } = useClipboard();

  async function handleCopyText(event: MouseEvent) {
    event.preventDefault();
    event.stopPropagation();
    setIsDropdownOpen(false);
    await copy(forumClipboardText(item, t('common.anonymous')));
  }

  return { isDropdownOpen, setIsDropdownOpen, handleCopyText, isCopySuccess, copyFailed };
}
