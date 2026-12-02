// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Assistant replies as Markdown (loaded lazily). Raw HTML stays off: react-markdown escapes it.
// Fenced blocks go to RichBlock: JSON tree/table, sandboxed HTML and SVG previews, CSV tables.
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Icon, Text, TextLink } from '../../ui';
import { RichBlock } from './RichBlock';
import { langOf } from './richContent';
import { imagePolicy } from './safety';
import rich from './RichBlock.module.css';
import css from './ChatPage.module.css';

const components: Components = {
  p: ({ children }) => <Text role="body">{children}</Text>,
  h1: ({ children }) => <Text role="h3" as="h3">{children}</Text>,
  h2: ({ children }) => <Text role="h3" as="h3">{children}</Text>,
  h3: ({ children }) => <Text role="h3" as="h4">{children}</Text>,
  a: ({ href, children }) => <TextLink href={href} external>{children}</TextLink>,
  pre: ({ children }) => <>{children}</>,
  // Remote images never load: fetching one could leak data in its URL (a prompt-injected reply).
  img: ({ src, alt }) => {
    const d = imagePolicy(typeof src === 'string' ? src : undefined);
    if (d.allow) return <img src={src as string} alt={alt ?? ''} className={css.inlineImage} />;
    return (
      <span className={rich.blocked} title={d.carriesData ? 'The image address carries data, a common way to leak it.' : undefined}>
        <Icon name="eye-off" size={16} />
        {d.carriesData
          ? `Blocked an image from ${d.host} whose address carries data`
          : `Image from ${d.host} not loaded${alt ? `: ${alt}` : ''}`}
      </span>
    );
  },
  code: ({ className, children }) => {
    const text = String(children ?? '');
    const block = /language-/.test(className ?? '') || text.includes('\n');
    return block ? <RichBlock lang={langOf(className)} code={text.replace(/\n$/, '')} /> : <Text role="code">{children}</Text>;
  },
};

export default function Markdown({ text }: { text: string }) {
  return (
    <div className={css.markdown}>
      <ReactMarkdown components={components} remarkPlugins={[remarkGfm]}>{text}</ReactMarkdown>
    </div>
  );
}
