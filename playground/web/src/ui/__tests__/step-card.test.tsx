// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { StepCard, type StepCardStatus } from '../../canvas/StepCard';
import './helpers';

const base = { kindLabel: 'SLACK', title: 'Post a message', tile: <span>Sl</span> };

describe('StepCard', () => {
  it.each([
    ['ok', 'ok'], ['failed', 'failed'], ['skipped', 'skipped'], ['running', 'running'], ['not_run', 'not run'], ['reused', 'reused'],
  ] as [StepCardStatus, string][])('status=%s shows the word "%s"', (status, word) => {
    const { container } = render(<StepCard {...base} status={status} />);
    expect(container.firstElementChild).toHaveAttribute('data-status', status);
    expect(container.querySelector('[data-status] + *, span[data-status]')).toBeTruthy();
    expect(screen.getByText(word, { exact: false, selector: 'span' })).toBeInTheDocument();
  });

  it('running spins', () => {
    const { container } = render(<StepCard {...base} status="running" />);
    expect(container.querySelector('[data-spin="true"]')).not.toBeNull();
  });

  it('hard warn = dashed state with a hidden "Needs attention" prefix', () => {
    const { container } = render(<StepCard {...base} warn="hard" sub="config: not set" />);
    expect(container.firstElementChild).toHaveAttribute('data-warn', 'hard');
    expect(container.textContent).toContain('Needs attention: config: not set');
  });

  it('type warn adds a labelled warning icon', () => {
    const { container } = render(<StepCard {...base} warn="type" sub="text ← number" />);
    expect(container.firstElementChild).toHaveAttribute('data-warn', 'type');
    expect(screen.getByRole('img', { name: 'Type warning' })).toBeInTheDocument();
  });

  it('badge override, selected and number', () => {
    const { container } = render(<StepCard {...base} kindLabel="CONDITION" status="ok" badge="true" selected number={3} />);
    expect(container.firstElementChild).toHaveAttribute('data-selected', 'true');
    expect(container.textContent).toContain('Step 3');
    // The badge sits on the kind row: "CONDITION" then the badge text.
    expect(container.textContent).toContain('CONDITIONtrue');
    expect(container.textContent).not.toContain('CONDITIONok');
  });

  it('no status, no badge', () => {
    const { container } = render(<StepCard {...base} />);
    expect(container.firstElementChild).not.toHaveAttribute('data-status');
    expect(container.querySelector('span[data-status]')).toBeNull();
  });
});
