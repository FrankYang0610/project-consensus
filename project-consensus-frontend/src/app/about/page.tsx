'use client';

import { useResource } from '@/hooks/use-resource';
import { SiteNavigation } from '@/components/SiteNavigation';
import { Card, CardHeader, CardTitle, CardDescription, CardContent, CardFooter } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { useI18n } from '@/hooks/use-i18n';
import { fetchSiteStat, type SiteStat } from '@/lib/api/site-stats';
import Link from 'next/link';

function Count({ name }: { name: SiteStat }) {
  const { t, language } = useI18n();
  const { data, error, retry } = useResource(name, init => fetchSiteStat(name, init));
  return (
    <div className="space-y-1" aria-live="polite">
      <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
        {t(`about.stats.${name}`)}
      </div>
      {error ? (
        <Button variant="outline" size="sm" onClick={retry}>{t('common.loadFailedRetry')}</Button>
      ) : (
        <div className="text-2xl font-semibold tabular-nums">{data?.toLocaleString(language) ?? '—'}</div>
      )}
    </div>
  );
}

export default function AboutPage() {
  const { t } = useI18n();
  return (
    <>
      <SiteNavigation />
      <main className="mx-auto max-w-5xl p-4 sm:p-8 space-y-8 wrap-anywhere">
        <div className="space-y-2">
          <h1 className="text-4xl font-semibold tracking-tight">{t('about.title')}</h1>
          <p className="text-sm text-muted-foreground">{t('about.subtitle')}</p>
        </div>


        <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle>{t('about.whatIsTitle')}</CardTitle>
              <CardDescription>{t('about.whatIsDescription')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <p className="text-sm leading-relaxed">
                {t('about.whatIsContent')}
              </p>
            </CardContent>
            <CardFooter>
              <Button asChild>
                <Link href="/">{t('about.goToHome')}</Link>
              </Button>
            </CardFooter>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>{t('about.repositoryTitle')}</CardTitle>
              <CardDescription>{t('about.repositoryDescription')}</CardDescription>
            </CardHeader>
            <CardContent className="space-y-3">
              <p className="text-sm">{t('about.repositoryContent')}</p>
            </CardContent>
            <CardFooter className="flex-wrap gap-3">
              <Button asChild>
                <a href="https://github.com/FrankYang0610/project-consensus" target="_blank" rel="noopener noreferrer">{t('about.githubRepository')}</a>
              </Button>
              <Button variant="outline" asChild>
                <a href="https://github.com/FrankYang0610/project-consensus/issues" target="_blank" rel="noopener noreferrer">{t('about.viewIssues')}</a>
              </Button>
            </CardFooter>
          </Card>
        </div>

        <Card>
          <CardHeader>
            <CardTitle>{t('about.statsTitle')}</CardTitle>
            <CardDescription>{t('about.statsDescription')}</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="grid gap-6 sm:grid-cols-2 md:grid-cols-4">
              <Count name="forumPosts" />
              <Count name="courses" />
              <Count name="courseReviews" />
              <Count name="teachers" />
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>{t('about.teamTitle')}</CardTitle>
            <CardDescription>{t('about.teamDescription')}</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <a
                href="https://github.com/FivespeedDoc"
                target="_blank"
                rel="noopener noreferrer"
                className="rounded-md border p-4 transition-colors hover:bg-muted/60"
              >
                <div className="font-medium">Jim Yang</div>
                <div className="text-sm text-muted-foreground">{t('about.coCreator')}</div>
              </a>
              <a
                href="https://github.com/FrankYang0610"
                target="_blank"
                rel="noopener noreferrer"
                className="rounded-md border p-4 transition-colors hover:bg-muted/60"
              >
                <div className="font-medium">Frank Yang</div>
                <div className="text-sm text-muted-foreground">{t('about.coCreator')}</div>
              </a>
            </div>
          </CardContent>
        </Card>
      </main>
    </>
  );
}
