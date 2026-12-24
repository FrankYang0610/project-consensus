import type { PaginatedResponse } from '@/types/api/common';
import type { NotificationItem } from '@/types/api/notification';
import { apiGet, apiPost, getAPIBaseUrl } from './api-utils';

export async function fetchNotifications(params?: { page?: number; pageSize?: number; unreadOnly?: boolean }, init?: RequestInit): Promise<PaginatedResponse<NotificationItem>> {
  const q = new URLSearchParams();
  if (params?.page) q.set('page', String(params.page));
  if (params?.pageSize) q.set('page_size', String(params.pageSize));
  if (params?.unreadOnly) q.set('unreadOnly', '1');
  return apiGet(`/api/notifications/${q.toString() ? `?${q.toString()}` : ''}`, init);
}

export function fetchUnreadCount(signal: AbortSignal) {
  return apiGet<{ count: number; sseEnabled: boolean }>('/api/notifications/unread_count/', { signal });
}

export const readEvent = 'notifications:read';

export async function markRead(id: number) {
  await apiPost('/api/notifications/mark_read/', { id });
  window.dispatchEvent(new Event(readEvent));
}

export async function markAllRead() {
  await apiPost('/api/notifications/mark_all_read/', {});
  window.dispatchEvent(new Event(readEvent));
}

export async function deleteRead() {
  await apiPost('/api/notifications/delete_read/', {});
}

export function openNotificationSSE() {
  return new EventSource(`${getAPIBaseUrl()}/api/notifications/stream/`, { withCredentials: true });
}
