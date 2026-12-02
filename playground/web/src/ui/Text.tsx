// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import type { ElementType, ReactNode } from 'react';
import css from './Text.module.css';

export type TextRole = 'display' | 'h1' | 'h2' | 'h3' | 'body' | 'small' | 'caption' | 'label' | 'code';
export type TextTone = 'default' | 'fg2' | 'muted' | 'inverse';

const DEFAULT_TAG: Record<TextRole, ElementType> = {
  display: 'h1', h1: 'h1', h2: 'h2', h3: 'h3', body: 'p', small: 'p', caption: 'p', label: 'span', code: 'code',
};

export interface TextProps {
  role: TextRole;
  /** Unset: the role's own colour (label and caption are muted, the rest are fg). */
  tone?: TextTone;
  as?: keyof React.JSX.IntrinsicElements;
  truncate?: boolean;
  /** Semibold weight, for emphasis inside body/small rows (titles of list rows). */
  strong?: boolean;
  id?: string;
  children: ReactNode;
}

export function Text({ role, tone, as, truncate, strong, id, children }: TextProps) {
  const Tag = (as ?? DEFAULT_TAG[role]) as ElementType;
  return (
    <Tag
      id={id}
      className={css.text}
      data-role={role}
      data-tone={tone}
      data-truncate={truncate ? 'true' : undefined}
      data-strong={strong ? 'true' : undefined}
    >
      {children}
    </Tag>
  );
}
