// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The node-wire error view used everywhere a call fails: taxonomy first, never a traceback or raw response.
import type { ReactNode } from 'react';
import { Button } from './Button';
import { CodeBlock, CopyButton } from './CodeBlock';
import { Icon } from './Icon';
import { formatDuration } from './format';
import css from './ErrorView.module.css';

export interface NwError {
  code: string;
  category: string;
  message: string;
  details?: unknown;
  attempts?: number;
  retried?: boolean;
  trace_id?: string;
  vendor_code?: string | null;
}

export interface ErrorViewProps {
  error: NwError;
  durationMs?: number | null;
  /** Configured attempt budget (retry policy), for "attempt 1 of 3". Defaults to `error.attempts`. */
  maxAttempts?: number | null;
  input?: unknown;
  /** Step id → shows "saved to ctx.steps.<id>.error". Pass the full path or just the step id. */
  ctxPath?: string;
  onRetry?: () => void;
  actions?: ReactNode;
  /** Heading level context: the title is an h3 by default. */
  titleAs?: 'h2' | 'h3' | 'h4';
}

const RETRYABLE = 'RETRYABLE';

function hasValue(v: unknown) {
  if (v == null) return false;
  if (typeof v === 'object' && Object.keys(v as object).length === 0) return false;
  return true;
}

function json(v: unknown) {
  if (typeof v === 'string') return v;
  try { return JSON.stringify(v, null, 2); } catch { return String(v); }
}

/** "attempt 3 of 3", or "attempt 1 of 3 · not retried (business error)" for a non-retryable failure. */
export function attemptsText(e: NwError, maxAttempts: number | null = 3): string | null {
  if (e.attempts == null) return null;
  const of = Math.max(maxAttempts ?? e.attempts, e.attempts);
  const notRetried = e.retried === false && e.category.toUpperCase() !== RETRYABLE;
  const base = `attempt ${e.attempts} of ${of}`;
  return notRetried ? `${base} · not retried (${e.category.toLowerCase()} error)` : base;
}

function ctxFull(ctxPath: string) {
  if (ctxPath.startsWith('ctx.')) return ctxPath.endsWith('.error') ? ctxPath : `${ctxPath}.error`;
  return `ctx.steps.${ctxPath}.error`;
}

/** Plain-text summary for the Copy button (safe to paste into an issue: values are already redacted). */
export function errorSummary(e: NwError, durationMs?: number | null, ctxPath?: string, maxAttempts?: number | null): string {
  const lines = [`${e.code} · ${e.category}`];
  if (e.vendor_code) lines.push(`vendor code: ${e.vendor_code}`);
  lines.push(e.message);
  const a = attemptsText(e, maxAttempts);
  if (a) lines.push(a);
  if (durationMs != null) lines.push(`duration: ${formatDuration(durationMs)}`);
  if (e.trace_id) lines.push(`trace id: ${e.trace_id}`);
  if (ctxPath) lines.push(`saved to ${ctxFull(ctxPath)}`);
  if (hasValue(e.details)) lines.push(`details: ${json(e.details)}`);
  return lines.join('\n');
}

export function ErrorView({ error, durationMs, maxAttempts = 3, input, ctxPath, onRetry, actions, titleAs: H = 'h3' }: ErrorViewProps) {
  const attempts = attemptsText(error, maxAttempts);
  return (
    <div className={css.view}>
      <div className={css.head}>
        <span className={css.icon}><Icon name="ban" size={20} /></span>
        <H className={css.code}>
          {error.code}
          <span className={css.category}> · {error.category}</span>
        </H>
        <span className={css.headActions}>
          <CopyButton text={errorSummary(error, durationMs, ctxPath, maxAttempts)} label="Copy error" />
        </span>
      </div>

      <p className={css.message}>{error.message}</p>

      <dl className={css.meta}>
        {error.vendor_code && (<div><dt>vendor code</dt><dd>{error.vendor_code}</dd></div>)}
        {attempts && (<div><dt>attempts</dt><dd>{attempts}</dd></div>)}
        {durationMs != null && (<div><dt>duration</dt><dd>{formatDuration(durationMs)}</dd></div>)}
        {error.trace_id && (
          <div>
            <dt>trace id</dt>
            <dd>{error.trace_id} <span className={css.hint}>· full detail is in the server logs</span></dd>
          </div>
        )}
        {ctxPath && (<div><dt>saved to</dt><dd><code>{ctxFull(ctxPath)}</code></dd></div>)}
      </dl>

      {hasValue(error.details) && <CodeBlock title="Details" code={json(error.details)} maxLines={12} copy={false} />}
      {input !== undefined && <CodeBlock title="Failed input" code={json(input)} maxLines={12} copy={false} />}

      {(onRetry || actions) && (
        <div className={css.actions}>
          {onRetry && <Button size="sm" icon="rotate-ccw" onClick={onRetry}>Retry</Button>}
          {actions}
        </div>
      )}
    </div>
  );
}
