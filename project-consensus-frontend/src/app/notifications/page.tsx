"use client";

import * as React from "react";
import { useRouter } from "next/navigation";
import { useI18n } from "@/hooks/use-i18n";
import { useApp } from "@/contexts/AppContext";
import { SiteNavigation } from "@/components/SiteNavigation";
import { Button } from "@/components/ui/button";
import { SessionPrompt } from "@/components/SessionPrompt";
import { stripHtmlTags } from "@/lib/html-utils";
import { fetchNotifications, markRead, markAllRead, deleteRead } from "@/lib/api/notification";
import type { NotificationItem } from "@/types";
import { useInfiniteList } from "@/hooks/use-infinite-list";

export default function NotificationsPage() {
  const { t } = useI18n();
  const router = useRouter();
  const { user } = useApp();
  return (
    <div className="min-h-screen bg-background">
      <SiteNavigation showBackButton onBackClick={() => router.back()} />
      {user ? <Inbox key={user.id} /> : (
        <SessionPrompt title={t('notifications.title')} message={t('notifications.requireLogin')} />
      )}
    </div>
  );
}

function Inbox() {
  const { t } = useI18n();
  const router = useRouter();
  const [busy, setBusy] = React.useState(false);
  const [actionFailed, setActionFailed] = React.useState(false);

  const {
    items,
    setItems,
    loaderRef,
    hasMore,
    error: loadError,
    loading,
    reload,
    loadMore,
  } = useInfiniteList<NotificationItem, { unreadOnly?: boolean }>({
    pageFetcher: fetchNotifications,
    params: {},
    pageSize: 20,
    dedupeKey: (n) => String(n.id),
  });

  function navigateToTarget(n: NotificationItem) {
    if (n.courseId) {
      let hash = '';
      if (n.courseReviewReplyId) {
        hash = `#reply-${n.courseReviewReplyId}`;
      } else if (n.courseReviewId) {
        hash = `#review-${n.courseReviewId}`;
      }
      router.push(`/courses/${n.courseId}${hash}`);
      return;
    }
    if (n.forumPostId) {
      const hash = n.forumPostCommentId ? `#comment-${n.forumPostCommentId}` : '';
      router.push(`/post/${n.forumPostId}${hash}`);
    }
  }

  function notificationTitleText(n: NotificationItem) {
    if (!n.courseId && !n.forumPostId) return t('notifications.unavailable');
    const actor = n.actor && n.actor.id !== 'anonymous' ? n.actor.name : t('common.anonymous');
    const preview = stripHtmlTags(n.referencedContentPreview ?? '');
    return t([`notifications.messages.${n.type}`, 'notifications.messages.unknownType'], {
      actor, type: n.type, target: preview ? `"${preview}"` : '',
    }).trim();
  }

  const runAction = async (action: () => Promise<void>) => {
    setBusy(true);
    setActionFailed(false);
    try {
      await action();
    } catch {
      setActionFailed(true);
    } finally {
      setBusy(false);
    }
  };

  const handleMarkAllRead = () => runAction(async () => {
    await markAllRead();
    reload();
  });

  const handleDeleteRead = () => runAction(async () => {
    await deleteRead();
    // Deletion changes every subsequent page offset.
    reload();
  });

  const handleClickItem = (item: NotificationItem) => runAction(async () => {
    if (!item.isRead) {
      await markRead(item.id);
      setItems(prev => prev.map(n => n.id === item.id ? { ...n, isRead: true } : n));
    }
    navigateToTarget(item);
  });

  return (
    <main className="w-full py-8">
      <div className="max-w-3xl mx-auto px-4">
        <div className="flex flex-wrap gap-2 items-center justify-between mb-4">
          <h1 className="text-xl font-semibold">{t('notifications.title')}</h1>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={handleMarkAllRead} disabled={busy}>
              {t('notifications.markAllRead')}
            </Button>
            <Button variant="outline" size="sm" onClick={handleDeleteRead} disabled={busy}>
              {t('notifications.deleteRead')}
            </Button>
          </div>
        </div>

        {loadError && (
          <Button variant="outline" size="sm" onClick={loadMore}>
            {t('common.loadFailedRetry')}
          </Button>
        )}
        {actionFailed && <p role="alert">{t("auth.errorGeneric")}</p>}
        {loading && items.length === 0 && (
          <div className="text-sm text-muted-foreground">{t('common.loading')}</div>
        )}

        {!loading && !loadError && items.length === 0 && (
          <div className="text-sm text-muted-foreground">{t('notifications.empty')}</div>
        )}

        {items.length > 0 && (
          <>
            <div className="divide-y border rounded">
              {items.map((n) => (
                <button
                  key={n.id}
                  disabled={busy}
                  onClick={() => handleClickItem(n)}
                  className="w-full text-left p-4 hover:bg-accent transition-colors"
                >
                  <div className="flex items-start gap-3">
                    <div className="mt-1">
                      {!n.isRead && <span className="inline-block w-2 h-2 rounded-full bg-blue-600" />}
                    </div>
                    <div className="flex-1 min-w-0">
                      <div className="text-sm line-clamp-1">{notificationTitleText(n)}</div>
                      {n.contentPreview && (
                        <div className="text-sm text-muted-foreground mt-1 line-clamp-1">
                          &quot;{stripHtmlTags(n.contentPreview)}&quot;
                        </div>
                      )}
                      <div className="text-xs text-muted-foreground mt-1">{new Date(n.createdAt).toLocaleString()}</div>
                    </div>
                  </div>
                </button>
              ))}
            </div>

            {/* Infinite scroll sentinel & controls (handled by useInfiniteList) */}
            <div className="text-center pt-3">
              <div ref={loaderRef} className="h-6 w-full" aria-hidden="true" />
              {!hasMore && (
                <div className="text-xs text-muted-foreground mt-2">
                  {t('common.noMore')}
                </div>
              )}
            </div>
          </>
        )}
      </div>
    </main>
  );
}
