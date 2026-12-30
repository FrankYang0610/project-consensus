"use client";

import { UserAvatar } from "@/components/Avatar";
import Link from "next/link";
import { Heart, Reply, Trash2, Languages } from "lucide-react";

import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useI18n } from "@/hooks/use-i18n";
import { useApp } from "@/contexts/AppContext";
import { RichText } from '@/components/RichText';
import { translateCourseReviewReply } from "@/lib/api/course";
import { useTranslation } from "@/hooks/use-translation";

import ClientOnlyTime from "./ClientOnlyTime";

// Use shared type from central types to keep UI and data layer in sync
import type { CourseReviewReply } from "@/types";

export interface CourseReviewReplyCardProps {
  reply: CourseReviewReply;
  onLike: () => void;
  onReply: () => void;
  onDelete: () => void;
  pending: boolean;
  className?: string;
  replyToReply?: CourseReviewReply;  // The reply being replied to (if this is a nested reply)
}

/**
 * Course review reply card
 */
export function CourseReviewReplyCard({
  reply,
  onLike,
  onReply,
  onDelete,
  pending,
  className,
  replyToReply,
}: CourseReviewReplyCardProps) {
  const { t, language } = useI18n();
  const { user } = useApp();
  const { isTranslated, isTranslating, data: translatedReply, error: translateError, handleTranslate } = useTranslation(
    () => translateCourseReviewReply(reply.id, language),
    `${language}:${reply.id}:${reply.content}`,
  );

  const isOwner = user?.id === reply.author.id;
  const displayName = !reply.isAnonymous ? reply.author.name : isOwner
    ? t("common.anonymousWithId", { name: reply.author.name })
    : t("common.anonymous");

  if (reply.isDeleted) {
    return (
      <div className={cn("text-muted-foreground text-sm italic py-2", className)}>
        {t("comment.deleted")}
      </div>
    );
  }

  return (
    <Card className={cn("transition-all duration-200 hover:shadow-sm border-0 shadow-none py-2 gap-2", className)}>
      <CardContent className="px-2 py-0">
        <div className="flex items-start gap-2 group">
          {/* Avatar */}
          <div className="flex-shrink-0">
                <UserAvatar
                  name={reply.author.name} avatarUrl={reply.author.avatarUrl}
                  userId={reply.author.id} isAnonymous={reply.isAnonymous} size={28} className="size-7 text-xs"
                />
          </div>

          {/* Content */}
          <div className="flex-1 min-w-0">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 mb-0.5 wrap-anywhere">
              {reply.isAnonymous ? (
                <span className="font-medium text-sm text-muted-foreground">
                  {displayName}
                </span>
              ) : (
                <Link
                  prefetch={false}
                  href={`/user/${reply.author.id}`}
                  className="font-medium text-sm text-foreground group-hover:text-primary group-hover:underline underline-offset-2 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40"
                >
                  {displayName}
                </Link>
              )}
              {replyToReply && (
                <span className="text-xs text-muted-foreground">
                  {t("comment.replyTo") + " @" + (replyToReply.isAnonymous ? t("common.anonymous") : replyToReply.author.name)}
                </span>
              )}
              <ClientOnlyTime dateString={reply.createdAt} className="text-xs text-muted-foreground" />
            </div>

            {isTranslated && translateError ? (
              <p className="text-red-500 text-sm mb-0.5">{t(translateError)}</p>
            ) : (
              <RichText
                className="prose prose-zinc dark:prose-invert max-w-none text-sm leading-relaxed mb-0.5"
                content={isTranslated && translatedReply?.content ? translatedReply.content : reply.content}
              />
            )}

            {/* Actions */}
            <div className="flex flex-wrap items-center gap-2">
              <Button
                variant="ghost"
                size="sm"
                onClick={onLike}
                aria-label={t("common.like")}
                aria-pressed={!!reply.isLiked}
                disabled={pending}
                className={cn(
                  "h-7 px-1 text-xs",
                  reply.isLiked && "text-red-500 hover:text-red-600"
                )}
              >
                <Heart className={cn("w-3 h-3 mr-1", reply.isLiked && "fill-current")} />
                {reply.likes > 0 && reply.likes}
              </Button>

              <Button
                variant="ghost"
                size="sm"
                onClick={onReply}
                disabled={pending}
                className="h-7 px-1 text-xs"
              >
                <Reply className="w-3 h-3 mr-1" />
                {t("comment.reply")}
              </Button>

              <Button
                variant="ghost"
                size="sm"
                onClick={handleTranslate}
              className={cn(
                "h-7 px-1 text-xs",
                isTranslated
                  ? "text-primary hover:text-primary/90"
                  : "text-muted-foreground hover:text-foreground"
              )}
              >
                <Languages className={cn("w-3 h-3 mr-1", isTranslating && "animate-pulse")} />
                {isTranslating ? t("post.translating") : isTranslated ? t("comment.showOriginal") : t("comment.translate")}
              </Button>

              {isOwner && (
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={onDelete}
                  disabled={pending}
                  className="h-7 px-1 text-xs text-destructive hover:text-destructive"
                >
                  <Trash2 className="w-3 h-3 mr-1" />
                  {t("comment.delete")}
                </Button>
              )}
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

export default CourseReviewReplyCard;
