"use client";

import * as React from "react";
import dynamic from "next/dynamic";
import { useRouter, useSearchParams } from "next/navigation";
import { Star, ChevronDown, EyeOff } from "lucide-react";

import { SiteNavigation } from "@/components/SiteNavigation";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Label } from "@/components/ui/label";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
} from "@/components/ui/dropdown-menu";
import { useI18n } from "@/hooks/use-i18n";
import { cn } from "@/lib/utils";
import { stripHtmlTags } from "@/lib/html-utils";
import { canReviewCourse, formatTerm, sortTerms } from "@/lib/course-utils";
import { fetchCourseById, createCourseReview, fetchCourseReviews, updateCourseReview } from "@/lib/api/course";
import { useResource } from "@/hooks/use-resource";
import type { Course, CourseReview } from "@/types";
import { useApp } from "@/contexts/AppContext";

// Rich text editor (CKEditor 5) is client-only
const RichTextEditor = dynamic(() => import("@/components/RichTextEditor"), { ssr: false });

type Attributes = NonNullable<CourseReview["attributes"]>;
type Difficulty = Attributes["difficulty"];
type Workload = Attributes["workload"];
type Grading = Attributes["grading"];
type Gain = Attributes["gain"];

const selectTriggerClass = "min-w-0 flex-1 justify-between gap-1 h-auto min-h-10 sm:min-h-9 md:max-w-56 whitespace-normal text-left";

const DimensionDropdown = <T extends string>({
  label,
  value,
  onChange,
  options,
  disabled
}: {
  label: string;
  value: T | undefined;
  onChange: (v: T) => void;
  options: Array<{ value: T; label: string }>;
  disabled?: boolean;
}) => {
  const { t } = useI18n();
  return (
  <div className="flex items-center gap-2">
    <Label className="text-sm text-muted-foreground w-20 shrink-0">{label}</Label>
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          role="combobox"
          disabled={disabled}
          className={selectTriggerClass}
        >
          <span className={cn(!value && "text-muted-foreground")}>{value ? options.find(o => o.value === value)?.label : t("courses.topbar.selectPlaceholder")}</span>
          <ChevronDown className="h-4 w-4 opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent className="w-56 p-0">
        <DropdownMenuRadioGroup value={value as string | undefined} onValueChange={(v) => onChange(v as T)}>
          {options.map((opt) => (
            <DropdownMenuRadioItem key={opt.value} value={opt.value}>
              {opt.label}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  </div>
  );
};

export default function CourseReviewCreatePage({ params }: { params: Promise<{ courseId: string }> }) {
  const { courseId } = React.use(params);
  const mode = useSearchParams().get("edit");
  const editing = mode === "1" || mode === "true";
  const { user, isLoading, openLoginModal } = useApp();
  const { t } = useI18n();

  React.useEffect(() => {
    if (!isLoading && !user) openLoginModal();
  }, [isLoading, user, openLoginModal]);

  return (
    <>
      <SiteNavigation />
      <main className="max-w-3xl mx-auto p-4 sm:py-8">
        {user ? (
          <ReviewEditor key={`${courseId}:${user.id}:${editing}`} courseId={courseId} editing={editing} />
        ) : !isLoading && <Button onClick={openLoginModal}>{t("auth.login")}</Button>}
      </main>
    </>
  );
}

function ReviewEditor({ courseId, editing }: { courseId: string; editing: boolean }) {
  const { t } = useI18n();
  const { data, loading, error, retry } = useResource(courseId, async init => {
    const [course, reviews] = await Promise.all([
      fetchCourseById(courseId, init),
      editing ? fetchCourseReviews({ courseId, page: 1, pageSize: 1, mine: true }, init) : null,
    ]);
    return { course, review: reviews?.results[0] };
  });

  if (loading) return <p role="status">{t("courses.reviewForm.loading")}</p>;
  if (error) return <Button onClick={retry}>{t("common.loadFailedRetry")}</Button>;
  if (!data?.course) return <p>{t("courses.detail.courseNotFound")}</p>;
  if (!canReviewCourse(data.course.level)) return <p role="status">{t("courses.detail.transferCredit")}</p>;
  if (editing && !data.review) return <p role="alert">{t("courses.reviewForm.missing")}</p>;
  const rosterNames = data.course.teachers?.filter(teacher => teacher.rosterOnly).map(teacher => teacher.name).join(" / ");
  return (
    <>
      <h1 className="text-2xl font-semibold mb-4">
        {t(editing ? "courses.reviewForm.editTitle" : "courses.reviewForm.title")}
      </h1>
      {rosterNames && (
        <p className="mb-4 text-sm text-muted-foreground">
          {t("teacher.rosterOnly")} · {rosterNames}
        </p>
      )}
      <ReviewForm course={data.course} review={data.review} />
    </>
  );
}

function ReviewForm({ course, review }: { course: Course; review?: CourseReview }) {
  const { t } = useI18n();
  const router = useRouter();
  const { courseId } = course;
  const isEditMode = Boolean(review);
  const [onlyText, setOnlyText] = React.useState(review?.onlyText ?? false);
  const [rating, setRating] = React.useState(review?.overallRating ?? 0);
  const [hoverRating, setHoverRating] = React.useState(0);
  const [difficulty, setDifficulty] = React.useState(review?.attributes?.difficulty);
  const [workload, setWorkload] = React.useState(review?.attributes?.workload);
  const [grading, setGrading] = React.useState(review?.attributes?.grading);
  const [gain, setGain] = React.useState(review?.attributes?.gain);
  const [content, setContent] = React.useState(review?.content ?? "");
  const [anonymous, setAnonymous] = React.useState(review?.isAnonymous ?? false);
  const [isSubmitting, setIsSubmitting] = React.useState(false);
  const [uploading, setUploading] = React.useState(false);
  const [saveFailed, setSaveFailed] = React.useState(false);
  const availableTerms = React.useMemo(
    () => sortTerms(course.terms?.length ? course.terms : [course.term]),
    [course],
  );
  // An older review can have no recorded term. Only new reviews default to the latest one.
  const [selectedTerm, setSelectedTerm] = React.useState(review ? review.term : availableTerms[0]);
  const [errors, setErrors] = React.useState<{
    stars?: string;
    dimensions?: string;
    content?: string;
  }>({});

  const validate = React.useCallback(() => {
    const nextErrors: typeof errors = {};
    if (!onlyText) {
      if (!rating || rating < 1) {
        nextErrors.stars = t("courses.reviewForm.validation.ratingRequired");
      }
      if (!difficulty || !workload || !grading || !gain) {
        nextErrors.dimensions = t("courses.reviewForm.validation.dimensionsRequired");
      }
    }
    const plain = stripHtmlTags(content).trim();
    if (!plain) {
      nextErrors.content = t("courses.reviewForm.validation.contentRequired");
    } else if (plain.length < 10) {
      nextErrors.content = t("courses.reviewForm.validation.contentTooShort");
    }
    setErrors(nextErrors);
    return Object.keys(nextErrors).length === 0;
  }, [onlyText, rating, difficulty, workload, grading, gain, content, t]);

  const handleSubmit = async () => {
    if (!validate()) return;
    setSaveFailed(false);
    setIsSubmitting(true);
    try {
      const payload: Parameters<typeof createCourseReview>[1] = {
        onlyText,
        content,
        isAnonymous: anonymous,
      };
      // Only include rating and attributes when onlyText is false
      if (!onlyText) {
        payload.overallRating = rating;
        payload.attributes = {
          difficulty: difficulty!,
          workload: workload!,
          grading: grading!,
          gain: gain!,
        };
      }
      if (selectedTerm) payload.term = selectedTerm;
      const saved = review
        ? await updateCourseReview(review.id, payload)
        : await createCourseReview(courseId, payload);
      router.push(`/courses/${courseId}#review-${saved.id}`);
    } catch {
      setSaveFailed(true);
      setIsSubmitting(false);
    }
  };

  const StarControl = (
    <div className="flex flex-wrap items-center gap-2">
      <Label className="text-sm text-muted-foreground w-20 shrink-0">
        {t("courses.reviewForm.rating")}
      </Label>
      <div
        className={cn("flex flex-wrap items-center gap-1", onlyText && "opacity-60 pointer-events-none")}
        aria-disabled={onlyText}
      >
        {[0,1,2,3,4].map((idx) => {
          const onMoveOrClick = (e: React.MouseEvent<HTMLButtonElement>) => {
            if (onlyText) return 0;
            const rect = e.currentTarget.getBoundingClientRect();
            const half = (e.clientX - rect.left) < rect.width / 2 ? 1 : 2; // 1 => half, 2 => full
            return idx * 2 + half; // 1..10
          };

        const display = hoverRating || rating;
        const level = Math.max(0, Math.min(2, display - idx * 2)); // 0,1,2
        const fillPercent = level <= 0 ? 0 : level === 1 ? 50 : 100;

          return (
            <button
              key={idx}
              type="button"
              aria-label={`star ${idx + 1}`}
              disabled={onlyText}
              className="relative inline-flex items-center justify-center size-8 sm:size-6 rounded hover:scale-105 transition"
              onMouseMove={(e) => {
                const val = onMoveOrClick(e);
                if (val) setHoverRating(val);
              }}
              onMouseLeave={() => setHoverRating(0)}
              onClick={(e) => {
                const val = onMoveOrClick(e);
                if (val) setRating(val);
              }}
            >
              {/* Base (empty) star */}
              <Star className="size-full text-muted-foreground" />
              {/* Filled overlay based on half/full */}
              <div className="absolute left-0 top-0 h-full overflow-hidden" style={{ width: `${fillPercent}%` }}>
                <Star className="size-8 sm:size-6 text-yellow-500 fill-current absolute left-0 top-0" />
              </div>
            </button>
          );
        })}
        <span className="ml-1 text-sm text-muted-foreground tabular-nums whitespace-nowrap">
          {(hoverRating || rating) > 0 ? `${hoverRating || rating}/10` : t('courses.reviewForm.noRating')}
        </span>
      </div>
    </div>
  );



  const difficultyOptions: Array<{ value: Difficulty; label: string }> = [
    { value: 'veryEasy', label: t('courses.card.adjectives.veryEasy') },
    { value: 'easy', label: t('courses.card.adjectives.easy') },
    { value: 'medium', label: t('courses.card.adjectives.medium') },
    { value: 'hard', label: t('courses.card.adjectives.hard') },
    { value: 'veryHard', label: t('courses.card.adjectives.veryHard') },
  ];
  const workloadOptions: Array<{ value: Workload; label: string }> = [
    { value: 'light', label: t('courses.card.adjectives.light') },
    { value: 'moderate', label: t('courses.card.adjectives.moderate') },
    { value: 'heavy', label: t('courses.card.adjectives.heavy') },
    { value: 'veryHeavy', label: t('courses.card.adjectives.veryHeavy') },
  ];
  const gradingOptions: Array<{ value: Grading; label: string }> = [
    { value: 'lenient', label: t('courses.card.adjectives.lenient') },
    { value: 'balanced', label: t('courses.card.adjectives.balanced') },
    { value: 'strict', label: t('courses.card.adjectives.strict') },
    { value: 'killer', label: t('courses.card.adjectives.killer') },
  ];
  const gainOptions: Array<{ value: Gain; label: string }> = [
    { value: 'low', label: t('courses.card.adjectives.low') },
    { value: 'decent', label: t('courses.card.adjectives.decent') },
    { value: 'high', label: t('courses.card.adjectives.high') },
  ];

  return (
    <Card>
      <CardHeader className="pb-0">
        <CardTitle className="text-base">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-2">
              <Checkbox id="onlyText" checked={onlyText} onCheckedChange={(v) => setOnlyText(Boolean(v))} />
              <Label htmlFor="onlyText" className="cursor-pointer leading-snug">
                {t('courses.reviewForm.onlyText')}
              </Label>
            </div>
            <Button
              size="sm"
              variant={anonymous ? "secondary" : "outline"}
              className="gap-2"
              onClick={() => setAnonymous((v) => !v)}
            >
              <EyeOff className="w-4 h-4" />
              <span>{t('courses.reviewForm.anonymous')}</span>
              <span className="text-xs opacity-70">
                {anonymous ? t('courses.reviewForm.anonymousOn') : t('courses.reviewForm.anonymousOff')}
              </span>
            </Button>
          </div>
          <p className="mt-2 text-xs text-muted-foreground">{t('courses.reviewForm.onlyTextHint')}</p>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {/* Term selection */}
        <div className="flex items-center gap-2">
          <Label className="text-sm text-muted-foreground w-20 shrink-0">
            {t('courses.reviewForm.term.label')}
          </Label>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button variant="outline" role="combobox" className={selectTriggerClass}>
                <span className={cn(!selectedTerm && "text-muted-foreground")}>
                  {selectedTerm
                    ? formatTerm(selectedTerm, t)
                    : t('courses.reviewForm.term.select')}
                </span>
                <ChevronDown className="h-4 w-4 opacity-60" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent className="w-56 p-0">
              <DropdownMenuRadioGroup
                value={selectedTerm ? `${selectedTerm.year}-${selectedTerm.semester}` : undefined}
                onValueChange={value => setSelectedTerm(
                  availableTerms.find(term => `${term.year}-${term.semester}` === value)
                )}
              >
                {availableTerms.map((tm) => {
                  const value = `${tm.year}-${tm.semester}`;
                  return (
                    <DropdownMenuRadioItem key={value} value={value}>
                      {formatTerm(tm, t)}
                    </DropdownMenuRadioItem>
                  );
                })}
              </DropdownMenuRadioGroup>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>

        {/* Stars */}
        {StarControl}
        {errors.stars && !onlyText && (
          <p className="text-xs text-red-500">{errors.stars}</p>
        )}

        {/* Dimensions */}
        <div className={cn("space-y-2", onlyText && "opacity-60 pointer-events-none")}
          aria-disabled={onlyText}
        >
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <DimensionDropdown
              label={t('courses.card.attributes.difficulty')}
              value={difficulty}
              onChange={setDifficulty}
              options={difficultyOptions}
              disabled={onlyText}
            />
            <DimensionDropdown
              label={t('courses.card.attributes.workload')}
              value={workload}
              onChange={setWorkload}
              options={workloadOptions}
              disabled={onlyText}
            />
            <DimensionDropdown
              label={t('courses.card.attributes.grading')}
              value={grading}
              onChange={setGrading}
              options={gradingOptions}
              disabled={onlyText}
            />
            <DimensionDropdown
              label={t('courses.card.attributes.gain')}
              value={gain}
              onChange={setGain}
              options={gainOptions}
              disabled={onlyText}
            />
          </div>
          {errors.dimensions && !onlyText && (
            <p className="text-xs text-red-500">{errors.dimensions}</p>
          )}
        </div>

        {/* Rich Text Content */}
        <RichTextEditor
          onUploadingChange={setUploading}
          disabled={isSubmitting}
          value={content}
          onChange={(v) => {
            setContent(v);
            if (errors.content) setErrors((prev) => ({ ...prev, content: undefined }));
          }}
          placeholder={t('courses.reviewForm.contentPlaceholder')}
        />
        {errors.content && (
          <p className="text-xs text-red-500">{errors.content}</p>
        )}
        {saveFailed && <p role="alert" className="text-sm text-destructive">{t("courses.reviewForm.saveFailed")}</p>}
      </CardContent>
      <CardFooter className="flex-wrap gap-3">
        <Button onClick={handleSubmit} disabled={uploading || isSubmitting} className="min-w-[120px]">
          {isSubmitting ? (isEditMode ? t('courses.reviewForm.updating') : t('courses.reviewForm.submitting')) : (isEditMode ? t('courses.reviewForm.update') : t('courses.reviewForm.submit'))}
        </Button>
        <Button variant="ghost" onClick={() => router.back()} disabled={isSubmitting}>
          {t('courses.reviewForm.cancel')}
        </Button>
      </CardFooter>
    </Card>
  );
}
