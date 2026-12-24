'use client';

import { useParams } from 'next/navigation';
import { ProfileOverview } from '@/components/ProfileOverview';
import { SiteNavigation } from '@/components/SiteNavigation';
import { Button } from '@/components/ui/button';
import { useI18n } from '@/hooks/use-i18n';
import { useResource } from '@/hooks/use-resource';
import { getPublicUser } from '@/lib/api/public-user';

export default function PublicUserPage() {
  const { userId } = useParams<{ userId: string }>();
  const { t } = useI18n();
  const { data: user, loading, error, retry } = useResource(userId, init => getPublicUser(userId, init));
  return (
    <>
      <SiteNavigation />
      {user ? <ProfileOverview user={user} publicView /> : (
        <main className="max-w-6xl mx-auto px-4 py-20 text-center">
          {loading && <p role="status">{t('common.loading')}</p>}
          {error && <Button variant="outline" onClick={retry}>{t('common.loadFailedRetry')}</Button>}
          {user === null && <h1 className="text-2xl font-semibold">{t('profile.notFound')}</h1>}
        </main>
      )}
    </>
  );
}
