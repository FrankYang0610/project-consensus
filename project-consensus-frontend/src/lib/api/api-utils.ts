export function getAPIBaseUrl(): string {
  const base = process.env.NEXT_PUBLIC_API_BASE_URL || '';
  if (typeof window !== 'undefined' || (base && !base.startsWith('/'))) return base;

  // Server-side Wiki requests need a configured origin, never the incoming Host.
  const site = process.env.NEXT_PUBLIC_SITE_URL;
  if (!site) throw new Error('Set NEXT_PUBLIC_SITE_URL for a same-origin API or supply an absolute NEXT_PUBLIC_API_BASE_URL.');
  return new URL(base || '/', site).href.replace(/\/$/, '');
}

// Build a standard pagination query string from page and pageSize
export function buildPaginationQuery(params?: { page?: number; pageSize?: number }): string {
  const q = new URLSearchParams();
  if (params?.page) q.set('page', String(params.page));
  if (params?.pageSize) q.set('page_size', String(params.pageSize));
  const qs = q.toString();
  return qs ? `?${qs}` : '';
}

export class HttpError extends Error {
  constructor(
    method: string,
    readonly url: string,
    readonly status: number,
    readonly body: string,
  ) {
    super(`${method} ${url.split('?', 1)[0]} failed (${status})`);
    this.name = 'HttpError';
  }
}

let apiToken: Promise<string> | undefined;
const sessionChanges = new Set(['/api/accounts/login/', '/api/accounts/register/', '/api/accounts/logout/']);

function csrfCookie() {
  const prefix = 'csrftoken=';
  return document.cookie.split(/;\s*/).find(c => c.startsWith(prefix))?.slice(prefix.length);
}

async function loadToken(): Promise<string> {
  const { csrfToken } = await apiGet<{ csrfToken?: string }>('/api/accounts/csrf/', {
    cache: 'no-store',
  });
  // During a rolling upgrade the older endpoint only sets a cookie.
  const value = csrfToken || csrfCookie();
  if (!value) throw new Error('CSRF token missing');
  return value;
}

async function getCSRFToken(): Promise<string> {
  // An app-domain cookie may belong to another service. Only the API can
  // supply its host-only token. Keep it in memory for the current page.
  const sameHost = new URL(getAPIBaseUrl(), location.origin).hostname === location.hostname;
  if (sameHost) {
    const cookie = csrfCookie();
    if (cookie) return cookie;
  }
  apiToken ??= loadToken().then(
    value => {
      if (sameHost) apiToken = undefined;
      return value;
    },
    error => {
      apiToken = undefined;
      throw error;
    },
  );
  return apiToken;
}

type Method = 'GET' | 'POST' | 'PATCH' | 'DELETE';

async function request(method: Method, path: string, body?: unknown, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  headers.set('Accept', 'application/json');
  if (method !== 'GET') headers.set('X-CSRFToken', await getCSRFToken());

  const upload = body instanceof FormData;
  if (upload) headers.delete('Content-Type');
  else if (body !== undefined) headers.set('Content-Type', 'application/json');

  return fetch(getAPIBaseUrl() + path, {
    ...init,
    method,
    headers,
    credentials: 'include',
    body: upload ? body : JSON.stringify(body),
  });
}

async function checkedRequest(method: Method, path: string, body?: unknown, init?: RequestInit) {
  const response = await request(method, path, body, init);
  if (response.status === 403 || (response.ok && sessionChanges.has(path))) apiToken = undefined;
  if (!response.ok) {
    throw new HttpError(method, getAPIBaseUrl() + path, response.status, await response.text());
  }
  return response;
}

export async function apiGet<T>(path: string, init?: RequestInit): Promise<T> {
  return (await checkedRequest('GET', path, undefined, init)).json();
}

export async function apiPost<T>(path: string, body: unknown, init?: RequestInit): Promise<T> {
  return (await checkedRequest('POST', path, body ?? {}, init)).json();
}

export async function apiPatch<T>(path: string, body: unknown, init?: RequestInit): Promise<T> {
  return (await checkedRequest('PATCH', path, body ?? {}, init)).json();
}

export async function apiDeleteVoid(path: string, init?: RequestInit): Promise<void> {
  await checkedRequest('DELETE', path, undefined, init);
}

export function uploadImage(file: File, folder: 'images' | 'avatars', signal?: AbortSignal) {
  const data = new FormData();
  data.append('image', file);
  data.append('folder', folder);
  return apiPost<{ url: string }>('/api/upload/image/', data, { signal });
}
