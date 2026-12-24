import type { Root } from 'hast';
import { toJsxRuntime } from 'hast-util-to-jsx-runtime';
import { Fragment, jsx, jsxs } from 'react/jsx-runtime';
import { wikiComponents } from './WikiElements';

export default function MarkdownRenderer({ tree, className }: { tree: Root; className?: string }) {
  return (
    <div className={className}>
      {toJsxRuntime(tree, { Fragment, jsx, jsxs, components: wikiComponents })}
    </div>
  );
}
