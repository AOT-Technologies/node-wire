// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useState, type ReactNode } from 'react';
import { CopyButton } from './CodeBlock';
import { Icon } from './Icon';
import base from './CodeBlock.module.css';
import css from './JsonTree.module.css';

export interface JsonTreeProps {
  value: unknown;
  /** Header label ("ctx"). */
  title?: ReactNode;
  /** Show the Copy button (default true). */
  copy?: boolean;
  /** Objects/arrays nested deeper than this start collapsed (default 2; the root is depth 0). */
  openDepth?: number;
}

type Branch = Record<string, unknown> | unknown[];
const isBranch = (v: unknown): v is Branch => typeof v === 'object' && v !== null;
const entriesOf = (v: Branch): [string, unknown][] => (Array.isArray(v) ? v.map((x, i) => [String(i), x]) : Object.entries(v));
const sizeText = (v: Branch) => {
  const n = Array.isArray(v) ? v.length : Object.keys(v).length;
  return Array.isArray(v) ? `${n} ${n === 1 ? 'item' : 'items'}` : `${n} ${n === 1 ? 'key' : 'keys'}`;
};

function Leaf({ value }: { value: unknown }) {
  if (typeof value === 'string') return <span className={css.str}>{JSON.stringify(value)}</span>;
  if (typeof value === 'number') return <span className={css.num}>{String(value)}</span>;
  if (typeof value === 'boolean' || value === null || value === undefined) return <span className={css.lit}>{String(value ?? null)}</span>;
  return <span>{JSON.stringify(value)}</span>;
}

interface NodeProps {
  name: string | null; isIndex: boolean; value: unknown; path: string; depth: number; last: boolean;
  isOpen: (path: string, depth: number) => boolean; toggle: (path: string, open: boolean) => void;
}

function Node({ name, isIndex, value, path, depth, last, isOpen, toggle }: NodeProps) {
  const comma = last ? '' : ',';
  const key = name == null ? null : <><span className={isIndex ? css.index : css.key}>{isIndex ? name : JSON.stringify(name)}</span>: </>;
  if (!isBranch(value)) return <div className={css.line} style={{ ['--depth' as string]: depth }}>{key}<Leaf value={value} />{comma}</div>;
  const arr = Array.isArray(value);
  const [l, r] = arr ? ['[', ']'] : ['{', '}'];
  const kids = entriesOf(value);
  if (!kids.length) return <div className={css.line} style={{ ['--depth' as string]: depth }}>{key}{l}{r}{comma}</div>;
  const open = isOpen(path, depth);
  const label = `${open ? 'Collapse' : 'Expand'} ${name ?? 'root'}`;
  return (
    <>
      <div className={css.line} style={{ ['--depth' as string]: depth }}>
        <button type="button" className={css.toggle} aria-expanded={open} aria-label={label} onClick={() => toggle(path, !open)}>
          <Icon name={open ? 'chevron-down' : 'chevron-right'} size={16} />
        </button>
        {key}{l}
        {!open && <><button type="button" className={css.summary} tabIndex={-1} aria-hidden onClick={() => toggle(path, true)}>… {sizeText(value)}</button>{r}{comma}</>}
      </div>
      {open && kids.map(([k, v], i) => (
        <Node key={k} name={k} isIndex={arr} value={v} path={`${path}/${k}`} depth={depth + 1} last={i === kids.length - 1} isOpen={isOpen} toggle={toggle} />
      ))}
      {open && <div className={css.line} style={{ ['--depth' as string]: depth }}>{r}{comma}</div>}
    </>
  );
}

/** JSON viewer with collapsible objects/arrays, Expand all / Collapse all, and Copy (pretty JSON). */
export function JsonTree({ value, title, copy = true, openDepth = 2 }: JsonTreeProps) {
  // Explicit per-path choices win; otherwise `depth < limit` decides. Expand/Collapse all reset the choices.
  const [limit, setLimit] = useState(openDepth);
  const [choice, setChoice] = useState<Record<string, boolean>>({});
  const isOpen = (path: string, depth: number) => choice[path] ?? depth < limit;
  const toggle = (path: string, open: boolean) => setChoice((c) => ({ ...c, [path]: open }));
  const all = (open: boolean) => { setChoice({}); setLimit(open ? Infinity : 1); };
  return (
    <figure className={base.block}>
      <figcaption className={base.head}>
        <span className={base.title}>{title}</span>
        <span className={css.actions}>
          <button type="button" className={base.more} data-control="" onClick={() => all(true)}>Expand all</button>
          <button type="button" className={base.more} data-control="" onClick={() => all(false)}>Collapse all</button>
          {copy && <CopyButton text={JSON.stringify(value, null, 2)} />}
        </span>
      </figcaption>
      <div className={`${base.pre} ${css.tree}`} tabIndex={0} aria-label={typeof title === 'string' ? `${title} JSON` : 'JSON'}>
        <Node name={null} isIndex={false} value={value} path="" depth={0} last isOpen={isOpen} toggle={toggle} />
      </div>
    </figure>
  );
}
