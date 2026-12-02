// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { screen } from '@testing-library/react';
import axe from 'axe-core';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import KitPage from '../../kit/KitPage';
import { renderWithRouter } from './helpers';

describe.each(['light', 'dark'] as const)('KitPage in the %s theme', (theme) => {
  beforeEach(() => { document.documentElement.dataset.theme = theme; });
  afterEach(() => { delete document.documentElement.dataset.theme; });

  it('has no axe violations', async () => {
    // The app shell provides <main> and the page h1.
    const { container } = renderWithRouter(<main><h1>Kit</h1><KitPage /></main>);
    await screen.findByRole('heading', { level: 2, name: 'Components' });
    const result = await axe.run(container, { rules: { 'color-contrast': { enabled: false } } });
    const summary = result.violations.map((v) => `${v.id}: ${v.help}\n  ${v.nodes.slice(0, 3).map((n) => n.html.slice(0, 160)).join('\n  ')}`);
    expect(summary).toEqual([]);
    expect(result.passes.length).toBeGreaterThan(20);
  }, 30_000);

  it('renders every overlay open and unique ids', async () => {
    const { container } = renderWithRouter(<main><KitPage /></main>);
    await screen.findByRole('heading', { level: 2, name: 'Components' });
    expect(screen.getAllByRole('menu')).toHaveLength(2);
    expect(screen.getAllByRole('dialog', { name: 'Run settings' })).toHaveLength(2);
    expect(screen.getAllByRole('combobox', { name: 'Pick a value from context' }).length).toBeGreaterThanOrEqual(2);
    const ids = [...container.querySelectorAll('[id]')].map((e) => e.id);
    expect(ids.filter((id, i) => ids.indexOf(id) !== i)).toEqual([]);
  }, 30_000);
});
