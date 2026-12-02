// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import type { ReactNode } from 'react';
import { Icon, type IconName } from './Icon';
import css from './status.module.css';

/** Coarse status for dots and chips. `idle` = not configured / not run (a ring). */
export type Status = 'ok' | 'fail' | 'run' | 'skip' | 'idle';
/** Dots also show `warn` (amber): something needs attention, e.g. a connector with untested configs. */
export type DotStatus = Status | 'warn';
/** Step/run status for icons. */
export type RunStatus = 'ok' | 'failed' | 'skipped' | 'running' | 'not_run' | 'waiting' | 'cancelled';

export const RUN_STATUS_WORD: Record<RunStatus, string> = {
  ok: 'ok', failed: 'failed', skipped: 'skipped', running: 'running', not_run: 'not run', waiting: 'waiting', cancelled: 'cancelled',
};

export interface StatusDotProps {
  status: DotStatus;
  /** Accessible name; without it the dot is decorative (put the word next to it). */
  label?: string;
  /** Monochrome (fg) instead of the status colour: "Ready" / "2 configs" on connector lists. */
  mono?: boolean;
}

export function StatusDot({ status, label, mono }: StatusDotProps) {
  return (
    <span
      className={css.dot}
      data-status={status}
      data-mono={mono ? 'true' : undefined}
      role={label ? 'img' : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    />
  );
}

const RUN_ICON: Record<RunStatus, { icon: IconName; tone: string; spin?: boolean }> = {
  ok: { icon: 'circle-check', tone: 'ok' },
  failed: { icon: 'ban', tone: 'fail' },
  skipped: { icon: 'circle-dashed', tone: 'skip' },
  running: { icon: 'loader', tone: 'run', spin: true },
  not_run: { icon: 'circle', tone: 'skip' },
  waiting: { icon: 'clock', tone: 'run' },
  cancelled: { icon: 'circle-x', tone: 'skip' },
};

export interface StatusIconProps {
  status: RunStatus;
  size?: 16 | 20;
  /** Override the accessible name (defaults to the status word). */
  label?: string;
  /** Decorative: the word is already visible next to it. */
  decorative?: boolean;
}

/** Status icon in its status colour (running spins). Carries the status word as its accessible name. */
export function StatusIcon({ status, size = 16, label, decorative }: StatusIconProps) {
  const s = RUN_ICON[status];
  return (
    <span className={css.icon} data-tone={s.tone} data-status={status}>
      <Icon name={s.icon} size={size} spin={s.spin} label={decorative ? undefined : (label ?? RUN_STATUS_WORD[status])} />
    </span>
  );
}

export interface StatusLineProps {
  status: Status;
  mono?: boolean;
  children: ReactNode;
}

/** Dot + words: "Agent online · MCP via ToolHive", "Saved automatically". */
export function StatusLine({ status, mono, children }: StatusLineProps) {
  return (
    <span className={css.line}>
      {status === 'run' ? <Spinner size={16} /> : <StatusDot status={status} mono={mono} />}
      <span>{children}</span>
    </span>
  );
}

export interface SpinnerProps {
  size?: 16 | 20;
  /** Announced via role=status. Without it the spinner is decorative. */
  label?: string;
}

export function Spinner({ size = 16, label }: SpinnerProps) {
  if (!label) {
    return <span className={css.spinner}><Icon name="loader" size={size} spin /></span>;
  }
  return (
    <span className={css.spinner} role="status">
      <Icon name="loader" size={size} spin />
      <span className="nw-visually-hidden">{label}</span>
    </span>
  );
}

export type ChipTone = 'status' | 'inverse' | 'code' | 'type' | 'dashed' | 'neutral';

export interface ChipProps {
  tone?: ChipTone;
  /** For tone=status: the dot. `idle` draws a ring ("Not configured"). */
  status?: Status;
  /** Monochrome status dot ("Ready"). */
  mono?: boolean;
  icon?: IconName;
  /** Makes the chip a button ("+ Add a docs link"). */
  onClick?: () => void;
  /** Accessible name when the chip is a button and its text is not enough. */
  label?: string;
  /** `md` = a 40px pill with a control border (chat suggestions, the composer's settings chip). */
  size?: 'sm' | 'md';
  children: ReactNode;
}

export function Chip({ tone = 'neutral', status, mono, icon, onClick, label, size = 'sm', children }: ChipProps) {
  const inner = (
    <>
      {tone === 'status' && status && <StatusDot status={status} mono={mono} />}
      {icon && <Icon name={icon} size={16} />}
      <span className={css.chipText}>{children}</span>
    </>
  );
  if (onClick) {
    return (
      <button type="button" className={css.chip} data-tone={tone} data-status={status} data-size={size === 'md' ? 'md' : undefined} data-control="" onClick={onClick} aria-label={label}>
        {inner}
      </button>
    );
  }
  return <span className={css.chip} data-tone={tone} data-status={status} data-size={size === 'md' ? 'md' : undefined}>{inner}</span>;
}
