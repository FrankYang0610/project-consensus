"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { useRouter } from "next/navigation";
import { useApp } from "@/contexts/AppContext";
import { useI18n } from "@/hooks/use-i18n";
import { useInfiniteList } from "@/hooks/use-infinite-list";
import {
  createReviewReply, deleteCourseReview, deleteReviewReply, fetchReviewReplies,
  toggleLikeReply, toggleLikeReview,
} from "@/lib/api/course";
import { isContentEmpty } from "@/lib/utils";
import type { CourseReview, CourseReviewReply } from "@/types";
import CourseReviewCard from "./CourseReviewCard";
import CourseReviewReplyCard from "./CourseReviewReplyCard";
import { Button } from "./ui/button";
import { Checkbox } from "./ui/checkbox";
import { Label } from "./ui/label";

const RichTextEditor = dynamic(() => import("./RichTextEditor"), { ssr: false });

type Target = { reviewId: string; reply?: CourseReviewReply };
type Props = {
  review: CourseReview;
  target?: Target;
  onTargetShown: () => void;
  onChange: (updated: CourseReview) => void;
  onDeleted: () => void;
};

function chronological(a: CourseReviewReply, b: CourseReviewReply) {
  return a.createdAt.localeCompare(b.createdAt) || a.id.localeCompare(b.id);
}

function focusItem(id: string) {
  const row = document.getElementById(id);
  row?.scrollIntoView({ block: "center", behavior: "smooth" });
  row?.animate([{ backgroundColor: "var(--accent)" }, { backgroundColor: "transparent" }], 1600);
}

export function CourseReviewThread({ review, target, onTargetShown, onChange, onDeleted }: Props) {
  const { t } = useI18n();
  const { isLoggedIn, openLoginModal } = useApp();
  const router = useRouter();
  const [expanded, setExpanded] = useState(false);
  const [lastTarget, setLastTarget] = useState<Target>();
  const [composer, setComposer] = useState<{ parent?: CourseReviewReply }>();
  const [body, setBody] = useState("");
  const [anonymous, setAnonymous] = useState(false);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);

  if (target && target !== lastTarget) {
    setLastTarget(target);
    setExpanded(true);
  }

  const { items: replies, setItems: setReplies, loading, hasMore, loadMore, error, reload } =
    useInfiniteList({
      pageFetcher: fetchReviewReplies,
      params: { reviewId: review.id, ordering: "created_at" },
      pageSize: 20,
      dedupeKey: reply => reply.id,
      sortFn: chronological,
      enabled: expanded,
    });
  const byId = useMemo(() => new Map(replies.map(reply => [reply.id, reply])), [replies]);

  useEffect(() => {
    if (!target) return;
    const { reply } = target;
    if (reply && !byId.has(reply.id)) {
      setReplies(rows => rows.some(row => row.id === reply.id) ? rows : [...rows, reply].sort(chronological));
      return;
    }
    focusItem(reply ? `reply-${reply.id}` : `review-${review.id}`);
    onTargetShown();
  }, [target, byId, review.id, onTargetShown, setReplies]);

  async function act(action: () => Promise<void>) {
    if (!isLoggedIn) return openLoginModal();
    setFailed(false);
    setPending(true);
    try {
      await action();
    } catch {
      setFailed(true);
    } finally {
      setPending(false);
    }
  }

  function compose(parent?: CourseReviewReply) {
    if (!isLoggedIn) return openLoginModal();
    setExpanded(true);
    setComposer({ parent });
  }

  function clearDraft() {
    setBody("");
    setAnonymous(false);
    setComposer(undefined);
  }

  const count = review.repliesCount ?? 0;
  async function submitReply() {
    const reply = await createReviewReply(review.id, {
      content: body.trim(), replyTo: composer?.parent?.id, isAnonymous: anonymous,
    });
    setReplies(rows => rows.some(row => row.id === reply.id) ? rows : [...rows, reply]);
    onChange({ ...review, repliesCount: count + 1 });
    clearDraft();
    history.replaceState(history.state, "", "#reply-" + reply.id);
    requestAnimationFrame(() => focusItem("reply-" + reply.id));
  }

  async function removeReply(id: string) {
    await deleteReviewReply(id);
    if (location.hash === "#reply-" + id) history.replaceState(history.state, "", location.pathname + location.search);
    // An earlier deletion moves the start of any remaining page.
    if (hasMore || loading) reload();
    else setReplies(rows => rows.filter(row => row.id !== id));
    if (composer?.parent?.id === id) setComposer({});
    onChange({ ...review, repliesCount: count - 1 });
  }

  return (
    <section id={`review-${review.id}`}>
      <CourseReviewCard
        review={review} pending={pending}
        onLike={() => act(async () => onChange(await toggleLikeReview(review.id)))}
        repliesExpanded={expanded}
        onToggleReplies={() => setExpanded(!expanded)}
        onCreateReply={() => compose()}
        onEdit={() => router.push(`/courses/${review.courseId}/review?edit=1`)}
        onDelete={() => {
          if (window.confirm(t("courses.review.deleteConfirm"))) {
            void act(async () => { await deleteCourseReview(review.id); onDeleted(); });
          }
        }}
      />
      {failed && <p role="alert" className="text-destructive">{t("common.actionFailed")}</p>}
      {expanded && (
        <div className="ml-3 sm:ml-12 space-y-1">
          {composer && (
            <div className="p-2 border rounded">
              {composer.parent && (
                <p className="text-xs text-muted-foreground mb-1">
                  {t("comment.repliesTo", { name: composer.parent.isAnonymous ? t("common.anonymous") : composer.parent.author.name })}
                </p>
              )}
              <RichTextEditor
                value={body} onChange={setBody} disabled={pending}
                placeholder={t("comment.writePlaceholder")}
                disableImages
              />
              <div className="flex flex-wrap items-center justify-between gap-2 mt-2">
                <div className="flex items-center gap-2">
                  <Checkbox id={`anonymous-${review.id}`} checked={anonymous} disabled={pending}
                    onCheckedChange={value => setAnonymous(value === true)} />
                  <Label htmlFor={`anonymous-${review.id}`}>{t("comment.anonymous")}</Label>
                </div>
                <div className="flex gap-2">
                  <Button size="sm" disabled={pending || isContentEmpty(body)} onClick={() => act(submitReply)}>{t("comment.post")}</Button>
                  <Button size="sm" variant="ghost" disabled={pending} onClick={clearDraft}>{t("post.cancel")}</Button>
                </div>
              </div>
            </div>
          )}
          {replies.map(reply => (
            <div key={reply.id} id={`reply-${reply.id}`}>
              <CourseReviewReplyCard
                reply={reply} pending={pending}
                replyToReply={reply.replyTo ? byId.get(reply.replyTo) : undefined}
                onLike={() => act(async () => {
                  const updated = await toggleLikeReply(reply.id);
                  setReplies(rows => rows.map(row => row.id === reply.id ? updated : row));
                })}
                onReply={() => compose(reply)}
                onDelete={() => act(() => removeReply(reply.id))}
              />
            </div>
          ))}
          {loading && <p role="status">{t("comment.loadingReplies")}</p>}
          {error && <Button onClick={loadMore}>{t("common.loadFailedRetry")}</Button>}
          {hasMore && !loading && !error && (
            <Button variant="ghost" disabled={pending} onClick={loadMore}>
              {t("comment.loadMore")}
            </Button>
          )}
        </div>
      )}
    </section>
  );
}
