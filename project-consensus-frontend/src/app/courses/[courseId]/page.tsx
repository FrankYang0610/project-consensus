"use client";

import { use, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { SiteNavigation } from "@/components/SiteNavigation";
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import CourseDetailCard from "@/components/CourseDetailCard";
import { CourseReviewThread } from "@/components/CourseReviewThread";
import { Button } from "@/components/ui/button";
import { HttpError } from "@/lib/api/api-utils";
import { fetchCourseById, fetchCourseReviewById, fetchCourseReviews, fetchReviewReplyById } from "@/lib/api/course";
import { useI18n } from "@/hooks/use-i18n";
import { useResource } from "@/hooks/use-resource";
import { useInfiniteList } from "@/hooks/use-infinite-list";
import type { CourseReview, FetchCourseReviewsParams } from "@/types";

const ordering: Record<string, string> = {
  mostLiked: "-likes_count",
  newestCreated: "-created_at",
  oldestCreated: "created_at",
  newestUpdated: "-updated_at",
  oldestUpdated: "updated_at",
  ratingHighToLow: "-overall_rating",
  ratingLowToHigh: "overall_rating",
};

export default function CourseDetailPage({ params }: { params: Promise<{ courseId: string }> }) {
  const { courseId } = use(params);
  return <CourseDetails key={courseId} courseId={courseId} />;
}

function CourseDetails({ courseId: requestedId }: { courseId: string }) {
  const { t } = useI18n();
  const router = useRouter();
  const { data: course, loading, error, retry } = useResource(requestedId, init => fetchCourseById(requestedId, init));
  const courseId = course?.courseId ?? requestedId;
  useEffect(() => {
    if (courseId !== requestedId) {
      router.replace(`/courses/${courseId}${location.search}${location.hash}`, { scroll: false });
    }
  }, [courseId, requestedId, router]);
  const [sort, setSort] = useState("mostLiked");
  const [selectedTerms, setSelectedTerms] = useState<Record<string, boolean>>({});
  const [[ratingMin, ratingMax], setRange] = useState([0, 10]);
  const selectedTerm = Object.keys(selectedTerms).find(key => selectedTerms[key]);
  const term = course?.terms?.find(term => `${term.year}-${term.semester}` === selectedTerm)
    ?? (course && `${course.term.year}-${course.term.semester}` === selectedTerm ? course.term : undefined);
  const {
    items: reviews, setItems: setReviews, error: reviewsLoadError, reload,
    totalCount, loadMore, loaderRef,
  } = useInfiniteList<CourseReview, FetchCourseReviewsParams>({
    pageFetcher: fetchCourseReviews,
    params: {
      courseId, ordering: ordering[sort], minRating: ratingMin, maxRating: ratingMax,
      termYear: term?.year, termSemester: term?.semester,
    },
    pageSize: 10,
    dedupeKey: review => review.id,
  });

  const [fragment, setFragment] = useState("");
  const clearTarget = useCallback(() => setFragment(""), []);
  useEffect(() => {
    function followLink() {
      const hash = location.hash.slice(1);
      setFragment(/^(reply|review)-.+$/.test(hash) ? hash : "");
    }
    followLink();
    window.addEventListener("hashchange", followLink);
    return () => window.removeEventListener("hashchange", followLink);
  }, []);

  // Notifications can refer to items outside either first page. Read only the
  // target and its parent, and let normal paging deduplicate them by UUID.
  const target = useResource(totalCount !== null || reviewsLoadError ? fragment || null : null, async init => {
    const id = fragment.slice(fragment.indexOf("-") + 1);
    try {
      const reply = fragment.startsWith("reply-") ? await fetchReviewReplyById(id, init) : undefined;
      const reviewId = reply?.reviewId ?? id;
      const review = reviews.find(item => item.id === reviewId) ?? await fetchCourseReviewById(reviewId, init);
      if (review.courseId !== courseId) return null;
      if (!init.signal?.aborted) {
        setReviews(rows => rows.some(row => row.id === review.id) ? rows : [review, ...rows]);
      }
      return { reviewId: review.id, reply };
    } catch (error) {
      if (error instanceof HttpError && error.status === 404) return null;
      throw error;
    }
  });

  return (
    <div className="min-h-screen bg-background">
      <SiteNavigation showBackButton onBackClick={() => router.back()} />
      <main className="max-w-6xl mx-auto grid grid-cols-1 gap-4 sm:gap-6 px-1 sm:px-4 py-6">
        {error && <Button onClick={retry}>{t("common.loadFailedRetry")}</Button>}
        {loading && <p role="status">{t("courses.detail.loading")}</p>}
        {course === null && <p>{t("courses.detail.courseNotFound")}</p>}
        {course && (
          <>
            <CourseDetailCard
              {...course}
              teachers={course.teachers ?? []}
              offeringDepartment={course.offeringDepartment ?? course.department}
              filteredReviewsCount={totalCount}
              filterState={{ sort, selectedTerms, ratingMin, ratingMax }}
              filterCallbacks={{
                onSortChange: setSort,
                onTermsChange: setSelectedTerms,
                onRatingChange: (min, max) => setRange([min, max]),
                onApplyFilters: reload,
              }}
            />
            {target.error && <Button onClick={target.retry}>{t("common.loadFailedRetry")}</Button>}
            <div className="flex flex-col gap-1">
              {reviews.map(review => (
                <CourseReviewThread
                  key={review.id}
                  review={review}
                  target={target.data?.reviewId === review.id ? target.data : undefined}
                  onTargetShown={clearTarget}
                  onChange={next => setReviews(rows => rows.map(row => row.id === next.id ? next : row))}
                  onDeleted={() => { reload(); retry(); }}
                />
              ))}
              {reviewsLoadError && <Button variant="outline" onClick={loadMore}>{t("common.loadFailedRetry")}</Button>}
              <div ref={loaderRef} className="h-6" aria-hidden="true" />
            </div>
          </>
        )}
      </main>
      <Dialog open={target.data === null} onOpenChange={open => { if (!open) clearTarget(); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{t("common.note")}</DialogTitle>
            <DialogDescription>
              {t(fragment.startsWith("reply-")
                ? "courses.detail.reviews.missing.replyNotExist"
                : "courses.detail.reviews.missing.reviewNotExist")}
            </DialogDescription>
          </DialogHeader>
        </DialogContent>
      </Dialog>
    </div>
  );
}
