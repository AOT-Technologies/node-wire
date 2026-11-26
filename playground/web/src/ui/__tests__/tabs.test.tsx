// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { TabPanel, Tabs } from '..';
import './helpers';

function C() {
  const [v, setV] = useState('one');
  return (
    <Tabs label="Sections" value={v} onValueChange={setV} end={<span>end slot</span>} items={[
      { value: 'one', label: 'One' }, { value: 'two', label: 'Two', badge: 3 }, { value: 'off', label: 'Off', disabled: true }, { value: 'three', label: 'Three' },
    ]}>
      <TabPanel value="one">Panel one</TabPanel>
      <TabPanel value="two">Panel two</TabPanel>
      <TabPanel value="three">Panel three</TabPanel>
    </Tabs>
  );
}

describe('Tabs', () => {
  it('arrow keys move and activate tabs, skipping disabled', async () => {
    render(<C />);
    expect(screen.getByRole('tablist', { name: 'Sections' })).toBeInTheDocument();
    expect(screen.getByText('end slot')).toBeInTheDocument();
    const one = screen.getByRole('tab', { name: 'One' });
    expect(one).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Panel one');
    one.focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: 'Two 3' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Panel two');
    await userEvent.keyboard('{ArrowRight}');
    expect(screen.getByRole('tab', { name: 'Three' })).toHaveFocus();
    expect(screen.getByRole('tabpanel')).toHaveTextContent('Panel three');
    await userEvent.keyboard('{Home}');
    expect(one).toHaveFocus();
    expect(one).toHaveAttribute('aria-selected', 'true');
  });
});
