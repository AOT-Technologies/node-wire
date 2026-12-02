// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import type { CSSProperties, ElementType, ReactNode } from 'react';
import css from './layout.module.css';

export type Space = 0 | 1 | 2 | 3 | 4 | 5 | 6 | 8 | 10 | 12 | 16 | 24;
type Align = 'start' | 'center' | 'end' | 'baseline' | 'stretch';
type Justify = 'start' | 'center' | 'end' | 'between';

interface LayoutBase {
  gap?: Space;
  as?: keyof React.JSX.IntrinsicElements;
  id?: string;
  role?: string;
  'aria-label'?: string;
  'aria-labelledby'?: string;
  children?: ReactNode;
}

export interface StackProps extends LayoutBase {
  align?: Align;
  justify?: Justify;
}

/** Vertical flow with a token gap. */
export function Stack({ gap = 4, align, justify, as = 'div', children, ...aria }: StackProps) {
  const Tag = as as ElementType;
  return (
    <Tag className={css.stack} data-gap={gap} data-align={align} data-justify={justify} {...aria}>
      {children}
    </Tag>
  );
}

export interface InlineProps extends LayoutBase {
  align?: Align;
  justify?: Justify;
  wrap?: boolean;
}

/** Horizontal flow with a token gap (centred, wraps by default). */
export function Inline({ gap = 2, align = 'center', justify, wrap = true, as = 'div', children, ...aria }: InlineProps) {
  const Tag = as as ElementType;
  return (
    <Tag className={css.inline} data-gap={gap} data-align={align} data-justify={justify} data-wrap={wrap ? 'true' : 'false'} {...aria}>
      {children}
    </Tag>
  );
}

export interface GridProps extends LayoutBase {
  /** A fixed column count, or `auto` to fill with columns no narrower than `min`. */
  columns?: number | 'auto';
  min?: 'card' | 'tile' | 'narrow';
}

export function Grid({ gap = 4, columns = 'auto', min = 'card', as = 'div', children, ...aria }: GridProps) {
  const Tag = as as ElementType;
  const style = typeof columns === 'number' ? ({ '--nw-grid-cols': columns } as CSSProperties) : undefined;
  return (
    <Tag className={css.grid} data-gap={gap} data-columns={typeof columns === 'number' ? 'fixed' : 'auto'} data-min={min} style={style} {...aria}>
      {children}
    </Tag>
  );
}
