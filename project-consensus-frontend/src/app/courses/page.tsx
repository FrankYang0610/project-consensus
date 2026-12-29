"use client";

import * as React from "react";
import { SiteNavigation } from "@/components/SiteNavigation";
import { CourseBackgroundCard } from "@/components/CourseBackgroundCard";
import { CoursePreviewCard } from "@/components/CoursePreviewCard";
import { useI18n } from "@/hooks/use-i18n";
import { Button } from "@/components/ui/button";
import { useInfiniteList } from "@/hooks/use-infinite-list";
import { useResource } from "@/hooks/use-resource";
import type { Course, FetchCoursesParams } from "@/types";
import { fetchCourses, fetchCourseDepartmentsWithCounts, fetchDepartmentLevels } from "@/lib/api/course";
import { Building2, Loader2, Search, ChevronLeft, ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";
import Link from "next/link";
import { formatDepartmentTitle } from "@/lib/dept-display-utils";

export default function CourseBrowsePage() {
  const { t } = useI18n();
  const { data: departments = [], loading, error, retry: handleRetry } =
    useResource("departments", fetchCourseDepartmentsWithCounts);
  const [selectedDepartment, setSelectedDepartment] = React.useState(() =>
    typeof window === "undefined" ? null : sessionStorage.getItem("courses_selectedDepartment"));
  const [selectedLevel, setSelectedLevel] = React.useState(() =>
    typeof window === "undefined" ? null : sessionStorage.getItem("courses_selectedLevel"));
  const [mobileStep, setMobileStep] = React.useState<1 | 2 | 3>(1);

  const activeDepartment = departments.find(dept => dept.name === selectedDepartment)?.name;
  const levels = useResource(activeDepartment ?? null, init => fetchDepartmentLevels(activeDepartment!, init));
  const selectedDeptLevels = levels.data ?? [];
  const level = selectedDeptLevels.find(item => item.level === selectedLevel)?.level;
  const courses = useInfiniteList<Course, FetchCoursesParams>({
    params: {
      ordering: "-rating_score",
      departments: activeDepartment ? [activeDepartment] : [],
      level: level ? [level] : [],
    },
    pageFetcher: fetchCourses,
    dedupeKey: course => course.courseId,
    pageSize: 30,
    enabled: Boolean(activeDepartment && level),
  });


  const handleDepartmentClick = React.useCallback(
    (deptName: string) => {
      setSelectedDepartment(deptName);
      setSelectedLevel(null); // Reset level selection
      setMobileStep(2); // Go to level selection on mobile

      sessionStorage.setItem('courses_selectedDepartment', deptName);
      sessionStorage.removeItem('courses_selectedLevel');

    },
    []
  );

  const handleLevelClick = React.useCallback(
    (level: string) => {
      if (!selectedDepartment) return;
      
      setSelectedLevel(level);
      setMobileStep(3); // Go to courses on mobile

      sessionStorage.setItem('courses_selectedLevel', level);

    },
    [selectedDepartment]
  );

  const handleMobileBack = React.useCallback(() => {
    if (mobileStep === 3) {
      setMobileStep(2);
    } else if (mobileStep === 2) {
      setMobileStep(1);
      setSelectedDepartment(null);
      setSelectedLevel(null);
      sessionStorage.removeItem('courses_selectedDepartment');
      sessionStorage.removeItem('courses_selectedLevel');
    }
  }, [mobileStep]);

  const courseResults = (
    <div className="space-y-3 lg:max-h-[600px] lg:overflow-y-auto lg:pr-2">
      {courses.items.map(course => (
        <CoursePreviewCard key={course.courseId} {...course} />
      ))}
      {courses.loading || levels.loading ? (
        <Loader2 className="w-6 h-6 animate-spin text-primary mx-auto" />
      ) : courses.error ? (
        <Button variant="outline" onClick={courses.loadMore}>{t("common.loadFailedRetry")}</Button>
      ) : courses.hasMore ? (
        <Button variant="outline" onClick={courses.loadMore}>{t("search.loadMore")}</Button>
      ) : !courses.items.length && (
        <p className="py-12 text-center text-sm text-muted-foreground">{t("courses.byDepartment.noCourses")}</p>
      )}
    </div>
  );

  return (
    <>
      <SiteNavigation />
      <div className="min-h-screen bg-background">
        <main className="w-full py-4 sm:py-8">
          <div className="w-full px-2 sm:px-6 lg:px-8">
            <div className="max-w-7xl mx-auto">
              <CourseBackgroundCard>
                {/* Page Header */}
                <div className="flex flex-col items-start gap-3 pb-4 mb-4 border-b sm:flex-row sm:justify-between sm:gap-4 sm:pb-5 sm:mb-6">
                  <div className="flex items-start gap-3 sm:gap-4 flex-1 min-w-0">
                    <div className="flex-shrink-0 p-2.5 rounded-lg bg-primary/10">
                      <Building2 className="w-5 h-5 text-primary" />
                    </div>
                    <div className="flex-1 min-w-0">
                      <h1 className="text-xl sm:text-2xl font-bold text-foreground">
                        {t("courses.byDepartment.title")}
                      </h1>
                      <p className="text-sm text-muted-foreground mt-1.5">
                        {t("courses.byDepartment.subtitle")}
                      </p>
                    </div>
                  </div>
                  {/* Guide Link to Advanced Search */}
                  <Link
                    href="/courses/advanced-search"
                    className="flex-shrink-0 flex w-full sm:w-auto justify-center items-center gap-2 px-4 py-2 text-sm font-medium text-primary hover:text-primary/80 border border-primary/20 rounded-md hover:bg-primary/5 transition-colors"
                  >
                    <Search className="w-4 h-4" />
                    <span className="hidden sm:inline">{t("courses.byDepartment.advancedSearch")}</span>
                    <span className="sm:hidden">{t("courses.byDepartment.search")}</span>
                  </Link>
                </div>

                {/* Loading State */}
                {loading && (
                  <div className="flex flex-col items-center justify-center py-12 gap-3">
                    <Loader2 className="w-8 h-8 animate-spin text-primary" />
                    <span className="text-sm text-muted-foreground">
                      {t("courses.byDepartment.loading")}
                    </span>
                  </div>
                )}

                {/* Error State */}
                {error && !loading && (
                  <div className="flex flex-col items-center justify-center py-12 gap-4">
                    <p className="text-destructive">{t("common.loadFailedRetry")}</p>
                    <button
                      onClick={handleRetry}
                      className="px-4 py-2 bg-primary text-primary-foreground rounded-md hover:bg-primary/90 transition-colors"
                    >
                      {t("search.retry")}
                    </button>
                  </div>
                )}

                {/* Desktop: Three-Column Layout / Mobile: Step-by-Step */}
                {!loading && !error && departments.length > 0 && (
                  <>
                    {/* Desktop Layout (lg and above) */}
                    <div className="hidden lg:grid lg:grid-cols-12 gap-4 min-h-[600px]">
                      {/* Left Column: Departments */}
                      <div className="lg:col-span-4 space-y-2">
                        <div className="text-sm font-medium text-muted-foreground mb-3 px-1">
                          {t("courses.byDepartment.selectDepartment")}
                        </div>
                        <div className="space-y-1 max-h-[600px] overflow-y-auto pr-2">
                          {departments.map((dept) => (
                            <button
                              key={dept.name}
                              onClick={() => handleDepartmentClick(dept.name)}
                              className={cn(
                                "w-full text-left px-3 py-2.5 rounded-md transition-colors",
                                "flex items-center justify-between gap-2",
                                selectedDepartment === dept.name
                                  ? "bg-primary text-primary-foreground"
                                  : "hover:bg-accent"
                              )}
                            >
                              <span className="text-sm font-medium truncate">{formatDepartmentTitle(dept.name)}</span>
                              <span className={cn(
                                "text-xs px-2 py-0.5 rounded-full flex-shrink-0",
                                selectedDepartment === dept.name
                                  ? "bg-primary-foreground/20 text-primary-foreground"
                                  : "bg-secondary text-muted-foreground"
                              )}>
                                {dept.count}
                              </span>
                            </button>
                          ))}
                        </div>
                      </div>

                      {/* Middle Column: Levels */}
                      <div className="lg:col-span-2 space-y-2">
                        <div className="text-sm font-medium text-muted-foreground mb-3 px-1">
                          {t("courses.byDepartment.selectLevel")}
                        </div>
                        {!selectedDepartment ? (
                          <div className="flex items-center justify-center py-12 text-center">
                            <p className="text-sm text-muted-foreground">
                              {t("courses.byDepartment.selectDepartmentFirst")}
                            </p>
                          </div>
                        ) : (
                          <div className="space-y-1 max-h-[600px] overflow-y-auto pr-2">
                            {levels.loading && (
                              <div className="flex items-center justify-center py-8">
                                <Loader2 className="w-5 h-5 animate-spin text-primary" />
                              </div>
                            )}
                            {levels.error && <Button variant="outline" onClick={levels.retry}>{t("common.loadFailedRetry")}</Button>}
                          {selectedDeptLevels.map(({ level, count }) => (
                              <button
                                key={level}
                                onClick={() => handleLevelClick(level)}
                                className={cn(
                                  "w-full text-left px-3 py-2.5 rounded-md transition-colors",
                                  "flex items-center justify-between gap-2",
                                  selectedLevel === level
                                    ? "bg-primary text-primary-foreground"
                                    : "hover:bg-accent"
                                )}
                              >
                                <span className="text-sm font-medium">
                                  {t("courses.byDepartment.levelLabel", { level })}
                                </span>
                                <span className={cn(
                                  "text-xs px-2 py-0.5 rounded-full flex-shrink-0",
                                  selectedLevel === level
                                    ? "bg-primary-foreground/20 text-primary-foreground"
                                    : "bg-secondary text-muted-foreground"
                                )}>
                                  {count}
                                </span>
                              </button>
                            ))}
                          </div>
                        )}
                      </div>

                      {/* Right Column: Courses */}
                      <div className="lg:col-span-6">
                        <div className="text-sm font-medium text-muted-foreground mb-3 px-1">
                          {t("courses.byDepartment.courses")}
                        </div>
                        {!selectedLevel ? (
                          <div className="flex items-center justify-center py-12 text-center">
                            <p className="text-sm text-muted-foreground">
                              {t("courses.byDepartment.selectLevelFirst")}
                            </p>
                          </div>
                      ) : courseResults}
                      </div>
                    </div>

                    {/* Mobile Layout (below lg) - Step by Step */}
                    <div className="lg:hidden">
                      {/* Mobile Step 1: Departments */}
                      {mobileStep === 1 && (
                        <div className="space-y-3">
                          <div className="flex items-center justify-center py-2">
                            <span className="text-sm font-medium text-foreground">
                              {t("courses.byDepartment.step1")}
                            </span>
                          </div>
                          <div className="space-y-1">
                            {departments.map((dept) => (
                              <button
                                key={dept.name}
                                onClick={() => handleDepartmentClick(dept.name)}
                                className={cn(
                                  "w-full text-left px-3 py-3 rounded-md transition-colors",
                                  "flex items-center justify-between gap-2",
                                  "hover:bg-accent active:bg-accent/80"
                                )}
                              >
                                <span className="min-w-0 text-sm font-medium wrap-anywhere">{formatDepartmentTitle(dept.name)}</span>
                                <div className="flex items-center gap-2">
                                  <span className="text-xs px-2 py-0.5 rounded-full bg-secondary text-muted-foreground">
                                    {dept.count}
                                  </span>
                                  <ChevronRight className="w-4 h-4 text-muted-foreground" />
                                </div>
                              </button>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* Mobile Step 2: Levels */}
                      {mobileStep === 2 && selectedDepartment && (
                        <div className="space-y-3">
                          {/* Header: Back button + Step indicator */}
                          <div className="flex items-center justify-between gap-2 py-1">
                            <button
                              onClick={handleMobileBack}
                              className="flex shrink-0 items-center gap-1 px-2 py-2.5 text-sm text-primary rounded-md hover:bg-accent hover:shadow-sm transition-all"
                            >
                              <ChevronLeft className="w-4 h-4" />
                              {t("courses.byDepartment.back")}
                            </button>
                            <span className="text-sm font-medium text-foreground">
                              {t("courses.byDepartment.step2")}
                            </span>
                          </div>
                          
                          {/* Selected department indicator */}
                          <div className="px-3 py-2 rounded-md bg-primary/10 border border-primary/20">
                            <span className="text-sm font-medium text-primary">{formatDepartmentTitle(selectedDepartment)}</span>
                          </div>
                          
                          {levels.loading ? (
                            <div className="flex items-center justify-center py-8">
                              <Loader2 className="w-5 h-5 animate-spin text-primary" />
                            </div>
                          ) : (
                            <div className="space-y-1">
                              {selectedDeptLevels.map(({ level, count }) => (
                                <button
                                  key={level}
                                  onClick={() => handleLevelClick(level)}
                                  className={cn(
                                    "w-full text-left px-3 py-3 rounded-md transition-colors",
                                    "flex items-center justify-between gap-2",
                                    "hover:bg-accent active:bg-accent/80"
                                  )}
                                >
                                  <span className="text-sm font-medium">
                                    {t("courses.byDepartment.levelLabel", { level })}
                                  </span>
                                  <div className="flex items-center gap-2">
                                    <span className="text-xs px-2 py-0.5 rounded-full bg-secondary text-muted-foreground">
                                      {count}
                                    </span>
                                    <ChevronRight className="w-4 h-4 text-muted-foreground" />
                                  </div>
                                </button>
                              ))}
                            </div>
                          )}
                        </div>
                      )}

                      {/* Mobile Step 3: Courses */}
                      {mobileStep === 3 && selectedDepartment && selectedLevel && (
                        <div className="space-y-3">
                          {/* Header: Back button + Step indicator */}
                          <div className="flex items-center justify-between gap-2 py-1">
                            <button
                              onClick={handleMobileBack}
                              className="flex shrink-0 items-center gap-1 px-2 py-2.5 text-sm text-primary rounded-md hover:bg-accent hover:shadow-sm transition-all"
                            >
                              <ChevronLeft className="w-4 h-4" />
                              {t("courses.byDepartment.back")}
                            </button>
                            <span className="text-sm font-medium text-foreground">
                              {t("courses.byDepartment.step3")}
                            </span>
                          </div>
                          
                          {/* Breadcrumb */}
                          <div className="flex items-center justify-center gap-2 px-3 py-2 rounded-md bg-muted/50 text-xs text-muted-foreground">
                            <span className="min-w-0 wrap-anywhere">{formatDepartmentTitle(selectedDepartment)}</span>
                            <ChevronRight className="w-3 h-3 flex-shrink-0" />
                            <span className="shrink-0">{t("courses.byDepartment.levelLabel", { level: selectedLevel })}</span>
                          </div>
                          
                          {courseResults}
                        </div>
                      )}
                    </div>
                  </>
                )}

                {/* Empty State */}
                {!loading && !error && departments.length === 0 && (
                  <div className="flex flex-col items-center justify-center py-16 text-center">
                    <Building2 className="w-12 h-12 text-muted-foreground mb-4" />
                    <p className="text-lg font-medium text-muted-foreground">
                      {t("courses.byDepartment.noCourses")}
                    </p>
                  </div>
                )}
              </CourseBackgroundCard>
            </div>
          </div>
        </main>
      </div>
    </>
  );
}
