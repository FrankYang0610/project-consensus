'use client';

import { useApp } from '@/contexts/AppContext';
import { useI18n } from '@/hooks/use-i18n';
import { Button } from '@/components/ui/button';

export function SessionPrompt({ title, message }: { title?: string; message?: string }) {
  const { isLoading, sessionError, retrySession, openLoginModal } = useApp();
  const { t } = useI18n();
  return (
    <main className="max-w-3xl mx-auto px-4 py-16 text-center space-y-4">
      {title && <h1 className="text-2xl font-semibold">{title}</h1>}
      {isLoading && <p role="status">{t('common.loading')}</p>}
      {sessionError && <Button onClick={retrySession}>{t('common.loadFailedRetry')}</Button>}
      {!isLoading && !sessionError && (
        <>
          {message ? <p>{message}</p> : <h1 className="text-2xl font-semibold">{t('profile.notLoggedIn')}</h1>}
          <Button onClick={openLoginModal}>{t('auth.login')}</Button>
        </>
      )}
    </main>
  );
}
