'use client';

import { createContext, useContext, useState, useEffect, useCallback, useMemo, useRef, type ReactNode } from 'react';
import { User, AppContextType, ThemeMode } from '@/types';
import { apiGet, apiPost, HttpError } from '@/lib/api/api-utils';
import { normalizeLanguage, defaultLanguage } from '@/lib/locale';
import { useTheme } from 'next-themes';
import { useTranslation } from 'react-i18next';
import '@/lib/i18n';

const AppContext = createContext<AppContextType | undefined>(undefined);

export function AppProvider({ children }: { children: ReactNode }) {
  const { i18n } = useTranslation();

  const [user, setUser] = useState<User | null>(null);
  const [session, setSession] = useState<'loading' | 'ready' | 'failed'>('loading');
  const retrySession = useCallback(() => setSession('loading'), []);

  const [loginModalOpen, setLoginModalOpen] = useState(false);

  const { theme, setTheme } = useTheme();
  const [globalLoading, setGlobalLoading] = useState(false);

  useEffect(() => {
    // Remove legacy account caches. Only the Django session establishes identity.
    localStorage.removeItem('user');
    localStorage.removeItem('authToken');
    sessionStorage.removeItem('home-forum-posts');
  }, []);

  useEffect(() => {
    if (session !== 'loading') return;
    const controller = new AbortController();
    const { signal } = controller;
    apiGet<User>('/api/accounts/me/', { signal, cache: 'no-store' }).then(
      user => {
        if (signal.aborted) return;
        setUser(user);
        setSession('ready');
      },
      error => {
        if (signal.aborted) return;
        setSession(error instanceof HttpError && error.status === 401 ? 'ready' : 'failed');
      },
    );
    return () => controller.abort();
  }, [session]);

  useEffect(() => {
    const preferred = localStorage.getItem('language') || navigator.languages[0] || navigator.language;
    const language = normalizeLanguage(preferred) ?? defaultLanguage;
    if (i18n.language !== language) void i18n.changeLanguage(language);
    document.documentElement.lang = language;
  }, [i18n]);

  // Session cookies are shared between tabs. Invalidate the old user's UI
  // without putting identity data or tokens into web storage.
  const sessionChannel = useRef<BroadcastChannel | null>(null);
  useEffect(() => {
    const channel = new BroadcastChannel('consensus-session');
    sessionChannel.current = channel;
    channel.onmessage = () => window.location.reload();
    return () => { channel.close(); sessionChannel.current = null; };
  }, []);
  const announceSessionChange = useCallback(() => {
    sessionChannel.current?.postMessage('changed');
  }, []);

  const logout = useCallback(async () => {
    await apiPost('/api/accounts/logout/', {});
    announceSessionChange();
    setUser(null);
    window.location.reload();
  }, [announceSessionChange]);

  const updateUser = useCallback((updates: Partial<User>) => {
    setUser(previous => previous && { ...previous, ...updates });
  }, []);

  const openLoginModal = useCallback(() => setLoginModalOpen(true), []);
  const closeLoginModal = useCallback(() => setLoginModalOpen(false), []);
  const value = useMemo<AppContextType>(() => ({
    user,
    isLoggedIn: !!user,
    logout,
    updateUser,
    announceSessionChange,

    loginModalOpen,
    openLoginModal,
    closeLoginModal,

    theme: (theme ?? "system") as ThemeMode,
    setTheme,

    isLoading: session === 'loading',
    sessionError: session === 'failed',
    retrySession,
    globalLoading,
    setGlobalLoading,
  }), [user, logout, updateUser, announceSessionChange, loginModalOpen, openLoginModal, closeLoginModal, theme, setTheme, session, retrySession, globalLoading]);

  return (
    <AppContext.Provider value={value}>
      {children}
    </AppContext.Provider>
  );
}

export function useApp() {
  const context = useContext(AppContext);
  if (context === undefined) {
    throw new Error('useApp must be used within an AppProvider');
  }
  return context;
}
