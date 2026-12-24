import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import MarkdownRenderer from '../src/components/wiki/MarkdownRenderer';
import { wikiPageHref, wikiQuery } from '../src/lib/wiki';
import { parseWiki } from '../src/lib/markdown';

test('table of contents uses the actual duplicate and multilingual heading IDs', () => {
  const { headings, tree } = parseWiki('# A **title**\n\n## 學期\n\n## 學期\n\n```\n## not a heading\n```');
  assert.deepEqual(headings.map(item => item.text), ['A title', '學期', '學期']);
  assert.equal(new Set(headings.map(item => item.id)).size, 3);
  const html = renderToStaticMarkup(createElement(MarkdownRenderer, { tree }));
  for (const { id } of headings) assert.ok(html.includes('id="' + id + '"'));
});

test('Wiki renders fixed components, tables and external links as data', () => {
  const { tree } = parseWiki(
    '<Note>Keep {text} literal</Note>\n\n| Term |\n| --- |\n| Summer |\n\n[Reference](https://example.org)',
  );
  const html = renderToStaticMarkup(createElement(MarkdownRenderer, { tree }));
  assert.match(html, /<p[^>]*><span[^>]*border-amber/);
  assert.doesNotMatch(html, /<p[^>]*><div/);
  assert.match(html, /Keep \{text\} literal/);
  assert.match(html, /<table/);
  assert.match(html, /rel="noopener noreferrer"/);
});

test('Wiki keeps only allowed elements and attributes', () => {
  const { tree } = parseWiki('<aside data-internal="local">Keep text</aside>');
  const html = renderToStaticMarkup(createElement(MarkdownRenderer, { tree }));
  assert.match(html, /Keep text/);
  assert.doesNotMatch(html, /data-internal/);
});

test('Wiki routes keep public filters and address a translation by its own slug and language', () => {
  assert.deepEqual(wikiQuery({
    search: ['Room', 'ignored'], category: 'campus', language: 'zh-HK',
    tags: ['labs', 'library'], status: 'draft',
  }), { search: 'Room', category: 'campus', language: 'zh-HK', tags: 'labs,library' });
  assert.equal(wikiQuery({ language: 'unsupported' }).language, undefined);
  assert.equal(wikiPageHref({ slug: 'zh-campus', language: 'zh-HK' }), '/wiki/zh-campus?language=zh-HK');
  assert.equal(wikiPageHref({ slug: 'campus', language: 'en' }), '/wiki/campus?language=en');
});
