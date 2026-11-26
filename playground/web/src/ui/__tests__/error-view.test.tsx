// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { attemptsText, errorSummary, ErrorView, type NwError } from '..';
import './helpers';

const err: NwError = {
  code: 'NOT_FOUND',
  category: 'BUSINESS',
  message: 'The channel does not exist.',
  details: { channel: '#care' },
  attempts: 1,
  retried: false,
  trace_id: 'abc123',
  vendor_code: 'channel_not_found',
};

describe('attemptsText', () => {
  it('says "not retried" for a non-retryable first attempt', () => {
    expect(attemptsText(err, 3)).toBe('attempt 1 of 3 · not retried (business error)');
  });
  it('plain count for retryable or retried failures; null without attempts', () => {
    expect(attemptsText({ ...err, category: 'RETRYABLE', attempts: 3 }, 3)).toBe('attempt 3 of 3');
    expect(attemptsText({ ...err, retried: true, attempts: 2 })).toBe('attempt 2 of 3');
    expect(attemptsText({ ...err, attempts: undefined })).toBeNull();
  });
});

describe('ErrorView', () => {
  it('leads with code · category, then message, attempts, trace id, ctx path', () => {
    const onRetry = vi.fn();
    const { container } = render(<ErrorView error={err} maxAttempts={3} durationMs={412} ctxPath="post" onRetry={onRetry} />);
    const h = screen.getByRole('heading', { level: 3 });
    expect(h).toHaveTextContent('NOT_FOUND · BUSINESS');
    // Taxonomy is the first text in the view.
    expect(container.textContent!.startsWith('NOT_FOUND · BUSINESS')).toBe(true);
    expect(screen.getByText('The channel does not exist.')).toBeInTheDocument();
    expect(screen.getByText(/attempt 1 of 3 · not retried/)).toBeInTheDocument();
    expect(screen.getByText('412 ms')).toBeInTheDocument();
    expect(screen.getByText('channel_not_found')).toBeInTheDocument();
    expect(screen.getByText(/abc123/)).toHaveTextContent('full detail is in the server logs');
    expect(screen.getByText('ctx.steps.post.error')).toBeInTheDocument();
    expect(screen.getByText('Details · 3 lines')).toBeInTheDocument();
  });

  it('never shows a traceback or raw response', () => {
    const withTrace = { ...err, traceback: 'Traceback (most recent call last):\n  File "x.py"', raw: '<html>500</html>' } as NwError;
    const { container } = render(<ErrorView error={withTrace} />);
    expect(container.textContent).not.toMatch(/Traceback|File "x\.py"|<html>/);
  });

  it('Retry calls onRetry; titleAs changes the heading level; empty details are hidden', async () => {
    const onRetry = vi.fn();
    render(<ErrorView error={{ ...err, details: {} }} titleAs="h2" onRetry={onRetry} input={{ a: 1 }} />);
    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('NOT_FOUND');
    expect(screen.queryByText(/^Details/)).toBeNull();
    expect(screen.getByText('Failed input · 3 lines')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('Copy error copies a plain summary', async () => {
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    render(<ErrorView error={err} maxAttempts={3} ctxPath="ctx.steps.post" />);
    await user.click(screen.getByRole('button', { name: 'Copy error' }));
    const text = writeText.mock.calls[0][0];
    expect(text.split('\n')[0]).toBe('NOT_FOUND · BUSINESS');
    expect(text).toContain('attempt 1 of 3 · not retried');
    expect(text).toContain('saved to ctx.steps.post.error');
    expect(text).toBe(errorSummary(err, undefined, 'ctx.steps.post', 3));
  });
});
