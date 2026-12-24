import DOMPurify from 'isomorphic-dompurify';
import { escapeText } from 'entities/escape';
import { allowedImage, localPath, webUrl } from './links';

const tagAttributes: Record<string, string[]> = {
  A: ['title', 'href'],
  IMG: ['src', 'alt', 'title', 'width', 'height'],
  TH: ['align', 'colspan', 'rowspan'],
  TD: ['align', 'colspan', 'rowspan'],
  OL: ['start'],
  CODE: ['class'],
  PRE: ['class'],
};
const config = {
  ALLOWED_TAGS: [
    'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li', 'br', 'hr',
    'strong', 'b', 'em', 'i', 'u', 's', 'del', 'ins', 'sub', 'sup', 'div', 'span',
    'code', 'pre', 'blockquote', 'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th',
    'a', 'img',
  ],
  ALLOWED_ATTR: Object.values(tagAttributes).flat(),
  ALLOW_ARIA_ATTR: false,
  ALLOW_DATA_ATTR: false,
};

// One shared policy on the server and browser. Install hooks once per module.
DOMPurify.addHook('uponSanitizeAttribute', (node, attr) => {
  const name = attr.attrName;
  if (!tagAttributes[node.nodeName]?.includes(name)) {
    attr.keepAttr = false;
    return;
  }

  const value = attr.attrValue.trim();
  if (name === 'class') {
    attr.attrValue = value.split(/\s+/).filter(c => /^(hljs|(language|hljs)-[\w-]+)$/.test(c)).join(' ');
    attr.keepAttr = Boolean(attr.attrValue);
  } else if (name === 'src') {
    attr.keepAttr = Boolean(allowedImage(value));
  } else if (name === 'href') {
    if (localPath(value) || value.startsWith('#') || value.startsWith('?')) return;
    const href = /^[\w-]+\.[\w.-]+(\/|$)/.test(value) ? 'https://' + value : value;
    attr.keepAttr = Boolean(webUrl(href));
    attr.attrValue = href;
  }
});

DOMPurify.addHook('afterSanitizeAttributes', node => {
  if (node.nodeName === 'A' && node.hasAttribute('href')) {
    node.setAttribute('target', '_blank');
    node.setAttribute('rel', 'noopener noreferrer nofollow');
  }
});

export function sanitizeHtml(html: string, imagePlaceholder?: string) {
  if (imagePlaceholder === undefined) return DOMPurify.sanitize(html, config);
  const preview = html.replace(/<img\b[^>]*>/gi, () => escapeText(imagePlaceholder));
  return DOMPurify.sanitize(preview, { ...config, FORBID_TAGS: ['img'] });
}
