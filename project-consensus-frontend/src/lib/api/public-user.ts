import { apiGet, buildPaginationQuery, HttpError } from './api-utils';
import type { PublicUser } from '@/types/user';
import type { ForumPost, ForumPostComment } from '@/types/forum';
import type { CourseReview } from '@/types/course';
import type { PaginatedResponse } from '@/types';

/**
 * Get public profile information for a specific user
 */
export async function getPublicUser(userId: string, init?: RequestInit): Promise<PublicUser | null> {
  try {
    return await apiGet<PublicUser>(`/api/accounts/users/${encodeURIComponent(userId)}/`, init);
  } catch (error) {
    if (error instanceof HttpError && error.status === 404) return null;
    throw error;
  }
}

/**
 * Get public posts from a specific user (paginated)
 */
export async function getPublicUserPosts(
  userId: string,
  params?: { page?: number; pageSize?: number },
  init?: RequestInit,
): Promise<PaginatedResponse<ForumPost>> {
  const qs = buildPaginationQuery(params);
  return apiGet<PaginatedResponse<ForumPost>>(
    `/api/accounts/users/${encodeURIComponent(userId)}/posts/${qs}`, init,
  );
}

/**
 * Get public comments from a specific user (paginated)
 */
export async function getPublicUserComments(
  userId: string,
  params?: { page?: number; pageSize?: number },
  init?: RequestInit,
): Promise<PaginatedResponse<ForumPostComment>> {
  const qs = buildPaginationQuery(params);
  return apiGet<PaginatedResponse<ForumPostComment>>(
    `/api/accounts/users/${encodeURIComponent(userId)}/comments/${qs}`, init,
  );
}

/**
 * Get public reviews from a specific user (paginated)
 */
export async function getPublicUserReviews(
  userId: string,
  params?: { page?: number; pageSize?: number },
  init?: RequestInit,
): Promise<PaginatedResponse<CourseReview>> {
  const qs = buildPaginationQuery(params);
  return apiGet<PaginatedResponse<CourseReview>>(
    `/api/accounts/users/${encodeURIComponent(userId)}/reviews/${qs}`, init,
  );
}
