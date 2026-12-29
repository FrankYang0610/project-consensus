'use client';

import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { UserAvatar } from '@/components/Avatar';
import {
  Dialog,
  DialogContent,
  DialogTrigger,
  DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { User, Settings, LogOut, ChevronDown } from 'lucide-react';
import { useApp } from '@/contexts/AppContext';
import { useI18n } from '@/hooks/use-i18n';
import { cn } from '@/lib/utils';

export interface UserMenuProps {
  className?: string;
}

export function UserMenu({ className }: UserMenuProps) {
  const { user, logout } = useApp();
  const [logoutError, setLogoutError] = useState(false);
  const [isOpen, setIsOpen] = useState(false);
  const { t } = useI18n();
  const router = useRouter();

  if (!user) {
    return null;
  }

  const handleLogout = async () => {
    try {
      await logout();
      setIsOpen(false);
    } catch {
      setLogoutError(true);
    }
  };

  const handleProfile = () => {
    // Navigate to profile page
    router.push('/profile');
    setIsOpen(false);
  };

  const handleSettings = () => {
    // Navigate to settings page
    router.push('/settings');
    setIsOpen(false);
  };

  return (
    <Dialog open={isOpen} onOpenChange={setIsOpen}>
      <DialogTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          aria-label={user.nickname}
          className={cn("items-center gap-2 max-md:min-h-10", className)}
        >
          {/* User avatar */}
          <UserAvatar name={user.nickname} avatarUrl={user.avatar} size={16} className="size-4 bg-primary text-primary-foreground text-xs" />

          {/* User name - on larger screens */}
          <span className="hidden sm:inline max-w-28 truncate text-sm">
            {user.nickname}
          </span>

          {/* Dropdown arrow */}
          <ChevronDown size={12} />
        </Button>
      </DialogTrigger>

      <DialogContent className="p-0 max-w-sm">
        <DialogTitle className="sr-only">User Menu</DialogTitle>
        <div className="p-4">
          {/* User information header */}
          <div className="flex items-center gap-3 pb-4 pr-7 border-b">
            <UserAvatar name={user.nickname} avatarUrl={user.avatar} className="bg-primary text-primary-foreground text-lg" />
            <div>
              <div className="font-medium wrap-anywhere">{user.nickname}</div>
              <div className="text-sm text-muted-foreground wrap-anywhere">{user.username}</div>
            </div>
          </div>

          {/* Menu options */}
          <div className="py-4 space-y-2">
            <Button
              variant="ghost"
              className="w-full justify-start gap-2"
              onClick={handleProfile}
            >
              <User size={16} />
              {t('auth.profile')}
            </Button>

            <Button
              variant="ghost"
              className="w-full justify-start gap-2"
              onClick={handleSettings}
            >
              <Settings size={16} />
              {t('auth.settings')}
            </Button>

            <div className="pt-2 border-t">
              {logoutError && <p role="alert">{t('auth.errorGeneric')}</p>}
              <Button
                variant="ghost"
                className="w-full justify-start gap-2 text-destructive hover:text-destructive hover:bg-destructive/10"
                onClick={handleLogout}
              >
                <LogOut size={16} />
                {t('auth.logout')}
              </Button>
            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
