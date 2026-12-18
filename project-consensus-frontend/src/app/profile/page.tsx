'use client';

import { ProfileOverview } from '@/components/ProfileOverview';
import { SiteNavigation } from '@/components/SiteNavigation';
import { SessionPrompt } from '@/components/SessionPrompt';
import { useApp } from '@/contexts/AppContext';

export default function ProfilePage() {
  const { user } = useApp();
  return (
    <>
      <SiteNavigation />
      {user ? <ProfileOverview user={user} publicView={false} /> : <SessionPrompt />}
    </>
  );
}
