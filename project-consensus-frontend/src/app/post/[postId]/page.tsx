"use client";

import { use, useState } from "react";
import { notFound, useRouter } from "next/navigation";
import { SiteNavigation } from "@/components/SiteNavigation";
import { ForumPostDetailCard } from "@/components/ForumPostDetailCard";
import { ForumPostCommentList } from "@/components/ForumPostCommentList";
import { Button } from "@/components/ui/button";
import { useI18n } from "@/hooks/use-i18n";
import { useResource } from "@/hooks/use-resource";
import { deleteForumPost, fetchForumPostById, toggleLikeForumPost } from "@/lib/api/forum-post";
import type { ForumPost } from "@/types";

export default function PostPage({ params }: { params: Promise<{ postId: string }> }) {
  const { postId } = use(params);
  const { t } = useI18n();
  const { data, loading, error, retry } = useResource(postId, init => fetchForumPostById(postId, init));
  if (data === null) notFound();

  return (
    <>
      <SiteNavigation />
      <main className="container mx-auto max-w-4xl px-4 py-4 sm:py-8">
        {loading && <p role="status">{t("post.loading")}</p>}
        {error && <Button onClick={retry}>{t("common.loadFailedRetry")}</Button>}
        {data && <PostDetail key={postId} initialPost={data} />}
      </main>
    </>
  );
}

function PostDetail({ initialPost }: { initialPost: ForumPost }) {
  const { t } = useI18n();
  const router = useRouter();
  const [post, setPost] = useState(initialPost);
  const [pending, setPending] = useState<"like" | "delete">();
  const [failed, setFailed] = useState(false);

  async function toggleLike() {
    setFailed(false);
    setPending("like");
    try {
      const { isLiked, likesCount } = await toggleLikeForumPost(post.id);
      setPost(previous => ({ ...previous, isLiked, likesCount }));
    } catch {
      setFailed(true);
    } finally {
      setPending(undefined);
    }
  }

  async function removePost() {
    setFailed(false);
    setPending("delete");
    try {
      await deleteForumPost(post.id);
      router.replace("/");
    } catch {
      setFailed(true);
      setPending(undefined);
    }
  }

  return (
    <>
      <ForumPostDetailCard post={post} onLike={toggleLike} onDelete={removePost} onUpdated={setPost} pending={!!pending} />
      {failed && <p role="alert" className="text-destructive">{t("common.actionFailed")}</p>}
      <ForumPostCommentList
        postId={post.id}
        totalCount={post.commentsCount}
        onCreated={() => setPost(previous => ({ ...previous, commentsCount: previous.commentsCount + 1 }))}
      />
    </>
  );
}
