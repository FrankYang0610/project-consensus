"use client";

import * as React from "react";
import { Avatar } from "@/components/Avatar";
import Link from "next/link";
import {
  BookOpen,
  CalendarDays,
  Star,
  ThumbsDown,
  ThumbsUp,
  Users,
  GraduationCap,
  FileText,
  Sparkles
} from "lucide-react";

import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSub,
  DropdownMenuSubTrigger,
  DropdownMenuSubContent,
} from "@/components/ui/dropdown-menu";
import { Label } from "@/components/ui/label";
import { cn } from "@/lib/utils";
import { useI18n } from "@/hooks/use-i18n";
import * as Slider from "@radix-ui/react-slider";
import { StarRating } from "@/components/StarRating";
import { canReviewCourse, formatTerm, sortTerms, validateRating } from "@/lib/course-utils";
import { formatDateTimeDisplay } from "@/lib/time-utils";
import type {
  SemesterKey,
  OtherTeacherCourse,
  TeacherInfo,
  CurriculumCollege,
  CurriculumSemester,
} from "@/types";
import { localPath, webUrl } from "@/lib/links";
import { voteCourse } from "@/lib/api/course";
import { useApp } from "@/contexts/AppContext";
/**
 * 课程详情卡片过滤器状态 / Filter state for course detail reviews
 */
export interface FilterState {
  sort: string;
  selectedTerms: Record<string, boolean>;
  ratingMin: number;
  ratingMax: number;
}

/**
 * 课程详情卡片过滤器回调 / Filter callbacks
 */
export interface FilterCallbacks {
  onSortChange: (value: string) => void;
  onTermsChange: (selected: Record<string, boolean>) => void;
  onRatingChange: (min: number, max: number) => void;
  onApplyFilters: () => void;
}

/**
 * 课程详情卡片组件属性 / Props for CourseDetailCard
 */
export interface CourseDetailCardProps {
  courseId: string;
  subjectCode: string;
  title: string;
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
    recommendCount?: number;
    notRecommendCount?: number;
    deletedReviewsCount?: number;
  };
  attributes: {
    difficulty: 'veryEasy' | 'easy' | 'medium' | 'hard' | 'veryHard' | null;
    workload: 'light' | 'moderate' | 'heavy' | 'veryHeavy' | null;
    grading: 'lenient' | 'balanced' | 'strict' | 'killer' | null;
    gain: 'low' | 'decent' | 'high' | null;
  };
  teachers: TeacherInfo[];
  department?: string;
  lastUpdated?: string | Date;
  // AI generated summary content (plain text)
  aiSummary?: string;
  // Course metadata
  teachingType?: string;
  courseCategory?: string;
  offeringDepartment?: string;
  level?: string;
  credits?: number | string;
  courseHomepageUrl?: string;
  syllabusUrl?: string;
  className?: string;
  curriculum?: CurriculumCollege[];
  // Filter-related props
  filteredReviewsCount: number | null;
  filterState: FilterState;
  filterCallbacks: FilterCallbacks;
  // Other teachers teaching the same course
  otherTeacherCourses?: OtherTeacherCourse[];
  // Current user's vote (detail only)
  userVote?: 'recommend' | 'notRecommend' | null;
  // Whether current user has reviewed this course (detail only)
  userHasReview?: boolean | null;
}



/**
 * Metadata row component for key-value pairs
 */
function MetaRow({ label, value }: { label: string; value?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 text-sm py-2">
      <span className="text-muted-foreground font-medium whitespace-nowrap">{label}:</span>
      <span className="text-right font-medium wrap-anywhere">{value ?? "—"}</span>
    </div>
  );
}

/**
 * Teacher avatar component with fallback to initials
 * Handles both URL and initials from backend
 */
function TeacherAvatar({ name, avatarUrl }: { name: string; avatarUrl?: string }) {
  return <Avatar name={name} src={avatarUrl} initialsLength={2} size={36} className="size-9 text-xs" />;
}

function CourseLinksSection({ courseHomepageUrl, syllabusUrl }: Pick<CourseDetailCardProps, "courseHomepageUrl" | "syllabusUrl">) {
  const { t } = useI18n();
  const homepage = webUrl(courseHomepageUrl);
  const syllabus = webUrl(syllabusUrl);
  return (
    <div>
      <h3 className="text-base font-semibold mb-4 flex items-center gap-2">
        <BookOpen className="w-5 h-5" /> {t("courses.detail.courseLinks")}
      </h3>
      <div className="space-y-3">
        {/* Course Homepage */}
        {homepage ? (
          <a
            href={homepage.href}
            target="_blank" rel="noopener noreferrer"
            className="flex items-center gap-3 p-4 rounded-lg border bg-primary/5 text-primary hover:bg-primary/10 transition-colors"
          >
            <BookOpen className="w-5 h-5" />
            <div>
              <div className="font-medium">{t("courses.detail.courseHomepage")}</div>
              <div className="text-xs opacity-80">{t("courses.detail.visitOfficialPage")}</div>
            </div>
          </a>
        ) : (
          <div className="flex items-center gap-3 p-4 rounded-lg border bg-muted/30 text-muted-foreground">
            <BookOpen className="w-5 h-5" />
            <div>
              <div className="font-medium">{t("courses.detail.courseHomepage")}</div>
              <div className="text-xs opacity-80">{t("courses.detail.noLinkAvailable")}</div>
            </div>
          </div>
        )}

        {/* Course Syllabus */}
        {syllabus ? (
          <a
            href={syllabus.href}
            target="_blank" rel="noopener noreferrer"
            className="flex items-center gap-3 p-4 rounded-lg border bg-primary/5 text-primary hover:bg-primary/10 transition-colors"
          >
            <FileText className="w-5 h-5" />
            <div>
              <div className="font-medium">{t("courses.detail.syllabus")}</div>
              <div className="text-xs opacity-80">{t("courses.detail.viewDetailedSyllabus")}</div>
            </div>
          </a>
        ) : (
          <div className="flex items-center gap-3 p-4 rounded-lg border bg-muted/30 text-muted-foreground">
            <FileText className="w-5 h-5" />
            <div>
              <div className="font-medium">{t("courses.detail.syllabus")}</div>
              <div className="text-xs opacity-80">{t("courses.detail.noLinkAvailable")}</div>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function CurriculumPlanButton({ curriculum }: { curriculum: CurriculumCollege[] }) {
  const { t } = useI18n();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button size="sm" variant="outline" className="gap-1">
          <GraduationCap className="w-4 h-4" /> {t("courses.detail.curriculumPlan.button")}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        {curriculum.map((college) => (
          <DropdownMenuSub key={college.id}>
            <DropdownMenuSubTrigger>{college.name}</DropdownMenuSubTrigger>
            <DropdownMenuSubContent>
              {college.majors.map((major) => (
                <DropdownMenuSub key={major.id}>
                  <DropdownMenuSubTrigger>{major.name}</DropdownMenuSubTrigger>
                  <DropdownMenuSubContent>
                    {major.semesters.map((sem: CurriculumSemester) => {
                      const page = webUrl(sem.url);
                const route = localPath(sem.url);
                const levelKey = sem.yearLevel ?? 'y1';
                      const label = `${t('courses.detail.curriculumPlan.cohortDisplay', { year: sem.year })} ${t(`courses.detail.curriculumPlan.yearLevel.${levelKey}`)} ${t(`courses.detail.curriculumPlan.semesterShort.${sem.semester}`)}`;
                      return (
                        <DropdownMenuItem key={sem.id} disabled={!page && !route} className="text-sm" asChild>
                    {page ? <a href={page.href} target="_blank" rel="noopener noreferrer">{label}</a>
                      : route ? <Link href={sem.url}>{label}</Link> : <span>{label}</span>}
                  </DropdownMenuItem>
                      );
                    })}
                  </DropdownMenuSubContent>
                </DropdownMenuSub>
              ))}
            </DropdownMenuSubContent>
          </DropdownMenuSub>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function SortDropdown({ value, onValueChange }: { value: string; onValueChange: (value: string) => void }) {
  const { t } = useI18n();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm" className="h-8 text-xs">
          {t(`courses.detail.reviews.sort.options.${value}`)}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuRadioGroup value={value} onValueChange={onValueChange}>
          {[
            "mostLiked",
            "newestCreated",
            "oldestCreated",
            "newestUpdated",
            "oldestUpdated",
            "ratingHighToLow",
            "ratingLowToHigh",
          ].map((key) => (
            <DropdownMenuRadioItem key={key} value={key} className="text-xs">
              {t(`courses.detail.reviews.sort.options.${key}`)}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function TermsDropdown({
  terms,
  format,
  selected,
  onSelectionChange
}: {
  terms: Array<{ year: number; semester: SemesterKey }>;
  format: (tm: { year: number; semester: SemesterKey }) => string;
  selected: Record<string, boolean>;
  onSelectionChange: (selected: Record<string, boolean>) => void;
}) {
  const { t } = useI18n();

  const selectedKey = React.useMemo(() => {
    const entry = Object.entries(selected).find(([, v]) => v);
    return entry ? entry[0] : undefined;
  }, [selected]);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" size="sm" className="h-8 text-xs">
          {selectedKey ? format({ year: Number(selectedKey.split('-')[0]), semester: selectedKey.split('-')[1] as SemesterKey }) : t("courses.detail.reviews.term.select")}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuRadioGroup
          value={selectedKey ?? ""}
          onValueChange={(value) => {
            if (!value) {
              // Clear selection (no term filter)
              onSelectionChange({});
            } else {
              onSelectionChange({ [value]: true });
            }
          }}
        >
          {/* Clear selection / All terms */}
          <DropdownMenuRadioItem key="__all__" value="" className="text-xs">
            {t("courses.detail.reviews.term.all")}
          </DropdownMenuRadioItem>
          {terms.map((tm) => {
            const value = `${tm.year}-${tm.semester}`;
            return (
              <DropdownMenuRadioItem key={value} value={value} className="text-xs">
                {format(tm)}
              </DropdownMenuRadioItem>
            );
          })}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function RatingSlider({ minVal, maxVal, onRangeChange }: {
  minVal: number;
  maxVal: number;
  onRangeChange: (min: number, max: number) => void;
}) {
  const { t } = useI18n();
  const [range, setRange] = React.useState([minVal, maxVal]);
  return (
    <div className="flex items-center gap-2 w-full text-xs tabular-nums">
      <span>{range[0].toFixed(1)}</span>
      <Slider.Root
        className="relative flex w-full h-5 items-center select-none touch-none cursor-pointer"
        min={0} max={10} step={0.1} minStepsBetweenThumbs={1} value={range}
        onValueChange={setRange} onValueCommit={([min, max]) => onRangeChange(min, max)}
      >
        <Slider.Track className="relative grow h-1 rounded bg-muted-foreground/25">
          <Slider.Range className="absolute h-full bg-primary rounded" />
        </Slider.Track>
        {["min", "max"].map(bound => (
          <Slider.Thumb
            key={bound} aria-label={t(`courses.detail.reviews.rating.${bound}`)}
            className="block h-4 w-4 rounded-full bg-primary border-2 border-background shadow-sm"
          />
        ))}
      </Slider.Root>
      <span>{range[1].toFixed(1)}</span>
    </div>
  );
}

function VoteButtons({ courseId, userVote, rating }: Pick<CourseDetailCardProps, "courseId" | "rating" | "userVote">) {
  const { t } = useI18n();
  const { isLoggedIn, openLoginModal } = useApp();
  const [vote, setVote] = React.useState({ ...rating, userVote });
  const [saving, setSaving] = React.useState(false);
  const [failed, setFailed] = React.useState(false);

  // Voting toggles the existing vote. Coalescing two clicks would change the outcome.
  async function cast(type: "recommend" | "notRecommend") {
    if (!isLoggedIn) return openLoginModal();
    setSaving(true);
    setFailed(false);
    try {
      const next = await voteCourse(courseId, type);
      setVote({ ...rating, ...next.rating, userVote: next.userVote });
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-wrap gap-2">
      {(["recommend", "notRecommend"] as const).map(type => {
        const Icon = type === "recommend" ? ThumbsUp : ThumbsDown;
        const selected = vote.userVote === type;
        const label = t(`courses.detail.${type}`);
        return (
          <Button
            key={type} size="sm" className="min-h-10 sm:min-h-8 gap-1.5" disabled={saving}
            aria-label={label} aria-pressed={selected} onClick={() => cast(type)}
            variant={selected ? (type === "recommend" ? "default" : "destructive") : "outline"}
          >
            <Icon className="w-4 h-4" />
            <span className="hidden sm:inline">{label}</span>
            <span className={cn("px-1.5 py-0.5 rounded text-xs font-medium", selected ? "bg-white/20" : "bg-muted")}>
              {vote[`${type}Count`] ?? 0}
            </span>
          </Button>
        );
      })}
      {failed && <span role="alert" className="text-sm text-destructive">{t("courses.detail.voteFailed")}</span>}
    </div>
  );
}

export function CourseDetailCard({
  courseId,
  subjectCode,
  title,
  term,
  terms,
  rating,
  attributes,
  teachers,
  department,
  lastUpdated,
  teachingType,
  courseCategory,
  offeringDepartment,
  level,
  credits,
  courseHomepageUrl,
  syllabusUrl,
  className,
  filterState,
  filteredReviewsCount,
  filterCallbacks,
  otherTeacherCourses = [],
  aiSummary,
  curriculum,
  userVote,
  userHasReview,
}: CourseDetailCardProps) {
  const { t, language } = useI18n();
  const { isLoggedIn, openLoginModal } = useApp();
  const orderedTerms = React.useMemo(() => sortTerms(terms?.length ? terms : [term]), [terms, term]);
  const reviewable = canReviewCourse(level);
  const safeRating = validateRating(rating.score);
  const courseLinksOnLeft = otherTeacherCourses.length < 3;
  const courseLinks = <CourseLinksSection courseHomepageUrl={courseHomepageUrl} syllabusUrl={syllabusUrl} />;


  return (
    <Card className={cn("overflow-hidden border-muted/30 shadow-none bg-background/50 backdrop-blur-sm", className)}>
      {/* Header Section - Course Title, Terms, Rating, and Actions */}
      <CardHeader className="pb-1 bg-gradient-to-r from-background/80 to-muted/10">
        <div className="flex flex-col gap-3">
          {/* Title Row */}
          <div className="flex flex-col items-start gap-3 sm:flex-row sm:justify-between">
            <div className="min-w-0 flex-1">
              {/* Course Code and Terms */}
              <div className="flex items-center gap-3 mb-2 flex-wrap">
                <span className="inline-flex items-center px-3 py-1 rounded-md bg-primary text-primary-foreground text-sm font-semibold">
                  {subjectCode}
                </span>
                <div className="flex items-center gap-2 flex-wrap">
                  {orderedTerms.map((tm, idx) => (
                    <span
                      key={`${tm.year}-${tm.semester}-${idx}`}
                      className="inline-flex items-center px-2 py-0.5 rounded-md bg-muted text-muted-foreground text-xs"
                    >
                      {formatTerm(tm, t)}
                    </span>
                  ))}
                </div>
              </div>
              {/* Course Title */}
              <CardTitle className="text-xl sm:text-2xl leading-tight font-bold wrap-anywhere">
                {title}
              </CardTitle>
            </div>
            {curriculum?.length ? <CurriculumPlanButton curriculum={curriculum} /> : null}
          </div>

          {/* Rating and Voting Section */}
          {reviewable ? (
            <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                {safeRating > 0 ? (
                  <div className="flex items-center gap-2 whitespace-nowrap">
                    <StarRating score10={rating.score} halfSteps />
                    <span className="text-2xl font-bold">{safeRating.toFixed(1)}</span>
                    <span className="text-sm text-muted-foreground">/ 10</span>
                  </div>
                ) : (
                  <div className="flex items-center gap-2">
                    <span className="text-lg font-medium text-muted-foreground">{t("courses.card.rating.noRating")}</span>
                  </div>
                )}
                <div className="text-sm text-muted-foreground">
                  <Users className="w-4 h-4 inline mr-1" />
                  {t("courses.card.rating.reviews", { count: rating.reviewsCount })}
                </div>
              </div>
              {/* Interactive Voting Buttons */}
              <VoteButtons key={courseId} courseId={courseId} userVote={userVote} rating={rating} />
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">{t("courses.detail.transferCredit")}</p>
          )}
        </div>
      </CardHeader>

      <CardContent className="space-y-4 pt-1 pb-5">
        {/* Course Attributes Grid */}
        {reviewable && (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
            {(['difficulty', 'workload', 'grading', 'gain'] as const).map((attr) => (
              <div key={attr} className="text-center px-2 py-3 sm:p-4 rounded-lg bg-muted/50 hover:bg-muted/70 transition-colors">
                <div className="text-xs text-muted-foreground mb-2">
                  {t(`courses.card.attributes.${attr}`)}
                </div>
                <div className="font-semibold text-sm">
                  {t(`courses.card.adjectives.${attributes[attr] || 'unknown'}`)}
                </div>
              </div>
            ))}
          </div>
        )}

        {/* Two-Column Layout */}
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
          {/* Left Column */}
          <div className="space-y-6">
            {/* Course Links - Adaptive positioning */}
            {courseLinksOnLeft && courseLinks}

            {/* Teacher Information */}
            <div>
              <h3 className="text-base font-semibold mb-4 flex items-center gap-2">
                <GraduationCap className="w-5 h-5" /> {t("courses.detail.teachers")}
              </h3>

              {/* All Teachers of this course */}
              {teachers.length > 0 ? (
                <div className="space-y-2">
                  {teachers.map((teacher) => (
                    <Link
                      prefetch={false}
                      key={teacher.id}
                      href={`/teachers/${teacher.id}`}
                      className="flex items-start gap-3 p-3 sm:gap-4 sm:p-4 rounded-lg border bg-background hover:bg-muted/50 transition-colors"
                    >
                      <TeacherAvatar name={teacher.name} avatarUrl={teacher.avatarUrl} />
                      <div className="flex-1 min-w-0">
                        <div className="font-medium text-base wrap-anywhere">{teacher.name}</div>
                        {teacher.rosterOnly && (
                          <p className="text-xs text-muted-foreground">{t("teacher.rosterOnly")}</p>
                        )}
                        <div className="text-sm text-muted-foreground wrap-anywhere">{teacher.department || department || ""}</div>
                      </div>
                    </Link>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">{t("teacher.unlisted")}</p>
              )}

              {/* Other Teachers */}
              {otherTeacherCourses.length > 0 && (
                <div className="mt-4">
                  <div className="text-sm font-medium text-muted-foreground mb-3">
                    {t("courses.detail.otherTeachersOfCourse", { title })}
                  </div>
                  <div className="space-y-2">
                    {otherTeacherCourses.map((course) => (
                      <Link
                        prefetch={false}
                        key={course.courseId}
                        href={`/courses/${course.courseId}`}
                        className="grid grid-cols-[auto_minmax(0,1fr)] sm:flex items-center gap-3 p-3 rounded-lg border bg-background hover:bg-muted/50 transition-colors group wrap-anywhere"
                      >
                        <TeacherAvatar name={course.teacherName} avatarUrl={course.teacherAvatarUrl} />
                        <div className="flex-1 min-w-0">
                          <div className="text-sm font-medium">{course.teacherName || t("teacher.unlisted")}</div>
                          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground mt-1">
                            {course.rating.score > 0 ? (
                              <span className="flex items-center gap-1">
                                <Star className="w-3 h-3 fill-yellow-500 text-yellow-500" />
                                {course.rating.score.toFixed(1)}
                              </span>
                            ) : (
                              <span className="text-muted-foreground/70">{t("courses.card.rating.noRating")}</span>
                            )}
                            <span>•</span>
                            <span>{t("courses.card.rating.reviews", { count: course.rating.reviewsCount })}</span>
                          </div>
                          {course.coTeachers && course.coTeachers.length > 0 && (
                            <div className="mt-1">
                              <span className="inline-flex items-center px-2 py-0.5 rounded-md bg-muted text-muted-foreground text-xs">
                                {t('teacher.coTaughtWith', { names: course.coTeachers.map(ct => ct.name).join(', ') })}
                              </span>
                            </div>
                          )}
                        </div>
                        <div className="col-span-2 flex flex-wrap gap-x-3 gap-y-1 sm:flex-col sm:items-end text-xs text-muted-foreground">
                          <div className="flex items-center gap-1.5">
                            <span className="text-muted-foreground/80">{t("courses.detail.otherTeachers.gain")}:</span>
                            <span className="px-2 py-1 rounded bg-muted/50 font-medium">
                              {t(`courses.card.adjectives.${course.attributes.gain || 'unknown'}`)}
                            </span>
                          </div>
                          <div className="flex items-center gap-1.5">
                            <span className="text-muted-foreground/80">{t("courses.detail.otherTeachers.grading")}:</span>
                            <span className="px-2 py-1 rounded bg-muted/50 font-medium">
                              {t(`courses.card.adjectives.${course.attributes.grading || 'unknown'}`)}
                            </span>
                          </div>
                        </div>
                      </Link>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Right Column */}
          <div className="space-y-6">
            {/* Course Information */}
            <div>
              <h3 className="text-base font-semibold mb-4 flex items-center gap-2">
                <FileText className="w-5 h-5" /> {t("courses.detail.courseInfo")}
              </h3>
              <div className="p-5 rounded-lg border bg-background/80">
                {/* Offering Department - first row (full width) */}
                <MetaRow label={t("courses.detail.offeringDepartment")} value={offeringDepartment ?? department} />
                <div className="grid grid-cols-1 md:grid-cols-2 gap-y-1 gap-x-12">
                  <MetaRow label={t("courses.detail.teachingType")} value={teachingType} />
                  <MetaRow label={t("courses.detail.courseCategory")} value={courseCategory} />
                  <MetaRow label={t("courses.detail.level")} value={level} />
                  <MetaRow label={t("courses.detail.credits")} value={credits !== undefined ? String(credits) : undefined} />
                </div>
              </div>
              {/* Last Updated inside the course info area */}
              {lastUpdated && (
                <div className="mt-2 text-xs text-muted-foreground flex items-center gap-1">
                  <CalendarDays className="w-3.5 h-3.5" />
                  {t("courses.card.lastUpdated", { date: formatDateTimeDisplay(lastUpdated, language) })}
                </div>
              )}
            </div>

            {/* Course Links - Adaptive positioning */}
            {!courseLinksOnLeft && courseLinks}

            {/* AI Summary */}
            {reviewable && (
              <div>
                <h3 className="text-base font-semibold mb-4 flex items-center gap-2">
                  <Sparkles className="w-5 h-5" /> {t("courses.detail.aiSummary")}
                </h3>
                <div className="p-4 rounded-lg border bg-muted/30">
                  <div className="text-sm text-muted-foreground">
                    {typeof aiSummary === 'string' && aiSummary.trim().length > 0
                      ? aiSummary
                      : t("courses.detail.noAiSummary")}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* Reviews Header and Filters */}
        {reviewable && (
          <div className="border-t pt-4 space-y-3">
            {/* Header Row */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="text-base font-semibold">{t("courses.detail.reviews.title")}</h3>
              <Button size="sm" asChild>
                <Link
                  prefetch={false}
                  href={`/courses/${courseId}/review${(userHasReview ? '?edit=1' : '')}`}
                  onClick={(e) => { if (!isLoggedIn) { e.preventDefault(); openLoginModal(); } }}
                >
                  {userHasReview ? t("courses.detail.reviews.editReview") : t("courses.detail.reviews.writeReview")}
                </Link>
              </Button>
            </div>
            {/* Alert Bar */}
            <Alert>
              <AlertDescription>
                {t("courses.detail.reviews.deletedNotice", {
                  count: rating.deletedReviewsCount ?? 0,
                })}
              </AlertDescription>
            </Alert>

            {/* Filters Row */}
            <div className="rounded-lg border bg-background/60 px-3 py-3">
              <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between lg:gap-6">
                {/* Left cluster: Sort + Term */}
                <div className="flex items-center gap-4 flex-wrap">
                  <div className="flex items-center gap-2 min-w-0">
                    <Label className="text-xs w-12 shrink-0 text-muted-foreground">{t("courses.detail.reviews.sort.label")}</Label>
                    <SortDropdown
                      value={filterState.sort}
                      onValueChange={filterCallbacks.onSortChange}
                    />
                  </div>
                  <div className="flex items-center gap-2 min-w-0">
                    <Label className="text-xs w-12 shrink-0 text-muted-foreground">{t("courses.detail.reviews.term.label")}</Label>
                    <TermsDropdown
                      terms={orderedTerms}
                      format={(tm: { year: number; semester: SemesterKey }) => formatTerm(tm, t)}
                      selected={filterState.selectedTerms}
                      onSelectionChange={filterCallbacks.onTermsChange}
                    />
                  </div>
                </div>
                {/* Right cluster: Rating + Total + Apply */}
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-3 flex-1 md:justify-end">
                  <div className="flex items-center gap-2 sm:gap-3 flex-wrap flex-1">
                    <div className="flex items-center gap-2 flex-1 basis-52 min-w-0">
                      <Label className="text-xs w-10 sm:w-12 shrink-0 text-muted-foreground">{t("courses.detail.reviews.rating.label")}</Label>
                      <div className="flex-1 min-w-0 max-w-[360px]">
                        <RatingSlider
                          minVal={filterState.ratingMin}
                          maxVal={filterState.ratingMax}
                          onRangeChange={filterCallbacks.onRatingChange}
                        />
                      </div>
                    </div>
                    <div className="text-xs text-muted-foreground whitespace-nowrap shrink-0">
                      {t("courses.detail.reviews.totalReviews", { count: filteredReviewsCount ?? 0 })}
                    </div>
                  </div>
                  <div className="flex justify-end sm:justify-start shrink-0">
                    <Button
                      size="sm"
                      className="h-8 px-3 text-xs sm:h-9 sm:px-4 sm:text-sm"
                      onClick={filterCallbacks.onApplyFilters}
                    >
                      {t("courses.detail.reviews.apply")}
                    </Button>
                  </div>
                </div>
              </div>
            </div>
          </div>
        )}

      </CardContent>
    </Card>
  );
}

export default CourseDetailCard;
