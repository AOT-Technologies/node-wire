// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import type { ReactNode } from 'react';
import { Link } from '@tanstack/react-router';
import { Icon } from './Icon';
import css from './nav.module.css';

export interface BreadcrumbProps {
  items: { label: string; to?: string; params?: Record<string, string> }[];
  /** Landmark name (default "Breadcrumb"); only needed when two breadcrumbs share a page. */
  label?: string;
}

/** nav[aria-label=Breadcrumb] with "/" separators; the last item is the current page. */
export function Breadcrumb({ items, label = 'Breadcrumb' }: BreadcrumbProps) {
  return (
    <nav aria-label={label} className={css.crumbs}>
      <ol className={css.crumbList}>
        {items.map((it, i) => {
          const last = i === items.length - 1;
          return (
            <li key={`${it.label}-${i}`} className={css.crumb}>
              {last || !it.to ? (
                <span aria-current={last ? 'page' : undefined} className={css.crumbCurrent} data-current={last ? 'true' : undefined}>{it.label}</span>
              ) : (
                <Link to={it.to as never} params={it.params as never} className={css.crumbLink}>{it.label}</Link>
              )}
              {!last && <span className={css.crumbSep} aria-hidden="true">/</span>}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

export interface StepperProps {
  steps: { label: string; done?: boolean }[];
  /** Index of the current step. */
  current: number;
  orientation?: 'horizontal' | 'vertical';
  /** Makes steps buttons (jump back to a done step). */
  onStepClick?: (i: number) => void;
  /** Accessible name of the list. */
  label?: string;
}

/** Numbered pills joined by rules (horizontal) or a numbered list (vertical). */
export function Stepper({ steps, current, orientation = 'horizontal', onStepClick, label = 'Progress' }: StepperProps) {
  return (
    <ol className={css.stepper} data-orientation={orientation} aria-label={label}>
      {steps.map((s, i) => {
        const state = i === current ? 'current' : s.done ? 'done' : 'todo';
        const inner = (
          <>
            <span className={css.stepNum} aria-hidden="true">{s.done && i !== current ? <Icon name="check" size={16} /> : i + 1}</span>
            <span className={css.stepLabel}>{s.label}</span>
            {s.done && i !== current && <span className="nw-visually-hidden"> (done)</span>}
          </>
        );
        return (
          <li key={`${s.label}-${i}`} className={css.stepItem}>
              {onStepClick ? (
                <button type="button" className={css.step} data-state={state} data-control="" aria-current={i === current ? 'step' : undefined} onClick={() => onStepClick(i)}>
                  {inner}
                </button>
              ) : (
                <span className={css.step} data-state={state} aria-current={i === current ? 'step' : undefined}>{inner}</span>
              )}
          </li>
        );
      })}
    </ol>
  );
}

export interface ListRowProps {
  to: string;
  params?: Record<string, string>;
  tile: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  meta?: ReactNode;
  status?: ReactNode;
  onPreload?: () => void;
}

/** Linked gallery row: tile, title + description, meta column, status column, chevron. */
export function ListRow({ to, params, tile, title, description, meta, status, onPreload }: ListRowProps) {
  return (
    <Link to={to as never} params={params as never} className={css.row} data-control="" onPointerEnter={onPreload} onFocus={onPreload}>
      <span className={css.rowTile}>{tile}</span>
      <span className={css.rowMain}>
        <span className={css.rowTitle}>{title}</span>
        {description && <span className={css.rowDesc}>{description}</span>}
      </span>
      {meta != null && <span className={css.rowMeta}>{meta}</span>}
      {status != null && <span className={css.rowStatus}>{status}</span>}
      <span className={css.rowChevron}><Icon name="chevron-right" size={16} /></span>
    </Link>
  );
}
