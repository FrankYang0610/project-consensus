import { apiGet } from './api-utils';

const endpoints = {
  forumPosts: '/api/forum/posts/stats/',
  courses: '/api/courses/stats/',
  courseReviews: '/api/reviews/stats/',
  teachers: '/api/teachers/stats/',
};

export type SiteStat = keyof typeof endpoints;

export async function fetchSiteStat<K extends SiteStat>(name: K, init?: RequestInit) {
  const stats = await apiGet<Record<K, number>>(endpoints[name], init);
  return stats[name];
}
