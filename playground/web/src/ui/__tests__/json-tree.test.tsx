// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { JsonTree } from '..';
import './helpers';

const value = { tenant: 'acme', steps: { s1: { status: 'ok', output: { items: [1, 2] } } }, empty: {} };

describe('JsonTree', () => {
  it('renders JSON with nodes deeper than openDepth collapsed', () => {
    render(<JsonTree title="ctx" value={value} openDepth={2} />);
    expect(screen.getByText('"tenant"')).toBeInTheDocument();
    expect(screen.getByText('"acme"')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Expand s1' })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByText('… 2 keys')).toBeInTheDocument();
    expect(screen.queryByText('"output"')).not.toBeInTheDocument();
    // Empty objects have no toggle.
    expect(screen.queryByRole('button', { name: /empty/ })).not.toBeInTheDocument();
  });

  it('toggles one property, and expands / collapses everything', async () => {
    const user = userEvent.setup();
    render(<JsonTree title="ctx" value={value} />);
    await user.click(screen.getByRole('button', { name: 'Collapse steps' }));
    expect(screen.queryByText('"s1"')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Expand steps' }));
    expect(screen.getByText('"s1"')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Expand all' }));
    expect(screen.getByText('"items"')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Collapse all' }));
    expect(screen.queryByText('"tenant"')).toBeInTheDocument();
    expect(screen.queryByText('"s1"')).not.toBeInTheDocument();
  });
});
