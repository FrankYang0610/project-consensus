"use client";

import * as React from "react";
import Link from "next/link";
import {
  ThumbsUp,
  MessageSquare,
  Edit3,
  Calendar,
  Plus,
  Trash2,
  Info,
  Languages,
} from "lucide-react";

import {
  Card,
  CardContent,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";
import { useI18n } from "@/hooks/use-i18n";
import { useApp } from "@/contexts/AppContext";
import { UserAvatar } from "@/components/Avatar";
import { StarRating } from "@/components/StarRating";
import { formatTerm, validateRating } from "@/lib/course-utils";
import { formatDateTimeDisplay } from "@/lib/time-utils";
import { RichText } from '@/components/RichText';
import { translateCourseReview } from "@/lib/api/course";
import { useTranslation } from "@/hooks/use-translation";
import type {
  CourseReview,
} from "@/types";

/**
 * 课程评价卡片组件属性 / Props for CourseReviewCard
 */
export interface CourseReviewCardProps {
  review: CourseReview;
  onLike: () => void;
  onToggleReplies: () => void;
  repliesExpanded: boolean;
  onCreateReply: () => void;
  onEdit: () => void;
  onDelete: () => void;
  pending: boolean;
  className?: string;
}

const AttributeItem = React.memo(({ label, value }: { label: string; value: string }) => {
  return (
    <div className="text-center p-3 rounded-lg bg-muted/50 hover:bg-muted/70 transition-colors">
      <div className="text-xs text-muted-foreground mb-2">
        {label || 'Unknown'}
      </div>
      <div className="font-semibold text-sm">
        {value || 'N/A'}
      </div>
    </div>
  );
});

AttributeItem.displayName = 'AttributeItem';



export function CourseReviewCard({
  review,
  onLike,
  onToggleReplies,
  repliesExpanded,
  onCreateReply,
  onEdit,
  onDelete,
  className,
  pending,
}: CourseReviewCardProps) {
  const { t, language } = useI18n();
  const { user } = useApp();
  const { isTranslated, isTranslating, data: translatedReview, error: translateError, handleTranslate } = useTranslation(
    () => translateCourseReview(review.id, language),
    `${language}:${review.id}:${review.updatedAt}`,
  );

  // Format dates with memoization for performance
  const createdAtFormatted = React.useMemo(() =>
    formatDateTimeDisplay(review.createdAt, language),
    [review.createdAt, language]
  );

  const updatedAtFormatted = React.useMemo(() =>
    review.updatedAt ? formatDateTimeDisplay(review.updatedAt, language) : null,
    [review.updatedAt, language]
  );

  // Memoize term formatting to avoid inline hook call
  const termElement = React.useMemo(() =>
    review.term ? (
      <>
        <span>•</span>
        <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-muted text-muted-foreground text-xs">
          {formatTerm(review.term, t)}
        </span>
      </>
    ) : null,
    [review.term, t]
  );

  // Derive display author name considering anonymity rules
  const isOwner = !!user && user.id === review.author.id;
  const displayName = !review.isAnonymous ? review.author.name : isOwner
    ? t('common.anonymousWithId', { name: review.author.name })
    : t('common.anonymous');


  return (
    <Card className={cn("overflow-hidden border-muted/30 shadow-none bg-background/50 backdrop-blur-sm gap-4 py-3", className)}>
      <CardContent className="space-y-4 pt-2 pb-4">
        {/* Header: Author Info and Rating in one row */}
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-start gap-3 flex-1 min-w-0 group">
            <UserAvatar
              name={displayName}
              avatarUrl={review.author.avatarUrl}
              userId={review.author.id}
              isAnonymous={review.isAnonymous}
            />
            <div className="flex flex-col gap-1 min-w-0 flex-1 wrap-anywhere">
              {review.isAnonymous ? (
                <div className="font-medium text-base">{displayName}</div>
              ) : (
                <Link
                  prefetch={false}
                  href={`/user/${review.author.id}`}
                  className="font-medium text-base group-hover:text-primary group-hover:underline underline-offset-2 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 w-fit"
                >
                  {displayName}
                </Link>
              )}
              <div className="flex items-center gap-2 text-sm text-muted-foreground flex-wrap">
                <Calendar className="w-4 h-4 shrink-0" />
                <span className="min-w-0">{createdAtFormatted}</span>
                {termElement}
              </div>
            </div>
          </div>
        </div>

        {/* Rating and Attributes in same row - only show when not onlyText */}
        {!review.onlyText && review.attributes && review.overallRating !== undefined && (
          <div className="flex flex-col lg:flex-row gap-4">
            {/* Overall Rating */}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 flex-shrink-0">
              <StarRating score10={review.overallRating} />
              <span className="text-xl font-bold">{validateRating(review.overallRating).toFixed(1)}</span>
              <span className="text-sm text-muted-foreground">/ 10</span>
              <span className="text-sm text-muted-foreground">
                {t("courses.review.overallRating")}
              </span>
            </div>

            {/* Four Dimensions Rating - flex to take remaining space */}
            <div className="flex-1">
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                <AttributeItem
                  label={t("courses.card.attributes.difficulty")}
                  value={t(`courses.card.adjectives.${review.attributes.difficulty}`)}
                />
                <AttributeItem
                  label={t("courses.card.attributes.workload")}
                  value={t(`courses.card.adjectives.${review.attributes.workload}`)}
                />
                <AttributeItem
                  label={t("courses.card.attributes.grading")}
                  value={t(`courses.card.adjectives.${review.attributes.grading}`)}
                />
                <AttributeItem
                  label={t("courses.card.attributes.gain")}
                  value={t(`courses.card.adjectives.${review.attributes.gain}`)}
                />
              </div>
            </div>
          </div>
        )}

        {/* Review Content (rich text, sanitized) */}
        <div className="px-4 py-3 rounded-lg bg-muted/30 border">
          {isTranslated && translateError ? (
            <p className="text-red-500 text-sm">{t(translateError)}</p>
          ) : (
            <RichText
              className="prose prose-zinc dark:prose-invert max-w-none text-sm leading-relaxed"
              content={isTranslated && translatedReview?.content ? translatedReview.content : review.content}
            />
          )}
        </div>

        {/* Actions and Stats */}
        <div className="flex flex-wrap items-center justify-between pt-2 border-t">
          <div className="flex flex-wrap items-center gap-1 sm:gap-3">
            {/* Like Button */}
            <Button
              variant="ghost"
              size="sm"
              className={cn(
                "gap-2 h-8 px-3",
                review.isLiked ? "text-red-500 hover:text-red-600" : "text-muted-foreground hover:text-foreground"
              )}
              onClick={onLike}
              aria-pressed={!!review.isLiked}
              aria-label={t("common.like")}
              disabled={pending}
            >
              <ThumbsUp className={cn("w-4 h-4", review.isLiked && "fill-current")} />
              <span className="text-sm">{review.likesCount}</span>
            </Button>

            {/* Reply Button */}
            <Button
              variant="ghost"
              size="sm"
              className={cn(
                "gap-2 h-8 px-3 text-muted-foreground",
                (review.repliesCount ?? 0) > 0 ? "hover:text-foreground cursor-pointer" : "cursor-default opacity-60"
              )}
              onClick={onToggleReplies}
              aria-expanded={repliesExpanded}
              disabled={!review.repliesCount}
            >
              <MessageSquare className="w-4 h-4" />
              <span className="text-sm">{t("courses.review.replies", { count: review.repliesCount ?? 0 })}</span>
            </Button>

            {/* Post Reply Button */}
            <Button
              variant="ghost"
              size="sm"
              className="gap-2 h-8 px-3 text-muted-foreground hover:text-foreground"
              onClick={onCreateReply}
              disabled={pending}
            >
              <Plus className="w-4 h-4" />
              <span className="text-sm">{t("comment.addComment")}</span>
            </Button>

            {/* Translate Button */}
            <Button
              variant="ghost"
              size="sm"
              className={cn(
                "gap-2 h-8 px-3",
                isTranslated
                  ? "text-primary hover:text-primary/90"
                  : "text-muted-foreground hover:text-foreground"
              )}
              onClick={handleTranslate}
            >
              <Languages className={cn("w-4 h-4", isTranslating && "animate-pulse")} />
              <span className="text-sm">
                {isTranslating ? t("post.translating") : isTranslated ? t("comment.showOriginal") : t("comment.translate")}
              </span>
            </Button>

            {/* Owner actions: Edit / Delete */}
            {isOwner && (
              <>
                <Button
                  variant="ghost"
                  size="sm"
                  className="gap-2 h-8 px-3 text-muted-foreground hover:text-foreground"
                  onClick={onEdit}
                  disabled={pending}
                >
                  <Edit3 className="w-4 h-4" />
                  <span className="text-sm">{t("courses.review.edit")}</span>
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  className="gap-2 h-8 px-3 text-destructive hover:text-destructive/90"
                  onClick={onDelete}
                  disabled={pending}
                >
                  <Trash2 className="w-4 h-4" />
                  <span className="text-sm">{t("courses.review.delete")}</span>
                </Button>
              </>
            )}
          </div>

          {/* Time info: show both created and updated if edited */}
          {/* Mobile: Info button */}
          <DropdownMenu>
            <DropdownMenuTrigger asChild className="sm:hidden">
              <button className="inline-flex items-center justify-center h-7 w-7 rounded-md hover:bg-muted transition-colors text-muted-foreground">
                <Info className="w-4 h-4" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="p-3 space-y-1.5 min-w-[200px]">
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <Calendar className="w-3.5 h-3.5 shrink-0" />
                <span>{t("courses.review.createdAt", { date: createdAtFormatted })}</span>
              </div>
              {review.isEdited && updatedAtFormatted && (
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Edit3 className="w-3.5 h-3.5 shrink-0" />
                  <span>{t("courses.review.updatedAt", { date: updatedAtFormatted })}</span>
                </div>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
          {/* Desktop: Full text */}
          <div className="hidden sm:flex items-center gap-2 text-xs text-muted-foreground flex-wrap">
            <span>{t("courses.review.createdAt", { date: createdAtFormatted })}</span>
            {review.isEdited && updatedAtFormatted && (
              <>
                <span>•</span>
                <span>{t("courses.review.updatedAt", { date: updatedAtFormatted })}</span>
              </>
            )}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

export default CourseReviewCard;
