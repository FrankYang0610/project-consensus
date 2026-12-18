"use client";

import * as React from "react";
import Link from "next/link";
import { Bell } from "lucide-react";
import { useI18n } from "@/hooks/use-i18n";
import { useApp } from "@/contexts/AppContext";
import { fetchUnreadCount, openNotificationSSE, readEvent } from "@/lib/api/notification";
import { cn } from "@/lib/utils";

export function NotificationBell() {
  const { t } = useI18n();
  const { isLoggedIn } = useApp();
  const [unread, setUnread] = React.useState<number>(0);

  React.useEffect(() => {
    if (!isLoggedIn) return;

    let request: AbortController;
    let stream: EventSource | undefined;
    const refresh = async () => {
      request?.abort();
      request = new AbortController();
      const { signal } = request;
      try {
        const { count, sseEnabled } = await fetchUnreadCount(signal);
        if (signal.aborted) return;
        setUnread(count);
        if (sseEnabled && !stream) {
          stream = openNotificationSSE();
          stream.onmessage = ({ data }) => setUnread(JSON.parse(data).unreadCount);
        }
      } catch {
        if (!signal.aborted) console.warn('Unread count unavailable');
      }
    };
    void refresh();
    window.addEventListener(readEvent, refresh);
    return () => {
      window.removeEventListener(readEvent, refresh);
      request.abort();
      stream?.close();
    };
  }, [isLoggedIn]);

  if (!isLoggedIn) return null;

  return (
    <Link
      prefetch={false}
      href="/notifications"
      className={cn(
        "relative inline-flex items-center justify-center w-9 h-9 rounded-md",
        "hover:bg-accent transition-colors"
      )}
      aria-label={t("notifications.bell")}
      title={t("notifications.bell")}
    >
      <Bell className="w-5 h-5" />
      {unread > 0 && (
        <span
          className={cn(
            "absolute -top-1 -right-1 min-w-[18px] h-[18px] px-1",
            "bg-red-600 text-white text-[11px] font-medium rounded-full",
            "flex items-center justify-center"
          )}
        >
          {unread > 99 ? "99+" : unread}
        </span>
      )}
    </Link>
  );
}
