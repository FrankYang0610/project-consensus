import assert from 'node:assert/strict';
import { afterEach, beforeEach, test } from 'node:test';
import { apiGet, apiPost, getAPIBaseUrl, uploadImage, HttpError } from '../src/lib/api/api-utils';
import i18next from 'i18next';
import { accountErrors } from '../src/lib/api/error-utils';
import { fetchCourseById, fetchCourseReviews, updateCourseReview } from '../src/lib/api/course';
import { readResetLink } from '../src/lib/reset-link';
import { fetchSiteStat } from '../src/lib/api/site-stats';

const siteBase = process.env.NEXT_PUBLIC_SITE_URL;
const originalFetch = globalThis.fetch;
const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL;
beforeEach(() => {
  process.env.NEXT_PUBLIC_API_BASE_URL = 'https://api.example.test';
  Object.assign(globalThis, { location: new URL('https://api.example.test') });
});
afterEach(() => {
  globalThis.fetch = originalFetch;
  Reflect.deleteProperty(globalThis, 'document');
  Reflect.deleteProperty(globalThis, 'location');
  if (siteBase === undefined) delete process.env.NEXT_PUBLIC_SITE_URL;
  else process.env.NEXT_PUBLIC_SITE_URL = siteBase;
  if (apiBase === undefined) delete process.env.NEXT_PUBLIC_API_BASE_URL;
  else process.env.NEXT_PUBLIC_API_BASE_URL = apiBase;
});

test('site counts distinguish an unavailable endpoint from a real zero', async () => {
  const requests: string[] = [];
  globalThis.fetch = async url => {
    requests.push(new URL(String(url)).pathname);
    if (requests.length === 1) return new Response(null, { status: 503 });
    return Response.json(requests.length === 2 ? { courseReviews: 0 } : { teachers: 3815 });
  };
  await assert.rejects(fetchSiteStat('teachers'), { status: 503 });
  assert.equal(await fetchSiteStat('courseReviews'), 0);
  assert.equal(await fetchSiteStat('teachers'), 3815);
  assert.deepEqual(requests, ['/api/teachers/stats/', '/api/reviews/stats/', '/api/teachers/stats/']);
});

test('session writes share one CSRF lookup and keep caller headers', async () => {
  const doc = { cookie: '' };
  Object.assign(globalThis, { document: doc });
  let lookups = 0;
  const tokens: (string | null)[] = [];
  globalThis.fetch = async (url, init) => {
    assert.equal(init?.credentials, 'include');
    if (String(url).endsWith('/csrf/')) {
      lookups++;
      return Response.json({ csrfToken: 'masked' });
    }
    const headers = new Headers(init?.headers);
    assert.equal(headers.get('X-Trace'), 'test');
    tokens.push(headers.get('X-CSRFToken'));
    return Response.json({});
  };
  const post = () => apiPost('/api/action/', {}, { headers: { 'X-Trace': 'test' } });
  await Promise.all([post(), post()]);
  doc.cookie = 'locale=en; csrftoken=rotated';
  await post();
  assert.equal(lookups, 1);
  assert.deepEqual(tokens, ['masked', 'masked', 'rotated']);
});

test('a separate API host issues its own token and rotates it after login', async () => {
  Object.assign(globalThis, {
    location: new URL('https://www.example.test'),
    document: { cookie: 'csrftoken=unrelated-app' },
  });
  let reads = 0;
  const tokens: (string | null)[] = [];
  globalThis.fetch = async (_, init) => {
    if (init?.method === 'GET') return Response.json({ csrfToken: 'api-' + ++reads });
    tokens.push(new Headers(init?.headers).get('X-CSRFToken'));
    return Response.json({});
  };
  await apiPost('/api/accounts/login/', {});
  await apiPost('/api/action/', {});
  await apiPost('/api/accounts/logout/', {});
  assert.deepEqual(tokens, ['api-1', 'api-2', 'api-2']);
});

test('a rejected write can fetch a new token without replaying the action', async () => {
  Object.assign(globalThis, {
    location: new URL('https://www.example.test'),
    document: { cookie: '' },
  });
  let attempts = 0;
  let reads = 0;
  globalThis.fetch = async (_, init) => {
    if (init?.method === 'GET') return Response.json({ csrfToken: 'api-' + ++reads });
    return ++attempts === 1 ? new Response('', { status: 403 }) : Response.json({});
  };
  await assert.rejects(apiPost('/api/action/', {}), HttpError);
  assert.equal(attempts, 1);
  await apiPost('/api/accounts/logout/', {});
  assert.equal(reads, 2);
});

test('the previous server can supply CSRF via Set-Cookie alone', async () => {
  const doc = { cookie: '' };
  Object.assign(globalThis, { document: doc });
  globalThis.fetch = async (_, init) => {
    if (init?.method === 'GET') doc.cookie = 'csrftoken=legacy';
    else assert.equal(new Headers(init?.headers).get('X-CSRFToken'), 'legacy');
    return Response.json({ success: true });
  };
  await apiPost('/api/action/', {});
});

test('a failed CSRF lookup stops the mutation and the next attempt can retry', async () => {
  Object.assign(globalThis, { document: { cookie: '' } });
  const methods: string[] = [];
  globalThis.fetch = async (_, init) => {
    methods.push(init!.method!);
    return methods.length === 1
      ? new Response('unavailable', { status: 503 })
      : Response.json({ csrfToken: 'masked' });
  };
  await assert.rejects(apiPost('/api/action/', {}), HttpError);
  await apiPost('/api/action/', {});
  assert.deepEqual(methods, ['GET', 'GET', 'POST']);
});

test('multipart uploads use the browser boundary and CSRF header', async () => {
  Object.assign(globalThis, { document: { cookie: 'csrftoken=upload' } });
  globalThis.fetch = async (_, init) => {
    const headers = new Headers(init?.headers);
    assert.equal(headers.get('X-CSRFToken'), 'upload');
    assert.equal(headers.get('Content-Type'), null);
    assert.ok(init?.body instanceof FormData);
    assert.equal(init.body.get('folder'), 'images');
    assert.equal((init.body.get('image') as File).name, 'photo.png');
    return Response.json({ url: 'https://image.polyu.life/images/photo.png' });
  };
  await uploadImage(new File(['img'], 'photo.png'), 'images');
});

test('HTTP error messages omit query strings and response bodies', async () => {
  globalThis.fetch = async () => new Response('private data', { status: 400 });
  await assert.rejects(apiGet('/api/search/?q=private'), (error: HttpError) => {
    assert.equal(error.status, 400);
    assert.doesNotMatch(error.message, /private/);
    return true;
  });
});

test('reset links from both mail versions resolve to the same form data', () => {
  const values = 'uid=Mg&token=abc-123&sid=old';
  const expected = { uid: 'Mg', token: 'abc-123', sessionId: 'old' };
  assert.deepEqual(readResetLink({ hash: '#' + values, search: '' }), expected);
  assert.deepEqual(readResetLink({ search: '?' + values, hash: '' }), expected);
});

test('account forms localize server keys and reject unknown response text', async () => {
  const t = await i18next.createInstance().init({ lng: 'en', resources: {} });
  const messages = (status: number, body: string) => accountErrors(new HttpError('POST', '/login', status, body), t);
  assert.deepEqual(messages(400, '{"password":["validation.password.tooShort","validation.password.tooCommon"]}'),
    ['validation.password.tooShort', 'validation.password.tooCommon']);
  assert.deepEqual(messages(429, '{"days_remaining":2}'), ['settings.profile.updateLimitReached']);
  assert.deepEqual(messages(429, '{"detail":"retry later"}'), ['auth.errorTooManyAttempts']);
  assert.deepEqual(messages(400, '{"message":"internal text"}'), ['auth.errorGeneric']);
  assert.deepEqual(messages(403, '<html>Forbidden</html>'), ['auth.errorGeneric']);
  assert.deepEqual(messages(503, 'private stack trace'), ['auth.errorGeneric']);
});

test('course pages distinguish a missing course from a failed request', async () => {
  globalThis.fetch = async () => new Response(null, { status: 404 });
  assert.equal(await fetchCourseById('unknown'), null);
  globalThis.fetch = async () => new Response(null, { status: 503 });
  await assert.rejects(fetchCourseById('unavailable'), { status: 503 });
});

test('edit mode scopes reviews to this user and course and forwards cancellation', async () => {
  const { signal } = new AbortController();
  globalThis.fetch = async (url, init) => {
    const query = new URL(String(url)).searchParams;
    assert.equal(query.get('mine'), '1');
    assert.equal(query.get('courseId'), 'a/b');
    assert.equal(init?.signal, signal);
    return Response.json({ results: [] });
  };
  await fetchCourseReviews({ courseId: 'a/b', mine: true }, { signal });
});

test('review edits distinguish clearing a term from leaving it unchanged', async () => {
  Object.assign(globalThis, { document: { cookie: 'csrftoken=current' } });
  const bodies: unknown[] = [];
  globalThis.fetch = async (_, init) => {
    assert.equal(init?.method, 'PATCH');
    bodies.push(JSON.parse(String(init.body)));
    return Response.json({});
  };
  await updateCourseReview('1', { term: null });
  await updateCourseReview('1', { onlyText: true, overallRating: null, attributes: null });
  assert.deepEqual(bodies, [{ term: null }, { onlyText: true, overallRating: null, attributes: null }]);
});

test('Wiki server fetches resolve same-origin paths against an explicit site', () => {
  process.env.NEXT_PUBLIC_SITE_URL = 'https://www.example.test/';
  assert.equal(getAPIBaseUrl(), 'https://api.example.test');
  process.env.NEXT_PUBLIC_API_BASE_URL = '/django';
  assert.equal(getAPIBaseUrl(), 'https://www.example.test/django');
  delete process.env.NEXT_PUBLIC_API_BASE_URL;
  assert.equal(getAPIBaseUrl(), 'https://www.example.test');
  delete process.env.NEXT_PUBLIC_SITE_URL;
  assert.throws(getAPIBaseUrl, /NEXT_PUBLIC_SITE_URL/);
});
