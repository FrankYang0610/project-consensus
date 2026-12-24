import type {
  Teacher,
  TeacherCourseRef,
  PaginatedResponse,
  FetchTeachersParams,
} from "@/types";
import { apiGet, HttpError } from "./api-utils";

export interface TeacherStats {
  teachers: number;
}

/**
 * Fetch teacher stats (total count)
 * @param init - Optional fetch init options
 * @returns Teacher stats object
 */
export async function fetchTeacherStats(
  init?: RequestInit
): Promise<TeacherStats> {
  return apiGet<TeacherStats>("/api/teachers/stats/", init);
}

/**
 * Fetch a single teacher by ID
 * @param teacherId - Teacher UUID
 * @param init - Optional fetch init options
 * @returns Teacher object or null if not found
 */
export async function fetchTeacherById(
  teacherId: string,
  init?: RequestInit
): Promise<Teacher | null> {
  try {
    const data = await apiGet<Teacher>(
      `/api/teachers/${encodeURIComponent(teacherId)}/`,
      init
    );
    return data ?? null;
  } catch (error) {
    if (error instanceof HttpError && error.status === 404) {
      return null; // Missing teacher is not an error
    }
    throw error;
  }
}

/**
 * Fetch courses taught by a specific teacher
 * @param teacherId - Teacher UUID
 * @param init - Optional fetch init options
 * @returns Array of course references
 */
export async function fetchTeacherCourses(
  teacherId: string,
  init?: RequestInit
): Promise<TeacherCourseRef[]> {
  return apiGet<TeacherCourseRef[]>(`/api/teachers/${encodeURIComponent(teacherId)}/courses/`, init);
}

/**
 * Search/list teachers with optional filters and pagination
 * @param params - Search and pagination parameters
 * @param init - Optional fetch init options
 * @returns Paginated teacher list
 */
export async function fetchTeachers(
  params?: FetchTeachersParams,
  init?: RequestInit
): Promise<PaginatedResponse<Teacher>> {
  const q = params?.q?.trim();
  const page = Math.max(params?.page ?? 1, 1);
  const pageSize = Math.max(params?.pageSize ?? 20, 1);
  const ordering = params?.ordering;

  const qs = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
  if (q) qs.set('q', q);
  if (ordering) qs.set('ordering', ordering);
  const path = q ? 'search-splink/' : '';
  return apiGet<PaginatedResponse<Teacher>>(`/api/teachers/${path}?${qs}`, init);
}

