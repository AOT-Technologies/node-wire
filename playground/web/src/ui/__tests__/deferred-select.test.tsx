// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useState } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { DeferredSelect, Select } from '..';
import './helpers';

const ITEMS = [
  { value: 'acme', label: 'acme', group: 'Tenants' },
  { value: 'beta', label: 'beta', group: 'Tenants' },
  { value: 'manage', label: 'Manage tenants' },
];
const ids = (html: string) => html.replace(/_r_[0-9a-z]+_/g, 'ID').replace(/«r[0-9a-z]+»/g, 'ID');

describe('DeferredSelect', () => {
  // First: once a test has loaded Select, every DeferredSelect renders the real one straight away.
  it('renders the same trigger markup as Select before Select has loaded', () => {
    for (const props of [
      { variant: 'pill' as const, icon: 'building' as const, mono: true, value: 'acme' },
      { variant: 'field' as const, value: '' },
      { variant: 'pill' as const, value: 'acme', disabled: true },
    ]) {
      const a = render(<Select label="Tenant" items={ITEMS} onValueChange={() => {}} {...props} />);
      const real = ids(a.container.innerHTML);
      a.unmount();
      const b = render(<DeferredSelect label="Tenant" items={ITEMS} onValueChange={() => {}} {...props} />);
      expect(ids(b.container.innerHTML)).toBe(real);
      b.unmount();
    }
  });

  it('a key press loads the real Select, opens it, hands it focus and selects', async () => {
    const user = userEvent.setup();
    function Controlled() {
      const [v, setV] = useState('acme');
      return <DeferredSelect label="Tenant" variant="pill" value={v} onValueChange={setV} items={ITEMS} />;
    }
    render(<Controlled />);
    screen.getByRole('combobox', { name: /Tenant/ }).focus();
    await user.keyboard('{Enter}');
    const listbox = await screen.findByRole('listbox');
    expect(within(listbox).getAllByRole('option')).toHaveLength(3);
    await user.keyboard('{ArrowDown}{Enter}');
    expect(screen.queryByRole('listbox')).toBeNull();
    const trigger = screen.getByRole('combobox', { name: /Tenant/ });
    expect(trigger).toHaveTextContent('beta');
    expect(document.activeElement).toBe(trigger);
  });
});
