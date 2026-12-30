"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { Users, BookOpen, CalendarDays, Building2 } from "lucide-react";

import {
  Card,
  CardContent,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { cn } from "@/lib/utils";
import { useI18n } from "@/hooks/use-i18n";
import { StarRating } from "@/components/StarRating";
import { canReviewCourse, formatPreviewTerm, validateRating } from "@/lib/course-utils";
import { formatDateTimeDisplay } from "@/lib/time-utils";
import type { SemesterKey, TeacherInfo } from "@/types";

/**
 * 课程预览卡片组件属性 / Props for CoursePreviewCard
 */
export interface CoursePreviewCardProps {
  courseId: string;
  subjectCode: string;
  title: string;
  level?: string;
  term: {
    year: number;
    semester: SemesterKey;
  };
  terms?: Array<{
    year: number;
    semester: SemesterKey;
  }>;
  rating: {
    score: number; // 0.0 - 10.0
    reviewsCount: number;
  };
  attributes: {
    difficulty: 'veryEasy' | 'easy' | 'medium' | 'hard' | 'veryHard' | null;
    workload: 'light' | 'moderate' | 'heavy' | 'veryHeavy' | null;
    grading: 'lenient' | 'balanced' | 'strict' | 'killer' | null;
    gain: 'low' | 'decent' | 'high' | null;
  };
  // Updated to align with backend: [{ id, name, avatarUrl? }]
  teachers?: TeacherInfo[];
  department?: string;
  lastUpdated?: string | Date;
  href?: string; // optional override; otherwise computed from courseId
  className?: string;
}

/**
 * Attribute row with label and pill value
 */
function AttributeItem({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col @min-[23rem]/course:flex-row items-center gap-1 text-sm">
      <span className="text-muted-foreground text-xs @min-[23rem]/course:text-sm">{label}</span>
      <span className="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-secondary text-secondary-foreground whitespace-nowrap shrink-0">
        {value}
      </span>
    </div>
  );
}

/**
 * Meta row for teacher/department with fixed icon, non-truncating label and two-line value
 */
function MetaItem({ label, value, icon }: { label: string; value: string; icon?: ReactNode }) {
  return (
    <div className="flex items-center gap-2 text-sm min-w-0">
      {icon && (
        <span className="shrink-0 text-muted-foreground inline-flex items-center">{icon}</span>
      )}
      <span className="text-muted-foreground whitespace-nowrap shrink-0">{label}</span>
      <span className="min-w-0 wrap-anywhere line-clamp-2">{value}</span>
    </div>
  );
}

export function CoursePreviewCard({
  courseId,
  subjectCode,
  title,
  level,
  term,
  terms,
  rating,
  attributes,
  teachers,
  department,
  lastUpdated,
  href,
  className,
}: CoursePreviewCardProps) {
  const { t, language } = useI18n();
  const termText = formatPreviewTerm(term, terms, t);
  const safeRating = validateRating(rating.score);
  const reviewsText = t("courses.card.rating.reviews", { count: rating.reviewsCount });
  const formattedLastUpdated = lastUpdated && formatDateTimeDisplay(lastUpdated, language);

  const TitleBlock = (
    <CardHeader className="pb-0">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 w-full">
          <CardTitle className="text-base">
            <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-secondary text-secondary-foreground text-xs font-medium shrink-0">
                {subjectCode}
              </span>
              <span className="wrap-anywhere leading-snug">{title}</span>
              <span className="text-muted-foreground text-sm shrink-0">({termText})</span>
            </span>
          </CardTitle>
        </div>
      </div>
    </CardHeader>
  );

  const ContentBlock = !canReviewCourse(level) ? (
    <CardContent className="pt-0 text-sm text-muted-foreground">{t("courses.detail.transferCredit")}</CardContent>
  ) : (
    <CardContent className="pt-0">
      <div className="flex flex-col gap-3">
        {/* Rating Row */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          {safeRating > 0 ? (
            <div className="flex items-center gap-2">
              <StarRating score10={rating.score} />
              <span className="text-sm font-medium">{safeRating.toFixed(1)}</span>
              <span className="text-xs text-muted-foreground whitespace-nowrap">/ 10</span>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <span className="text-sm text-muted-foreground">{t("courses.card.rating.noRating")}</span>
            </div>
          )}
          <div className="flex items-center gap-1 text-xs text-muted-foreground">
            <Users className="w-3.5 h-3.5" />
            <span>{reviewsText}</span>
          </div>
        </div>

        {/* Attributes + Meta Grid */}
        <div className="grid grid-cols-2 @min-[36rem]/course:grid-cols-[1fr_1fr_1.4fr] gap-3">
          <div className="space-y-3">
            <AttributeItem
              label={t("courses.card.attributes.difficulty")}
              value={t(`courses.card.adjectives.${attributes.difficulty || 'unknown'}`)}
            />
            <AttributeItem
              label={t("courses.card.attributes.workload")}
              value={t(`courses.card.adjectives.${attributes.workload || 'unknown'}`)}
            />
          </div>
          <div className="space-y-3">
            <AttributeItem
              label={t("courses.card.attributes.grading")}
              value={t(`courses.card.adjectives.${attributes.grading || 'unknown'}`)}
            />
            <AttributeItem
              label={t("courses.card.attributes.gain")}
              value={t(`courses.card.adjectives.${attributes.gain || 'unknown'}`)}
            />
          </div>
          <div className="col-span-2 space-y-3 @min-[36rem]/course:col-span-1">
            {teachers && teachers.length > 0 && (
              <MetaItem
                label={t("courses.card.labels.teachers")}
                value={teachers.map(t => t.name).join(", ")}
                icon={<BookOpen className="w-3.5 h-3.5" />}
              />
            )}
            {department && (
              <MetaItem
                label={t("courses.card.labels.department")}
                value={department}
                icon={<Building2 className="w-3.5 h-3.5" />}
              />
            )}
          </div>
        </div>
      </div>
    </CardContent>
  );

  const FooterBlock = formattedLastUpdated ? (
    <CardFooter className="pt-4 md:pt-5">
      <div className="flex items-center justify-end w-full gap-2 text-xs text-muted-foreground">
        <CalendarDays className="w-3.5 h-3.5" />
        {t("courses.card.lastUpdated", { date: formattedLastUpdated })}
      </div>
    </CardFooter>
  ) : null;
  // optional override using href; otherwise computed from courseId
  const computedHref = href ?? (courseId ? `/courses/${courseId}` : undefined);

  const CardInner = (
    <Card className={cn("@container/course hover:shadow-md transition-shadow duration-200 gap-1 py-4", computedHref && "cursor-pointer", className)}>
      {TitleBlock}
      {ContentBlock}
      {FooterBlock}
    </Card>
  );

  return computedHref ? (
    <Link prefetch={false} href={computedHref} className="block">
      {CardInner}
    </Link>
  ) : (
    CardInner
  );
}

export default CoursePreviewCard;
