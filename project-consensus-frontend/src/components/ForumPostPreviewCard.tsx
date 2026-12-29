"use client";

import { ForumAuthor } from "@/components/ForumAuthor";
import { useForumCopy } from "@/hooks/use-forum-copy";
import { UserAvatar } from "@/components/Avatar";
import * as React from "react";
import Link from "next/link";

import {
  Heart,
  MoreHorizontal,
  Languages,
  FileText,
  Check,
  MessageSquare,
  Calendar,
} from "lucide-react";

import {
  Card,
  CardContent,
  CardHeader,
  CardFooter,
} from "@/components/ui/card";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

import { cn } from "@/lib/utils";
import { truncateHtmlContent } from "@/lib/html-utils";
import { ForumPost } from "@/types";
import { useI18n } from "@/hooks/use-i18n";
import { PreviewLikeButton } from "@/components/PreviewLikeButton";
import { translateForumPost } from "@/lib/api/forum-post";
import { useTranslation } from "@/hooks/use-translation";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { formatRelativeTime } from "@/lib/time-utils";

/**
 * 论坛帖子预览卡片组件属性 / Forum post preview card component props
 */
export interface ForumPostPreviewCardProps {
  post: ForumPost; // 帖子数据 / Post data
  onLike: (postId: string) => Promise<void>;
  className?: string; // 自定义CSS类名（可选） / Custom CSS class name (optional)
  currentUserId?: string; // 当前用户ID（可选） / Current user ID (optional)
}

export function ForumPostPreviewCard({
  post,
  onLike,
  className,
  currentUserId,
}: ForumPostPreviewCardProps) {
  // i18n translation
  const { t, language } = useI18n();
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // Controlled: derive from props
  const { isTranslated, isTranslating, data: translatedPost, error: translateError, handleTranslate } = useTranslation(
    () => translateForumPost(post.id, language),
    `${language}:${post.id}:${post.updatedAt}`,
  );
  const { isDropdownOpen, setIsDropdownOpen, handleCopyText, isCopySuccess, copyFailed } = useForumCopy(post);

  const handleTranslateClick = (e: React.MouseEvent) => {
    e.preventDefault();
    e.stopPropagation();
    handleTranslate();
  };


  return (
    <Card
      className={cn(
        "hover:shadow-md transition-shadow duration-200 flex flex-col gap-2 py-3",
        className
      )}
    >
      <CardHeader className="pb-0 pt-0 px-4">
        <div className="flex items-start justify-between">
          <div className="flex min-w-0 items-center space-x-2 group">
            <div className="relative">
                <UserAvatar
                  name={post.author.name} avatarUrl={post.author.avatar}
                  userId={post.author.id} isAnonymous={post.isAnonymous} size={32} className="size-8 text-xs"
                />
            </div>
            <div className="flex min-w-0 flex-col wrap-anywhere">
              <ForumAuthor item={post} currentUserId={currentUserId} />
              <div className="flex items-center gap-1 text-xs text-muted-foreground flex-wrap">
                <Calendar className="w-3 h-3" />
                <span>{t("post.createdAt", { date: formatRelativeTime(post.createdAt, t, language) })}</span>
                {post.isEdited && post.updatedAt && (
                  <>
                    <span>•</span>
                    <span>{t("post.updatedAt", { date: formatRelativeTime(post.updatedAt, t, language) })}</span>
                  </>
                )}
              </div>
            </div>
          </div>
        </div>
      </CardHeader>

      <Link
        prefetch={false}
        href={`/post/${post.id}`}
        className="block"
      >
        <CardContent className="pt-0 pb-0 px-4 flex flex-col cursor-pointer gap-1">
          <div className="flex items-center justify-between">
            <h3 className="text-base font-semibold line-clamp-2 sm:line-clamp-1 wrap-anywhere flex-1">
              {isTranslated && !translateError && translatedPost?.title ? translatedPost.title : post.title}
            </h3>
          </div>
          {isTranslated && translateError ? (
            <p className="text-red-500 text-sm mb-1 min-h-[3.25em]">{t(translateError)}</p>
          ) : (
            <p className="text-muted-foreground text-sm leading-relaxed mb-1 wrap-anywhere line-clamp-2 min-h-[3.25em]">
              {isTranslated && translatedPost?.content
                ? truncateHtmlContent(translatedPost.content, 150, t('common.imagePlaceholder'))
                : truncateHtmlContent(post.content, 150, t('common.imagePlaceholder'))}
            </p>
          )}
        </CardContent>
      </Link>

      {post.tags.length > 0 && (
        <div className="px-4 mt-1">
          <div className="flex flex-wrap gap-1">
            {post.tags.map((tag) => (
              <button
                key={tag}
                type="button"
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  // Merge current URL params and append tag
                  const params = new URLSearchParams(searchParams.toString());
                  // prevent duplicating the same tag
                  const existing = params.getAll('tags');
                  if (!existing.includes(tag)) {
                    params.append('tags', tag);
                  }
                  router.push(`${pathname}?${params.toString()}`);
                }}
                className="inline-flex items-center wrap-anywhere px-1.5 py-0.5 rounded-full text-[11px] font-medium bg-secondary text-secondary-foreground hover:bg-secondary/80 transition-transform duration-150 hover:scale-[1.03] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 cursor-pointer"
                title={`#${tag}`}
                aria-label={`Filter by tag ${tag}`}
              >
                #{tag}
              </button>
            ))}
          </div>
        </div>
      )}

      <CardFooter className="pt-0 px-4 mt-auto">
        <div className="flex items-center justify-between w-full">
          <div className="flex items-center space-x-3">
            <PreviewLikeButton item={post} icon={Heart} onLike={onLike} />

            <span
              className={cn(
                buttonVariants({ variant: "ghost", size: "sm" }),
                "h-7 px-2 text-xs min-w-0 cursor-default select-none pointer-events-none"
              )}
              aria-label={t('comment.title', { count: post.commentsCount })}
              role="status"
              tabIndex={-1}
            >
              <MessageSquare className="w-3 h-3 mr-1 flex-shrink-0" />
              <span className="truncate">{post.commentsCount}</span>
            </span>

            <Button
              variant="ghost"
              size="sm"
              onClick={handleTranslateClick}
              className={cn(
                "h-7 px-2 text-xs min-w-0",
                isTranslated
                  ? "text-blue-500 hover:text-blue-600"
                  : "text-gray-500 hover:text-gray-600"
              )}
            >
              <Languages className={cn("w-3 h-3 mr-1 flex-shrink-0", isTranslating && "animate-pulse")} />
              <span className="hidden sm:inline">
                {isTranslating ? t('post.translating') : isTranslated ? t('post.showOriginal') : t('post.translate')}
              </span>
            </Button>
          </div>

          <DropdownMenu open={isDropdownOpen} onOpenChange={setIsDropdownOpen}>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="sm"
                className={cn(
                  "h-7 px-2 text-xs transition-colors min-w-0",
                  isCopySuccess && "text-green-500 hover:text-green-600"
                )}
              >
                {isCopySuccess ? (
                  <Check className="w-3 h-3 mr-1 flex-shrink-0" />
                ) : (
                  <MoreHorizontal className="w-3 h-3 mr-1 flex-shrink-0" />
                )}
                <span className="hidden sm:inline">{isCopySuccess ? t('post.copied') : t('post.more')}</span>
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-40">
              <DropdownMenuItem
                onClick={handleCopyText}
                className="cursor-pointer"
              >
                <FileText className="w-3 h-3 mr-2" />
                <span className="text-xs">{t('post.copyText')}</span>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
          {copyFailed && <span role="alert" className="text-xs text-destructive">{t('post.copyFailed')}</span>}
        </div>
      </CardFooter>
    </Card>
  );
}

export default ForumPostPreviewCard;
