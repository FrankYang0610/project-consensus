"use client";

import * as React from "react";
import Link from "next/link";
import { PreviewLikeButton } from "@/components/PreviewLikeButton";
import {
  ThumbsUp,
  BookOpen,
} from "lucide-react";

import {
  Card,
  CardContent,
} from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { useI18n } from "@/hooks/use-i18n";
import { useApp } from "@/contexts/AppContext";
import { UserAvatar } from "@/components/Avatar";
import { StarRating } from "@/components/StarRating";
import { formatTerm, validateRating } from "@/lib/course-utils";
import { formatDateTimeDisplay } from "@/lib/time-utils";
import { stripHtmlTags } from "@/lib/html-utils";
import type { CourseReview } from "@/types";

/**
 * Props for CourseReviewPreviewCard component
 * Simplified review card specifically designed for the latest reviews page
 */
export interface CourseReviewPreviewCardProps {
  review: CourseReview;
  onLike?: (id: string) => Promise<void>;
  className?: string;
  /**
   * Compact meta layout for homepage carousel:
   * hide avatar, author name and date, only show term + rating.
   */
  compactMeta?: boolean;
}

/**
 * Attribute display component for course attributes (compact version)
 */
const AttributeItem = React.memo(({ label, value }: { label: string; value: string }) => {
  return (
    <div className="text-center px-2 py-1.5 rounded-md bg-muted/40 hover:bg-muted/60 transition-colors">
      <div className="text-xs text-muted-foreground mb-0.5">
        {label || 'Unknown'}
      </div>
      <div className="font-semibold text-xs">
        {value || 'N/A'}
      </div>
    </div>
  );
});

AttributeItem.displayName = 'AttributeItem';

/**
 * CourseReviewPreviewCard component - specifically designed for the latest reviews page
 * Simplified design with clickable card that navigates to specific review in course details
 */
export function CourseReviewPreviewCard({
  review,
  onLike,
  className,
  compactMeta = false,
}: CourseReviewPreviewCardProps) {
  const { t, language } = useI18n();
  const { user } = useApp();
  const imagePlaceholder = t("common.imagePlaceholder");

  // Format dates with memoization for performance
  const createdAtFormatted = React.useMemo(() =>
    formatDateTimeDisplay(review.createdAt, language),
    [review.createdAt, language]
  );

  const updatedAtFormatted = React.useMemo(() =>
    review.updatedAt ? formatDateTimeDisplay(review.updatedAt, language) : null,
    [review.updatedAt, language]
  );

  // Memoize term formatting
  const termElement = React.useMemo(() =>
    review.term ? (
      <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-muted/50 text-muted-foreground text-xs">
        {formatTerm(review.term, t)}
      </span>
    ) : null,
    [review.term, t]
  );

  // Derive display author name considering anonymity rules
  const isOwner = !!user && user.id === review.author.id;
  const displayName = !review.isAnonymous ? review.author.name : isOwner
    ? t('common.anonymousWithId', { name: review.author.name })
    : t('common.anonymous');

  const courseDisplayName = review.courseSubjectCode && review.courseTitle
    ? `${review.courseSubjectCode} ${review.courseTitle}`
    : review.courseSubjectCode || review.courseTitle || t('courses.latestReviews.course');

  // Navigation URL
  const reviewUrl = `/courses/${review.courseId}#review-${review.id}`;

  return (
    <Card
      className={cn(
        "@container/review relative overflow-hidden border-muted/30 shadow-sm hover:shadow-md transition-all duration-200 bg-background/50 backdrop-blur-sm cursor-pointer group",
        "hover:border-primary/30",
        "py-5",
        className
      )}
    >
      <CardContent className="space-y-3 px-4">
        {/* Course information header */}
        <div
          className={cn(
            "flex items-center gap-3",
            !compactMeta && "pb-3 border-b border-muted/30"
          )}
        >
          <div className="flex items-center gap-2 min-w-0 flex-1">
            <div className="flex-shrink-0 p-1.5 rounded-md bg-primary/10 group-hover:bg-primary/20 transition-colors">
              <BookOpen className="w-4 h-4 text-primary" />
            </div>
            <div className="min-w-0 flex-1">
              <h3 className="font-semibold text-sm text-foreground group-hover:text-primary transition-colors line-clamp-2 wrap-anywhere">
                <Link prefetch={false} href={reviewUrl} className="after:absolute after:inset-0">
                  {courseDisplayName}
                </Link>
              </h3>
            </div>
          </div>
        </div>

        {/* Author information and rating */}
        <div className={cn("flex items-start justify-between gap-2", !compactMeta && "flex-col @min-[24rem]/review:flex-row")}>
          {compactMeta ? (
            <div className="flex items-center gap-2 text-xs text-muted-foreground flex-wrap min-w-0 flex-1">
              {termElement}
            </div>
          ) : (
            <div className="relative flex items-center gap-2 min-w-0 flex-1 group/author">
              <UserAvatar
                name={displayName}
                avatarUrl={review.author.avatarUrl}
                userId={review.author.id}
                isAnonymous={review.isAnonymous}
              />
              <div className="flex flex-col gap-1 min-w-0 flex-1">
                {review.isAnonymous ? (
                  <div className="font-medium text-sm truncate">{displayName}</div>
                ) : (
                  <Link
                    prefetch={false}
                    href={`/user/${review.author.id}`}
                    className="font-medium text-sm group-hover/author:text-primary group-hover/author:underline underline-offset-2 transition-colors truncate"
                  >
                    {displayName}
                  </Link>
                )}
                <div className="flex items-center gap-2 text-xs text-muted-foreground flex-wrap">
                  <span className="min-w-0">
                    {review.isEdited && updatedAtFormatted
                      ? t("courses.review.updatedAt", { date: updatedAtFormatted })
                      : t("courses.review.createdAt", { date: createdAtFormatted })
                    }
                  </span>
                  {termElement && (
                    <>
                      <span className="hidden @min-[24rem]/review:inline">•</span>
                      {termElement}
                    </>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* Rating display */}
          {!review.onlyText && review.overallRating !== undefined && (
            <div className="flex items-center gap-2 flex-shrink-0">
              <StarRating score10={review.overallRating} compact />
              <span className="text-sm font-bold text-foreground">
                {validateRating(review.overallRating).toFixed(1)}
              </span>
            </div>
          )}
        </div>

        {/* Four evaluation attributes */}
        {!review.onlyText && review.attributes && (
          <div className="grid grid-cols-2 @min-[22rem]/review:grid-cols-4 gap-2">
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
        )}

        {/* Review content preview + like button on the right (hidden in compact mode) */}
        <div className="rounded-md bg-muted/20 border border-muted/30 p-3">
          <div className="flex items-start justify-between gap-3">
            <div className="flex-1 min-w-0">
              <p className="text-sm leading-relaxed line-clamp-2 wrap-anywhere">
                {stripHtmlTags(review.content, imagePlaceholder)}
              </p>
            </div>
            {!compactMeta && onLike && <PreviewLikeButton icon={ThumbsUp} item={review} onLike={onLike} />}
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

export default CourseReviewPreviewCard;
