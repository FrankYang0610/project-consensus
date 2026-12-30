"use client";

import Link from "next/link";
import { useResource } from "@/hooks/use-resource";
import { Suspense } from "react";
import { SiteNavigation } from "@/components/SiteNavigation";
import { ForumPostPreviewCard } from "@/components/ForumPostPreviewCard";
import { CourseReviewPreviewCard } from "@/components/CourseReviewPreviewCard";
import { useI18n } from "@/hooks/use-i18n";
import CreateForumPostButton from "@/components/CreateForumPostButton";
import { useApp } from "@/contexts/AppContext";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Info } from "lucide-react";
import { toggleLikeForumPost, fetchForumPosts } from "@/lib/api/forum-post";
import { fetchCourseReviews } from "@/lib/api/course";
import type { ForumPost, FetchForumPostsParams } from "@/types";
import { useInfiniteList } from "@/hooks/use-infinite-list";
import { ForumFilterBar } from "@/components/ForumFilterBar";
import { useSearchParams } from "next/navigation";

function HomePageContent() {
  const { t } = useI18n();
  const { user } = useApp();
  const searchParams = useSearchParams();

  // URL is the single source of truth for filters
  const orderingParam = searchParams.get("ordering") || undefined;
  const searchQuery = searchParams.get("search") || undefined;
  const tagParams = searchParams.getAll("tags").filter(Boolean);

  const {
    items: posts,
    setItems: setPosts,
    loaderRef,
    error: loadError,
    loadMore,
  } = useInfiniteList<ForumPost, FetchForumPostsParams>({
    pageFetcher: fetchForumPosts,

    params: {
      ...(orderingParam ? { ordering: orderingParam } : {}),
      ...(searchQuery ? { search: searchQuery } : {}),
      ...(tagParams.length ? { tags: tagParams } : {}),
    },
    pageSize: 12,
    dedupeKey: (p) => p.id,
  });

  async function handleLike(id: string) {
    const updated = await toggleLikeForumPost(id);
    setPosts(rows => rows.map(post => post.id === id ? updated : post));
  }

  const latest = useResource("latest-reviews", init =>
    fetchCourseReviews({ page: 1, pageSize: 10, ordering: "-updated_at" }, init));
  const latestReviews = latest.data?.results ?? [];
  const showReviews = latestReviews.length > 0 || latest.loading;

  const mapOrderingToSort = (ordering?: string): string => {
    switch (ordering) {
      case "-created_at":
        return "newest";
      case "-updated_at":
        return "updated";
      case "-likes_count":
        return "likes";
      case "-comments_count":
        return "comments";
      default:
        return "default";
    }
  };

  const initialSort = mapOrderingToSort(orderingParam);

  return (
    <>
      <div className="w-full px-4 sm:px-6 lg:px-8 pt-0 pb-6">
        <div className="max-w-7xl mx-auto mb-4 space-y-4">
          {latest.error && <Button variant="outline" onClick={latest.retry}>{t('common.loadFailedRetry')}</Button>}
          <div className="flex flex-wrap items-center justify-between gap-2">
            {showReviews && <h2 id="latest-reviews" className="text-base font-semibold">{t("courses.latestReviews.title")}</h2>}
            <CreateForumPostButton />
          </div>
          {showReviews && (
            <section aria-labelledby="latest-reviews">
              <div className="grid grid-flow-col snap-x snap-proximity auto-cols-[min(96%,380px)] sm:auto-cols-[minmax(360px,420px)] lg:auto-cols-[minmax(380px,460px)] gap-3 sm:gap-4 overflow-x-auto pb-2 sm:pl-3 sm:scroll-px-3">
                {latest.loading ? (
                  Array.from({ length: 3 }).map((_, index) => (
                    <div
                      key={index}
                      className="h-[220px] w-full rounded-lg bg-muted animate-pulse"
                    />
                  ))
                ) : (
                  <>
                    {latestReviews.map((review) => (
                      <CourseReviewPreviewCard
                        key={review.id}
                        review={review}
                        className="h-full snap-start"
                        compactMeta
                      />
                    ))}
                    {/* "View more" card at the end of the scroller */}
                    <Link href="/courses/latest-reviews"
                      className="flex h-full snap-start min-h-[220px] cursor-pointer items-center justify-center rounded-xl border border-dashed border-muted-foreground/40 bg-background/80 hover:border-primary/60 hover:bg-primary/5 transition-colors"
                    >
                      <div className="flex h-full w-full flex-col items-center justify-center py-5">
                        <p className="text-sm font-semibold text-foreground text-center">
                          {t("courses.latestReviews.viewMoreCourseReviews")}
                        </p>
                      </div>
                    </Link>
                  </>
                )}
              </div>
            </section>
          )}

          <div className="pt-4 sm:pt-6 space-y-3">
            <Alert>
              <Info className="h-4 w-4" />
              <AlertDescription>
                {t("forum.forumTip")}
              </AlertDescription>
            </Alert>
            <ForumFilterBar
              key={searchParams.toString()}
              initialSort={initialSort}
              initialSearch={searchQuery ?? ""}
              initialTags={tagParams}
            />
          </div>
        </div>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6 max-w-7xl mx-auto">
          {posts.map(post => (
            <ForumPostPreviewCard key={post.id} post={post} onLike={handleLike} currentUserId={user?.id} />
          ))}
        </div>

        {/* Infinite scroll sentinel (handled by `useInfiniteList`) */}
        <div className="max-w-7xl mx-auto flex justify-center mt-6">
          <div ref={loaderRef} className="h-8 w-full" aria-hidden="true" />
        </div>
      </div>

      {loadError && (
        <Button
          className="fixed bottom-4 left-1/2 -translate-x-1/2 z-50 bg-red-600 hover:bg-red-700 text-white"
          onClick={loadMore}
        >
          {t('common.loadFailedRetry')}
        </Button>
      )}
    </>
  );
}

// Loading component
function HomePageLoading() {

  return (
    <div className="w-full p-6 pt-0">
      <div className="max-w-7xl mx-auto">
        <div className="mb-4 h-12 bg-muted animate-pulse rounded"></div>
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {Array.from({ length: 6 }).map((_, i) => (
            <div key={i} className="h-48 bg-muted animate-pulse rounded-lg"></div>
          ))}
        </div>
      </div>
    </div>
  );
}

// Main component
export default function HomePage() {

  return (
    <>
      <SiteNavigation />
      <div className="min-h-screen bg-background">
        <main className="w-full py-4 sm:py-8">
          {/* Wrap the component using `useSearchParams` with `Suspense` */}
          <Suspense fallback={<HomePageLoading />}>
            <HomePageContent />
          </Suspense>
        </main>
      </div>
    </>
  );
}
