import type { Root } from 'hast';
import { toString } from 'hast-util-to-string';
import rehypeAutolinkHeadings from 'rehype-autolink-headings';
import rehypeExternalLinks from 'rehype-external-links';
import rehypeRaw from 'rehype-raw';
import rehypeSanitize, { defaultSchema } from 'rehype-sanitize';
import rehypeSlug from 'rehype-slug';
import remarkGfm from 'remark-gfm';
import remarkParse from 'remark-parse';
import remarkRehype from 'remark-rehype';
import { unified } from 'unified';
import { visit } from 'unist-util-visit';

export interface TocItem {
  id: string;
  text: string;
  depth: number;
}

// Wiki content is data. Only these additional elements have static React mappings.
const processor = unified()
  .use(remarkParse)
  .use(remarkGfm)
  .use(remarkRehype, { allowDangerousHtml: true })
  .use(rehypeRaw)
  .use(rehypeSanitize, {
    ...defaultSchema,
    tagNames: [...defaultSchema.tagNames!, 'callout', 'note', 'warning'],
  })
  .use(rehypeSlug, { prefix: 'user-content-' })
  .use(rehypeAutolinkHeadings, { behavior: 'append' })
  .use(rehypeExternalLinks, { target: '_blank', rel: ['noopener', 'noreferrer'] })
  .freeze();

export function parseWiki(markdown: string) {
  const tree: Root = processor.runSync(processor.parse(markdown));
  const headings: TocItem[] = [];
  visit(tree, 'element', node => {
    const { id } = node.properties;
    if (/^h[1-6]$/.test(node.tagName) && typeof id === 'string') {
      headings.push({ id, depth: Number(node.tagName[1]), text: toString(node) });
    }
  });
  return { tree, headings };
}
