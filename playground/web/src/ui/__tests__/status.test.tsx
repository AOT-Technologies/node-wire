// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { Chip, RUN_STATUS_WORD, Spinner, StatusDot, StatusIcon, StatusLine, type RunStatus } from '..';
import './helpers';

describe('StatusDot', () => {
  it('is decorative unless labelled; maps status and mono', () => {
    const { container } = render(<><StatusDot status="idle" mono /><StatusDot status="fail" label="Failed" /></>);
    const plain = container.querySelector('[data-status="idle"]')!;
    expect(plain).toHaveAttribute('aria-hidden', 'true');
    expect(plain).toHaveAttribute('data-mono', 'true');
    expect(screen.getByRole('img', { name: 'Failed' })).toHaveAttribute('data-status', 'fail');
  });
});

describe('StatusIcon', () => {
  it.each(Object.keys(RUN_STATUS_WORD) as RunStatus[])('%s carries its word as the accessible name', (s) => {
    render(<StatusIcon status={s} />);
    const img = screen.getByRole('img', { name: RUN_STATUS_WORD[s] });
    expect(img.closest('[data-status]')).toHaveAttribute('data-status', s);
  });

  it('running spins; decorative has no name; label overrides', () => {
    const { container } = render(<><StatusIcon status="running" decorative /><StatusIcon status="ok" label="Passed" /></>);
    expect(container.querySelector('[data-spin="true"]')).not.toBeNull();
    expect(screen.getAllByRole('img')).toHaveLength(1);
    expect(screen.getByRole('img', { name: 'Passed' })).toBeInTheDocument();
  });
});

describe('StatusLine and Spinner', () => {
  it('StatusLine shows words with a dot, or a spinner when running', () => {
    const { container } = render(<><StatusLine status="ok">Saved</StatusLine><StatusLine status="run">Building</StatusLine></>);
    expect(screen.getByText('Saved')).toBeInTheDocument();
    expect(container.querySelectorAll('[data-spin="true"]')).toHaveLength(1);
  });

  it('a labelled Spinner is a status region', () => {
    render(<><Spinner label="Loading connectors" /><Spinner /></>);
    expect(screen.getByRole('status')).toHaveTextContent('Loading connectors');
  });
});

describe('Chip', () => {
  it('maps tone/status and renders a dot for tone=status', () => {
    render(<><Chip tone="status" status="ok">Ready</Chip><Chip tone="code">slack.post_message</Chip></>);
    const ready = screen.getByText('Ready').parentElement!;
    expect(ready).toHaveAttribute('data-tone', 'status');
    expect(ready).toHaveAttribute('data-status', 'ok');
    expect(ready.querySelector('[data-status="ok"][aria-hidden="true"]')).not.toBeNull();
    expect(screen.getByText('slack.post_message').parentElement).toHaveAttribute('data-tone', 'code');
  });

  it('becomes a button with onClick', async () => {
    const onClick = vi.fn();
    render(<Chip tone="dashed" icon="plus" onClick={onClick} label="Add a docs link">Add</Chip>);
    const b = screen.getByRole('button', { name: 'Add a docs link' });
    expect(b).toHaveAttribute('data-tone', 'dashed');
    await userEvent.click(b);
    expect(onClick).toHaveBeenCalled();
  });
});
