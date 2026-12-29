import assert from 'node:assert/strict';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { test } from 'node:test';
import next from 'next';

// Test the production HTML response. A browser can recover from a server 500
// during hydration and still show the correct course or post.
test('rich text routes can render without server-side jsdom', async t => {
  const app = next({ dev: false });
  await app.prepare();
  const server = createServer(app.getRequestHandler());
  t.after(async () => {
    server.close();
    await app.close();
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');

  const id = '00000000-0000-4000-8000-000000000001';
  for (const path of [`/courses/${id}`, `/post/${id}`, `/courses/${id}/review`, '/post/new']) {
    await t.test(path, async () => {
      const res = await fetch(`http://127.0.0.1:${server.address().port}${path}`, { redirect: 'manual' });
      assert.equal(res.status, 200);
      assert.match(await res.text(), /<main\b/);
    });
  }
});
