"use client";

import { Fragment, useCallback, useEffect, useMemo, useState } from "react";
import { MessageSquare, Plus } from "lucide-react";
import { ForumPostCommentCard } from "./ForumPostCommentCard";
import ForumPostCommentComposer from "./ForumPostCommentComposer";
import { Button } from "@/components/ui/button";
import { useApp } from "@/contexts/AppContext";
import { useI18n } from "@/hooks/use-i18n";
import { useInfiniteList } from "@/hooks/use-infinite-list";
import { useResource } from "@/hooks/use-resource";
import { createForumComment, fetchForumComments, getForumCommentPosition } from "@/lib/api/forum-comment";
import { isContentEmpty } from "@/lib/utils";
import type { ForumPostComment } from "@/types/forum";

const PAGE_SIZE = 20;

function focusComment(id: string) {
  const target = document.getElementById(`comment-${id}`);
  target?.scrollIntoView({ behavior: "smooth", block: "center" });
  target?.animate([{ backgroundColor: "var(--accent)" }, { backgroundColor: "transparent" }], 1600);
}

type Props = { postId: string; totalCount: number; onCreated: () => void };

export function ForumPostCommentList({ postId, totalCount, onCreated }: Props) {
  const { t } = useI18n();
  const { user, openLoginModal } = useApp();
  const { items: comments, setItems: setComments, error, loading, loadMore, nextPage, loaderRef } =
    useInfiniteList({
      pageFetcher: fetchForumComments,
      params: { postId, ordering: "created_at" },
      pageSize: PAGE_SIZE,
      dedupeKey: comment => comment.id,
    });

  const { byId, replies } = useMemo(() => {
    const byId = new Map<string, ForumPostComment>();
    const replies = new Map<string, ForumPostComment[]>();
    for (const comment of comments) {
      byId.set(comment.id, comment);
      if (comment.replyTo) {
        const children = replies.get(comment.replyTo) ?? [];
        children.push(comment);
        replies.set(comment.replyTo, children);
      }
    }
    return { byId, replies };
  }, [comments]);

  const [target, setTarget] = useState("");
  const jump = useCallback((id: string) => {
    if (id === target) focusComment(id);
    else setTarget(id);
  }, [target]);

  useEffect(() => {
    const followHash = () => setTarget(window.location.hash.match(/^#comment-([\da-f-]+)$/i)?.[1] ?? "");
    followHash();
    window.addEventListener("hashchange", followHash);
    return () => window.removeEventListener("hashchange", followHash);
  }, []);

  // A deep link and ordinary scrolling share the same ordered pagination cursor.
  const found = byId.has(target);
  const position = useResource(target && !found && nextPage !== 1 ? target : null,
    init => getForumCommentPosition(postId, target, PAGE_SIZE, init));
  const targetPage = position.data?.page;
  useEffect(() => {
    if (found) focusComment(target);
  }, [found, target]);

  useEffect(() => {
    if (targetPage && nextPage && nextPage <= targetPage && !loading && !error) loadMore();
  }, [targetPage, nextPage, loading, error, loadMore]);

  const [composer, setComposer] = useState<string>();
  const [body, setBody] = useState("");
  const [anonymous, setAnonymous] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitFailed, setSubmitFailed] = useState(false);

  function compose(parent = "top") {
    if (!user) return openLoginModal();
    setComposer(parent);
    setSubmitFailed(false);
  }

  async function submit() {
    const replyTo = composer === "top" ? undefined : composer;
    setSubmitting(true);
    setSubmitFailed(false);
    try {
      const added = await createForumComment({ postId, replyTo, content: body.trim(), isAnonymous: anonymous });
      setComments(previous => {
        const updated = previous.map(row => row.id === replyTo
          ? { ...row, repliesCount: (row.repliesCount ?? 0) + 1 } : row);
        // An unfinished thread loads the new comment in order via the same cursor.
        return nextPage || updated.some(row => row.id === added.id) ? updated : [...updated, added];
      });
      onCreated();
      setBody("");
      setAnonymous(false);
      setComposer(undefined);
      setTarget(added.id);
    } catch {
      setSubmitFailed(true);
    } finally {
      setSubmitting(false);
    }
  }

  const form = composer && (
    <>
      <ForumPostCommentComposer
        anchorId={composer === "top" ? "composer-top" : `composer-for-comment-${composer}`}
        isReply={composer !== "top"}
        value={body}
        onChange={setBody}
        placeholder={t("comment.writePlaceholder")}
        isAnonymous={anonymous}
        onAnonymousChange={setAnonymous}
        onSubmit={submit}
        onCancel={() => setComposer(undefined)}
        isSubmitDisabled={submitting || isContentEmpty(body)}
        closeAriaLabel={t("common.close")}
        anonymousLabel={t("comment.anonymous")}
        postLabel={t("comment.post")}
      />
      {submitFailed && <p role="alert" className="text-sm text-destructive">{t("common.actionFailed")}</p>}
    </>
  );

  return (
    <section className="mt-6 px-1">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
        <h3 className="flex items-center gap-2 text-lg font-semibold">
          <MessageSquare className="size-5" />
          {t("comment.title", { count: totalCount })}
        </h3>
        <Button size="sm" disabled={submitting} onClick={() => compose()}>
          <Plus className="size-4" /> {t("comment.addComment")}
        </Button>
      </div>
      {composer === "top" && form}
      {!loading && !error && !comments.length && (
        <p className="text-center py-8 text-sm text-muted-foreground">{t("comment.noComments")}</p>
      )}
      <div className="space-y-3">
        {comments.map(comment => (
          <Fragment key={comment.id}>
            <ForumPostCommentCard
              comment={comment}
              currentUserId={user?.id}
              parentComment={comment.replyTo ? byId.get(comment.replyTo) : undefined}
              loadedReplies={replies.get(comment.id)}
              onReply={() => compose(comment.id)}
              onJump={jump}
              onChange={updated => setComments(rows => rows.map(row => row.id === updated.id ? updated : row))}
            />
            {composer === comment.id && form}
          </Fragment>
        ))}
      </div>
      <div ref={loaderRef} />
      {error && <Button onClick={loadMore}>{t("common.loadFailedRetry")}</Button>}
      {position.error && <Button onClick={position.retry}>{t("common.loadFailedRetry")}</Button>}
      {(position.loading || (target && !found && loading)) && (
        <p role="status">{t("comment.loadingTargetReply")}</p>
      )}
    </section>
  );
}
