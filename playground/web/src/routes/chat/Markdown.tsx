// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Assistant replies as Markdown (loaded lazily). Raw HTML stays off: react-markdown escapes it.
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { CodeBlock, Text, TextLink } from '../../ui';
import css from './ChatPage.module.css';

const components: Components = {
  p: ({ children }) => <Text role="body">{children}</Text>,
  h1: ({ children }) => <Text role="h3" as="h3">{children}</Text>,
  h2: ({ children }) => <Text role="h3" as="h3">{children}</Text>,
  h3: ({ children }) => <Text role="h3" as="h4">{children}</Text>,
  a: ({ href, children }) => <TextLink href={href} external>{children}</TextLink>,
  pre: ({ children }) => <>{children}</>,
  code: ({ className, children }) => {
    const text = String(children ?? '');
    const block = /language-/.test(className ?? '') || text.includes('\n');
    return block ? <CodeBlock code={text.replace(/\n$/, '')} maxLines={20} /> : <Text role="code">{children}</Text>;
  },
};

export default function Markdown({ text }: { text: string }) {
  return (
    <div className={css.markdown}>
      <ReactMarkdown components={components} remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
    </div>
  );
}
