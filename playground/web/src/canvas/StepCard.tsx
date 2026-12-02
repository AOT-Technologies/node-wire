// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Presentational circuit step: used inside the React Flow node and in /kit. No store, no handles.
import type { ReactNode } from 'react';
import { Icon } from '../ui';
import css from './StepCard.module.css';

export type StepCardStatus = 'ok' | 'failed' | 'skipped' | 'running' | 'not_run' | 'reused';

export interface StepCardProps {
  /** "SLACK", "TRIGGER", "CONDITION". */
  kindLabel: string;
  title: string;
  /** Mono line under the title: "config: sandbox", "error: channel_not_found", a warning text. */
  sub?: string;
  tile: ReactNode;
  status?: StepCardStatus;
  /** Badge text override (a condition's "true"); defaults to the status word. */
  badge?: string;
  /** hard = dashed border (config/inputs missing); type = amber icon before `sub`. */
  warn?: 'hard' | 'type' | null;
  selected?: boolean;
  /** Step number badge (top-left). */
  number?: number;
}

const WORD: Record<StepCardStatus, string> = {
  ok: 'ok', failed: 'failed', skipped: 'skipped', running: 'running', not_run: 'not run', reused: 'reused',
};

export function StepCard({ kindLabel, title, sub, tile, status, badge, warn, selected, number }: StepCardProps) {
  return (
    <div
      className={css.card}
      data-status={status}
      data-warn={warn ?? undefined}
      data-selected={selected ? 'true' : undefined}
    >
      {number != null && <span className={css.num}><span className="nw-visually-hidden">Step </span>{number}</span>}
      <span className={css.tile} aria-hidden="true">{tile}</span>
      <span className={css.text}>
        <span className={css.head}>
          <span className={css.kind}>{kindLabel}</span>
          {status && (
            <span className={css.badge} data-status={status}>
              {status === 'running' && <span className={css.spin}><Icon name="loader" size={16} spin /></span>}
              {status === 'failed' && <span className={css.failIcon}><Icon name="ban" size={16} /></span>}
              {(status === 'ok' || status === 'reused') && <span className={css.dot} data-c="ok" />}
              {(status === 'skipped' || status === 'not_run') && <span className={css.dot} data-c="skip" />}
              {badge ?? WORD[status]}
            </span>
          )}
        </span>
        <span className={css.title}>{title}</span>
        {sub && (
          <span className={css.sub}>
            {warn === 'type' && <span className={css.amber}><Icon name="alert-triangle" size={16} label="Type warning" /></span>}
            {warn === 'hard' && <span className="nw-visually-hidden">Needs attention: </span>}
            <span className={css.subText}>{sub}</span>
          </span>
        )}
      </span>
    </div>
  );
}
