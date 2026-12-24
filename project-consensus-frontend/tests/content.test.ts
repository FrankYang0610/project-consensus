import assert from 'node:assert/strict';
import { test } from 'node:test';
import { sanitizeHtml } from '../src/lib/rich-text';
import { allowedImage, localPath, webUrl } from '../src/lib/links';
import { forumClipboardText, stripHtmlTags } from '../src/lib/html-utils';
import { getHighlightParts, validateSearchQuery } from '../src/lib/search-utils';

test('rich text is stable on server renders with the same link and image policy', () => {
  const page = '<p><a href="www.polyu.edu.hk">PolyU</a><img src="https://image.polyu.life/a.png"></p>';
  const clean = sanitizeHtml(page);
  assert.match(clean, /href="https:\/\/www.polyu.edu.hk"/);
  assert.match(clean, /noopener noreferrer nofollow/);
  assert.match(clean, /src="https:\/\/image.polyu.life\/a.png"/);
  assert.equal(sanitizeHtml(clean), clean);
  assert.doesNotMatch(sanitizeHtml('<img src="https://other.example/a.png"><span style="color:red">ok</span>'), /src=|style=/);
  assert.equal(sanitizeHtml('<code class="language-r extra">x</code>'), '<code class="language-r">x</code>');
});

test('plain text entities and the preview placeholder stay text', () => {
  assert.equal(stripHtmlTags('<b>2 &lt; 3 &amp; 4 &gt; 1</b>'), '2 < 3 & 4 > 1');
  assert.equal(sanitizeHtml('<p>Hello<img></p>', '<b>image</b>'), '<p>Hello&lt;b&gt;image&lt;/b&gt;</p>');
  assert.equal(sanitizeHtml('<p>{{x}} + 1</p>'), '<p>{{x}} + 1</p>');
});

test('catalog links distinguish local routes and web pages', () => {
  assert.equal(localPath('/programs/eng/2024?major=ME#spring'), true);
  assert.equal(localPath('//other.example'), false);
  assert.equal(localPath('/\\other.example'), false);
  assert.equal(webUrl('https://www.polyu.edu.hk/en/')?.hostname, 'www.polyu.edu.hk');
  for (const link of ['file:///tmp', 'data:,text', 'https://user@example.org', 'unknown']) {
    assert.equal(webUrl(link), null);
    assert.equal(localPath(link), false);
  }
});

test('search preserves punctuation and non-Latin letters as plain text', () => {
  assert.deepEqual(validateSearchQuery(' R&D    中文  '), { isValid: true, sanitizedValue: 'R&D 中文' });
  assert.equal(validateSearchQuery('x'.repeat(501)).isValid, false);
  assert.equal(validateSearchQuery('李').isValid, true);
  assert.deepEqual(getHighlightParts('C++ (lab)', 'c++')[0], { text: 'C++', isHighlighted: true });
});

test('copied posts and comments never attribute an anonymous message to its owner', () => {
  const comment = {
    id: '1', postId: '2', content: '<p>One</p><p>Two &amp; three</p>',
    author: { id: 'me', name: 'Private name' }, likesCount: 0, createdAt: '2026', isAnonymous: true,
  };
  const post = { ...comment, title: 'Topic', tags: [], commentsCount: 0, viewsCount: 0 };
  assert.equal(forumClipboardText(comment, '匿名'), 'One\nTwo & three\n\n- 匿名');
  assert.equal(forumClipboardText(post, '匿名'), 'Topic\n\nOne\nTwo & three\n\n- 匿名');
  assert.ok(forumClipboardText({ ...comment, isAnonymous: false }, '匿名').endsWith('- Private name'));
});

test('user avatars and uploaded content share the HTTPS image policy', () => {
  const photo = 'https://image.polyu.life/avatars/abc.png';
  assert.equal(allowedImage(photo), photo);
  for (const value of [null, '', 'http://image.polyu.life/a', 'https://other.example/a', 'https://image.polyu.life:8443/a']) {
    assert.equal(allowedImage(value), undefined);
  }
});
