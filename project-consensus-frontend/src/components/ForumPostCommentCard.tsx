"use client";

import { ForumAuthor } from "@/components/ForumAuthor";
import { useForumCopy } from "@/hooks/use-forum-copy";
import { UserAvatar } from "@/components/Avatar";
import * as React from "react";
import { Heart, Reply, MoreHorizontal, Trash2, Languages, FileText, Check } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

import { useI18n } from "@/hooks/use-i18n";
import { RichText } from '@/components/RichText';
import { cn } from "@/lib/utils";
import type { ForumPostComment } from "@/types/forum";
import { stripHtmlTags, truncateHtmlContent } from "@/lib/html-utils";
import { useInfiniteList } from "@/hooks/use-infinite-list";
import { deleteForumComment, fetchForumComments, toggleLikeForumComment, translateForumPostComment } from "@/lib/api/forum-comment";
import { useTranslation } from "@/hooks/use-translation";

import ClientOnlyTime from "./ClientOnlyTime";
import { useApp } from "@/contexts/AppContext";

interface ForumPostCommentCardProps {
  comment: ForumPostComment;
  parentComment?: ForumPostComment;
  currentUserId?: string;
  loadedReplies?: ForumPostComment[];
  onChange: (comment: ForumPostComment) => void;
  onReply: () => void;
  onJump: (id: string) => void;
}

export function ForumPostCommentCard({
  comment, currentUserId, parentComment, loadedReplies = [], onReply, onChange, onJump,
}: ForumPostCommentCardProps) {
  const { t, language } = useI18n();
  const { isLoggedIn, openLoginModal } = useApp();
  const { isTranslated, isTranslating, data: translatedComment, error: translateError, handleTranslate } = useTranslation(
    () => translateForumPostComment(comment.id, language),
    `${language}:${comment.id}:${comment.content}`,
  );
  const { isDropdownOpen, setIsDropdownOpen, handleCopyText, isCopySuccess, copyFailed } = useForumCopy(comment);
  const [isDeleteDialogOpen, setIsDeleteDialogOpen] = React.useState(false);
  const [isRepliesOpen, setIsRepliesOpen] = React.useState(false);
  const [pending, setPending] = React.useState<"like" | "delete">();
  const [failed, setFailed] = React.useState(false);
  const repliesCount = comment.repliesCount ?? loadedReplies.length;
  const isDeleting = pending === "delete";

  async function handleLike() {
    if (!isLoggedIn) return openLoginModal();
    setPending("like");
    setFailed(false);
    try {
      onChange(await toggleLikeForumComment(comment.id));
    } catch {
      setFailed(true);
    } finally {
      setPending(undefined);
    }
  }

  async function handleDeleteConfirm() {
    setPending("delete");
    setFailed(false);
    try {
      await deleteForumComment(comment.id);
      onChange({ ...comment, content: "", isDeleted: true, author: { id: "", name: "" } });
    } catch {
      setFailed(true);
    } finally {
      setIsDeleteDialogOpen(false);
      setPending(undefined);
    }
  }

  return (
    <div id={`comment-${comment.id}`} className="py-2">
      <div className="flex items-start gap-3 group">
        {!comment.isDeleted && (
          <UserAvatar
            name={comment.author.name} avatarUrl={comment.author.avatar}
            userId={comment.author.id} isAnonymous={comment.isAnonymous} size={32} className="size-8 text-xs"
          />
        )}
        <div className="flex-1 min-w-0 overflow-hidden">
          <div className="flex items-center gap-2 mb-1 flex-wrap">
            <ForumAuthor item={comment} currentUserId={currentUserId} />
            <ClientOnlyTime dateString={comment.createdAt} className="text-xs text-muted-foreground" />
          </div>

          {/* Parent snippet under meta */}
          {parentComment && (
            <button
              type="button"
              onClick={() => onJump(parentComment.id)}
              className="mb-2 text-xs text-muted-foreground hover:text-foreground/80 cursor-pointer flex items-center gap-1 whitespace-nowrap overflow-hidden"
              title={parentComment.isDeleted ? t('comment.deleted') : stripHtmlTags(parentComment.content)}
            >
              <ForumAuthor item={parentComment} currentUserId={currentUserId} context="parent" />
              <span className="min-w-0 truncate">
                {parentComment.isDeleted ? t('comment.deleted') : stripHtmlTags(parentComment.content)}
              </span>
            </button>
          )}

          {comment.isDeleted ? (
            <div className="text-muted-foreground text-sm italic py-2">
              {t('comment.deleted')}
            </div>
          ) : isTranslated && translateError ? (
            <p className="text-red-500 text-sm mb-2">{t(translateError)}</p>
          ) : (
            <RichText
              className="prose prose-zinc dark:prose-invert max-w-none text-sm leading-relaxed mb-2 break-words overflow-wrap-anywhere"
              content={isTranslated && translatedComment?.content ? translatedComment.content : comment.content}
            />
          )}

          {!comment.isDeleted && (
            <div className="flex items-center gap-1 flex-wrap">
              <Button
                variant="ghost" size="sm" onClick={handleLike} disabled={!!pending}
                aria-label={t("common.like")} aria-pressed={!!comment.isLiked}
                className={cn("h-7 px-2 text-xs", comment.isLiked && "text-red-500 hover:text-red-600")}
              >
                <Heart className={cn("size-3", comment.isLiked && "fill-current")} />
                {comment.likesCount > 0 && comment.likesCount}
              </Button>
              <Button variant="ghost" size="sm" onClick={onReply} aria-label={t("comment.reply")} className="h-7 px-2 text-xs">
                <Reply className="size-3" />
                <span className="hidden sm:inline">{t("comment.reply")}</span>
              </Button>
              <Button
                variant="ghost" size="sm" onClick={handleTranslate}
                aria-label={isTranslated ? t("comment.showOriginal") : t("comment.translate")}
                className={cn("h-7 px-2 text-xs", isTranslated && "text-blue-500")}
              >
                <Languages className={cn("size-3", isTranslating && "animate-pulse")} />
                <span className="hidden sm:inline">
                  {isTranslating ? t("post.translating") : isTranslated ? t("comment.showOriginal") : t("comment.translate")}
                </span>
              </Button>
              <DropdownMenu open={isDropdownOpen} onOpenChange={setIsDropdownOpen}>
                <DropdownMenuTrigger asChild>
                  <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" aria-label={t("comment.more")}>
                    {isCopySuccess ? <Check className="size-3 text-green-600" /> : <MoreHorizontal className="size-3" />}
                    <span className="hidden sm:inline">{isCopySuccess ? t("comment.copied") : t("comment.more")}</span>
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem onClick={handleCopyText}>
                    <FileText className="size-4" />{t("comment.copyText")}
                  </DropdownMenuItem>
                  {currentUserId === comment.author.id && (
                    <DropdownMenuItem onSelect={() => setIsDeleteDialogOpen(true)} disabled={!!pending} className="text-destructive">
                      <Trash2 className="size-4" />{t("comment.delete")}
                    </DropdownMenuItem>
                  )}
                </DropdownMenuContent>
              </DropdownMenu>
              {(copyFailed || failed) && (
                <span role="alert" className="text-xs text-destructive">
                  {t(copyFailed ? "post.copyFailed" : "common.actionFailed")}
                </span>
              )}
            </div>
          )}
          {repliesCount > 0 && (
            <div className="mt-2 space-y-1 text-xs text-muted-foreground">
              {isRepliesOpen && (
                <ReplyPreviews
                  key={repliesCount} comment={comment} loaded={loadedReplies} total={repliesCount}
                  currentUserId={currentUserId} onJump={onJump}
                />
              )}
              <button className="underline-offset-2 hover:underline" onClick={() => setIsRepliesOpen(open => !open)}>
                {isRepliesOpen ? t("comment.hideReplies") : t("comment.showReplies", { count: repliesCount })}
              </button>
            </div>
          )}
        </div>
      </div>

      <Dialog open={isDeleteDialogOpen} onOpenChange={setIsDeleteDialogOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t('comment.deleteConfirm.title')}</DialogTitle>
            <DialogDescription>
              {t('comment.deleteConfirm.message')}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button
              variant="outline"
              onClick={() => setIsDeleteDialogOpen(false)}
              disabled={isDeleting}
            >
              {t('comment.deleteConfirm.cancel')}
            </Button>
            <Button
              variant="destructive"
              onClick={handleDeleteConfirm}
              disabled={isDeleting}
            >
              {isDeleting ? t('comment.deleting') : t('comment.deleteConfirm.confirm')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

const PREVIEW_SIZE = 5;

function ReplyPreviews({ comment, loaded, currentUserId, total, onJump }: {
  comment: ForumPostComment;
  loaded: ForumPostComment[];
  currentUserId?: string;
  total: number;
  onJump: (id: string) => void;
}) {
  const { t } = useI18n();
  const [showAll, setShowAll] = React.useState(false);
  const complete = loaded.length >= total;
  const { items, error, loading, hasMore, loadMore } = useInfiniteList({
    pageFetcher: fetchForumComments,
    params: { postId: comment.postId, replyTo: comment.id },
    pageSize: PREVIEW_SIZE,
    enabled: !complete,
    dedupeKey: row => row.id,
  });

  React.useEffect(() => {
    if (showAll && !complete && hasMore && !loading && !error) loadMore();
  }, [showAll, complete, hasMore, loading, error, loadMore]);

  // Loaded comments reflect local edits and deletions even when only part of a
  // reply thread has been paged into the main list.
  const current = new Map(loaded.map(row => [row.id, row]));
  const rows = complete
    ? (showAll ? loaded : loaded.slice(0, PREVIEW_SIZE))
    : items.map(row => current.get(row.id) ?? row);
  return (
    <>
      {rows.map(reply => (
        <button
          key={reply.id}
          className="flex items-baseline gap-1 w-full text-left hover:text-foreground"
          onClick={() => onJump(reply.id)}
          title={reply.isDeleted ? t("comment.deleted") : stripHtmlTags(reply.content)}
        >
          <ForumAuthor item={reply} currentUserId={currentUserId} context="reply" />
          <span className="min-w-0 flex-1 truncate">
            {reply.isDeleted ? t("comment.deleted") : truncateHtmlContent(reply.content, 80)}
          </span>
        </button>
      ))}
      {loading && <p role="status">{t("comment.loadingReplies")}</p>}
      {error && <button onClick={loadMore}>{t("common.loadFailedRetry")}</button>}
      {!showAll && !loading && !error && total > rows.length && (complete || hasMore) && (
        <button className="mr-3 hover:underline" onClick={() => setShowAll(true)}>
          {t("comment.loadRemaining", { count: total - rows.length })}
        </button>
      )}
    </>
  );
}
