// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { Icon } from './Icon';
import css from './CodeBlock.module.css';

/** Copies text; returns [copied, copy]. `copied` resets after a moment. */
export function useCopy(): [boolean, (text: string) => void] {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);
  const copy = (text: string) => {
    void navigator.clipboard?.writeText(text).then(() => {
      setCopied(true);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1600);
    }, () => {});
  };
  return [copied, copy];
}

/** Small "Copy" pill used by CodeBlock and ErrorView. */
export function CopyButton({ text, label = 'Copy' }: { text: string; label?: string }) {
  const [copied, copy] = useCopy();
  return (
    <button type="button" className={css.copy} data-control="" onClick={() => copy(text)}>
      <Icon name={copied ? 'check' : 'copy'} size={16} />
      <span aria-live="polite">{copied ? 'Copied' : label}</span>
    </button>
  );
}

export interface CodeBlockProps {
  code: string;
  /** Header label ("Error message from node", "Command"). */
  title?: ReactNode;
  /** Show the Copy button (default true). */
  copy?: boolean;
  /** Collapse to this many lines with a "Show full" toggle. */
  maxLines?: number;
  /** Wrap long lines instead of scrolling. */
  wrap?: boolean;
  /** Hide the header entirely (no title, no line count, no copy). */
  bare?: boolean;
}

/** Monospace block: "N lines" header, Copy, optional collapse. No syntax highlighting. */
export function CodeBlock({ code, title, copy = true, maxLines, wrap, bare }: CodeBlockProps) {
  const id = useId();
  const lines = code.split('\n');
  const long = maxLines != null && lines.length > maxLines;
  const [expanded, setExpanded] = useState(false);
  const shown = long && !expanded ? lines.slice(0, maxLines).join('\n') : code;
  const count = `${lines.length} ${lines.length === 1 ? 'line' : 'lines'}`;
  return (
    <figure className={css.block}>
      {!bare && (
        <figcaption className={css.head}>
          <span className={css.title}>
            {title}
            {title ? ' · ' : ''}
            {count}
          </span>
          {copy && <CopyButton text={code} />}
        </figcaption>
      )}
      <pre id={`${id}-pre`} className={css.pre} data-wrap={wrap ? 'true' : undefined} data-collapsed={long && !expanded ? 'true' : undefined} tabIndex={0} aria-label={bare ? 'Code' : undefined}>
        <code>{shown}</code>
      </pre>
      {long && (
        <button type="button" className={css.more} data-control="" aria-expanded={expanded} aria-controls={`${id}-pre`} onClick={() => setExpanded((e) => !e)}>
          <Icon name={expanded ? 'chevron-down' : 'chevron-right'} size={16} />
          {expanded ? 'Show less' : `Show full (${lines.length - maxLines!} more ${lines.length - maxLines! === 1 ? 'line' : 'lines'})`}
        </button>
      )}
    </figure>
  );
}
