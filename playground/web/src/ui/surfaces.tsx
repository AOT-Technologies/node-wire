// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import type { AriaAttributes, ReactNode } from 'react';
import { Icon, type IconName } from './Icon';
import css from './surfaces.module.css';

type DataAttrs = { [k: `data-${string}`]: string | undefined };

export interface CardProps extends AriaAttributes, DataAttrs {
  variant?: 'default' | 'interactive' | 'feature' | 'sunken';
  padding?: 'none' | 'sm' | 'md' | 'lg';
  as?: 'div' | 'article' | 'section' | 'li';
  id?: string;
  role?: string;
  children: ReactNode;
}

/** 16px-radius raised surface with a hairline. `interactive` adds the hover tint (wrap a link/button in it). */
export function Card({ variant = 'default', padding = 'md', as: Tag = 'div', children, ...rest }: CardProps) {
  return (
    <Tag className={css.card} data-variant={variant} data-padding={padding} data-control={variant === 'interactive' ? '' : undefined} {...rest}>
      {children}
    </Tag>
  );
}

export interface TileProps {
  /** Monogram ("E", "Sl", "GD"). Ignored when `icon` is set. */
  text?: string;
  icon?: IconName;
  /** md 44 (lists), sm 24 (tables), lg 64 (connector detail header). */
  size?: 'md' | 'sm' | 'lg';
}

/** Connector monogram tile: mono letters (or an icon) on the sunken colour. Decorative. */
export function Tile({ text, icon, size = 'md' }: TileProps) {
  return (
    <span className={css.tile} data-size={size} aria-hidden="true">
      {icon ? <Icon name={icon} size={size === 'sm' ? 16 : size === 'lg' ? 24 : 20} /> : text}
    </span>
  );
}

export type CalloutKind = 'ready' | 'error' | 'warning' | 'info';
const CALLOUT_ICON: Record<CalloutKind, IconName> = { ready: 'circle-check', error: 'ban', warning: 'alert-triangle', info: 'info' };

export interface CalloutProps {
  kind: CalloutKind;
  title?: ReactNode;
  action?: ReactNode;
  /** Hide the leading icon (the dashed info strip in board 04 has none). */
  noIcon?: boolean;
  children?: ReactNode;
}

/** Banner. ready = role=status + fg border; error = role=alert + fail border; warning = run border; info = dashed strip. */
export function Callout({ kind, title, action, noIcon, children }: CalloutProps) {
  const role = kind === 'error' ? 'alert' : kind === 'ready' ? 'status' : undefined;
  return (
    <div className={css.callout} data-kind={kind} role={role}>
      {!noIcon && <span className={css.calloutIcon} data-kind={kind}><Icon name={CALLOUT_ICON[kind]} size={20} /></span>}
      <div className={css.calloutBody}>
        {title && <p className={css.calloutTitle}>{title}</p>}
        {children && <div className={css.calloutText}>{children}</div>}
      </div>
      {action && <div className={css.calloutAction}>{action}</div>}
    </div>
  );
}

export interface InlineStatusProps {
  kind?: 'ok' | 'info' | 'error';
  children: ReactNode;
}

const INLINE_ICON = { ok: 'check', info: 'info', error: 'alert-circle' } as const;

/** Inline role=status message ("Saved. Test the connection…", "Switched to acme-health"). */
export function InlineStatus({ kind = 'ok', children }: InlineStatusProps) {
  return (
    <p className={css.inlineStatus} role="status" data-kind={kind}>
      <span className={css.inlineIcon} data-kind={kind}><Icon name={INLINE_ICON[kind]} size={16} /></span>
      <span>{children}</span>
    </p>
  );
}

export interface EmptyStateProps {
  title: ReactNode;
  body?: ReactNode;
  action?: ReactNode;
  icon?: IconName;
  /** lg = a screen's main empty state (board 05 "No configs for … yet"): h2-sized title, roomier padding. */
  size?: 'md' | 'lg';
}

export function EmptyState({ title, body, action, icon, size = 'md' }: EmptyStateProps) {
  return (
    <div className={css.empty} data-size={size}>
      {icon && <span className={css.emptyIcon}><Icon name={icon} size={24} /></span>}
      <p className={css.emptyTitle}>{title}</p>
      {body && <div className={css.emptyBody}>{body}</div>}
      {action && <div className={css.emptyAction}>{action}</div>}
    </div>
  );
}

export interface DisclosureProps {
  summary: ReactNode;
  defaultOpen?: boolean;
  /** `row` = bordered tool-call row; `card` = chat tool card (16px radius, chevron down, ruled body);
   * `list` = unboxed item in a hairline list (connector Actions); `plain` = "Raw response ›" link-like summary. */
  variant?: 'plain' | 'row' | 'card' | 'list';
  children: ReactNode;
}

/** Native <details>/<summary> with a rotating chevron. */
export function Disclosure({ summary, defaultOpen, variant = 'plain', children }: DisclosureProps) {
  return (
    <details className={css.details} data-variant={variant} open={defaultOpen}>
      <summary className={css.summary} data-control="">
        <span className={css.summaryText}>{summary}</span>
        <span className={css.chevron}><Icon name={variant === 'card' ? 'chevron-down' : 'chevron-right'} size={16} /></span>
      </summary>
      <div className={css.detailsBody}>{children}</div>
    </details>
  );
}

export interface KeyValueProps {
  items: { key: ReactNode; value: ReactNode; mono?: boolean }[];
  /** list = key column + value column; grid = tiles of key over value (run meta). */
  layout?: 'list' | 'grid';
}

export function KeyValue({ items, layout = 'list' }: KeyValueProps) {
  return (
    <dl className={css.kv} data-layout={layout}>
      {items.map((it, i) => (
        <div key={i} className={css.kvRow}>
          <dt className={css.kvKey}>{it.key}</dt>
          <dd className={css.kvValue} data-mono={it.mono ? 'true' : undefined}>{it.value}</dd>
        </div>
      ))}
    </dl>
  );
}
