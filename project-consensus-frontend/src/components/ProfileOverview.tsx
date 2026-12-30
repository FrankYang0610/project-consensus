'use client';

import Link from 'next/link';
import { FileText, Heart, MessageSquare, Star, type LucideIcon } from 'lucide-react';
import { UserAvatar } from '@/components/Avatar';
import ClientOnlyTime from '@/components/ClientOnlyTime';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { useApp } from '@/contexts/AppContext';
import { useI18n } from '@/hooks/use-i18n';
import { useResource } from '@/hooks/use-resource';
import { getPublicUserPosts, getPublicUserComments, getPublicUserReviews } from '@/lib/api/public-user';
import { getMyPosts, getMyComments, getMyReviews } from '@/lib/api/user-activity';
import { stripHtmlTags } from '@/lib/html-utils';
import { cn } from '@/lib/utils';
import type { CourseReview, PaginatedResponse, PublicUser, User } from '@/types';
import type { ForumPost, ForumPostComment } from '@/types/forum';

type Activity = ForumPost | ForumPostComment | CourseReview;
const recent = { page: 1, pageSize: 5 };

function ActivityItem({ item }: { item: Activity }) {
  const { t } = useI18n();
  const review = 'courseId' in item;
  const href = review
    ? `/courses/${item.courseId}#review-${item.id}`
    : 'postId' in item ? `/post/${item.postId}#comment-${item.id}` : `/post/${item.id}`;
  return (
    <Link
      href={href} prefetch={false}
      target={review ? undefined : '_blank'} rel="noopener noreferrer"
      className="block p-4 rounded-lg hover:bg-muted/50 border break-words"
    >
      {'title' in item && <h3 className="font-medium mb-1 line-clamp-1">{item.title}</h3>}
      {review && !item.onlyText && item.overallRating != null && (
        <div className="mb-2">
          <span className="text-lg font-bold text-blue-600 dark:text-blue-400">{item.overallRating.toFixed(1)}</span> / 10
        </div>
      )}
      <p className="text-sm text-muted-foreground line-clamp-3 mb-2">{stripHtmlTags(item.content)}</p>
      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <ClientOnlyTime dateString={item.createdAt} />
        {'commentsCount' in item && <span className="flex items-center gap-1"><MessageSquare className="size-3" />{item.commentsCount}</span>}
        {review && !!item.repliesCount && <span className="flex items-center gap-1"><MessageSquare className="size-3" />{item.repliesCount}</span>}
        <span className={cn('flex items-center gap-1', item.isLiked && 'text-red-500')}>
          <Heart className={cn('size-3', item.isLiked && 'fill-current')} />{item.likesCount}
        </span>
        {'replyTo' in item && item.replyTo && <span>{t('profile.activity.recentComments.inReplyTo')}</span>}
        {item.isAnonymous && <Badge variant="secondary">{t('profile.activity.anonymousBadge')}</Badge>}
      </div>
    </Link>
  );
}

type ActivityProps = {
  userId: string;
  section: 'recentPosts' | 'recentComments' | 'recentReviews';
  icon: LucideIcon;
  load: (init: RequestInit) => Promise<PaginatedResponse<Activity>>;
};

function ActivityCard({ userId, section, icon: Icon, load }: ActivityProps) {
  const { t } = useI18n();
  const { loading, error, data, retry } = useResource(userId, load);
  const key = 'profile.activity.' + section;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-xl flex items-center gap-2"><Icon className="size-5" />{t(key + '.title')}</CardTitle>
        <CardDescription>{t(key + '.subtitle')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {loading && <p role="status">{t('common.loading')}</p>}
        {error && <Button variant="outline" onClick={retry}>{t('common.loadFailedRetry')}</Button>}
        {data?.results.length === 0 && <p className="text-center py-8 text-muted-foreground">{t(key + '.empty')}</p>}
        {data?.results.map(item => <ActivityItem key={item.id} item={item} />)}
      </CardContent>
    </Card>
  );
}

type ProfileProps = { publicView: true; user: PublicUser } | { publicView: false; user: User };

export function ProfileOverview({ user, publicView }: ProfileProps) {
  const { user: viewer } = useApp();
  const { t } = useI18n();
  const { id, stats } = user;
  const posts = !publicView || user.showForumPostsPublicly;
  const comments = !publicView || user.showForumPostCommentsPublicly;
  const reviews = !publicView || user.showCourseReviewsPublicly;
  return (
    <main className="max-w-6xl mx-auto px-4 py-8">
      <header className="flex flex-wrap items-start justify-between gap-4 mb-8">
        <div className="min-w-0">
          <h1 className="text-3xl sm:text-4xl font-bold mb-2 wrap-anywhere">{publicView ? user.nickname : t('profile.title')}</h1>
          {!publicView && <p className="text-lg text-muted-foreground">{t('profile.subtitle')}</p>}
        </div>
        {publicView && viewer?.id === id && (
          <Button asChild variant="outline" size="sm"><Link href="/profile">{t('profile.actions.viewPrivate')}</Link></Button>
        )}
        {!publicView && (
          <div className="flex gap-2 flex-wrap">
            <Button asChild variant="outline" size="sm"><Link href={`/user/${id}`}>{t('profile.actions.viewPublic')}</Link></Button>
            <Button asChild variant="outline" size="sm"><Link href="/settings">{t('profile.actions.edit')}</Link></Button>
          </div>
        )}
      </header>
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">
        <aside className="space-y-6">
          <Card>
            <CardContent className="flex flex-col items-center text-center gap-3 pt-6">
              <UserAvatar name={user.nickname} avatarUrl={user.avatar} size={80} className="size-20 text-2xl" />
              <h2 className="text-2xl font-bold break-all">{user.nickname}</h2>
              {user.pronouns && <p className="text-muted-foreground break-all">{user.pronouns}</p>}
              {!publicView && <p className="text-sm text-muted-foreground break-all">{user.username}</p>}
              <Badge variant="secondary">{t('profile.memberFor', { days: stats.joinedDays })}</Badge>
            </CardContent>
          </Card>
          <Card>
            <CardHeader><CardTitle className="text-lg">{t('profile.stats.title')}</CardTitle></CardHeader>
            <CardContent className="grid grid-cols-2 gap-2 sm:gap-4">
              {Object.entries({
                posts: stats.forumPostsCount, comments: stats.forumPostCommentsCount,
                reviews: stats.courseReviewsCount, days: stats.joinedDays,
              }).map(([label, count]) => (
                <div key={label} className="text-center py-3 px-1.5 bg-muted rounded-lg wrap-anywhere">
                  <div className="text-2xl font-bold">{count}</div>
                  <div className="text-sm text-muted-foreground">{t('profile.stats.' + label)}</div>
                </div>
              ))}
            </CardContent>
          </Card>
        </aside>
        <div className="lg:col-span-2 min-w-0 space-y-6">
          {posts && <ActivityCard userId={id} section="recentPosts" icon={FileText}
            load={init => publicView ? getPublicUserPosts(id, recent, init) : getMyPosts(recent, init)} />}
          {comments && <ActivityCard userId={id} section="recentComments" icon={MessageSquare}
            load={init => publicView ? getPublicUserComments(id, recent, init) : getMyComments(recent, init)} />}
          {reviews && <ActivityCard userId={id} section="recentReviews" icon={Star}
            load={init => publicView ? getPublicUserReviews(id, recent, init) : getMyReviews(recent, init)} />}
          {(!posts || !comments || !reviews) && <p className="text-sm text-muted-foreground text-center">{t('profile.privacyNotice')}</p>}
        </div>
      </div>
    </main>
  );
}
