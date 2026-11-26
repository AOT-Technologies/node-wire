// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CheckboxRow, RadioGroup, Segmented, Switch, SwitchChip } from '..';
import './helpers';

function ControlledSwitch() {
  const [on, setOn] = useState(false);
  return <Switch label="Enabled" checked={on} onChange={setOn} stateLabels={['On', 'Off']} />;
}

describe('Switch', () => {
  it('toggles with Space and Enter and reflects aria-checked', async () => {
    render(<ControlledSwitch />);
    const s = screen.getByRole('switch', { name: 'Enabled' });
    expect(s).toHaveAttribute('aria-checked', 'false');
    s.focus();
    await userEvent.keyboard(' ');
    expect(s).toHaveAttribute('aria-checked', 'true');
    expect(s).toHaveAttribute('data-checked', 'true');
    expect(screen.getByText('On')).toBeInTheDocument();
    await userEvent.keyboard('{Enter}');
    expect(s).toHaveAttribute('aria-checked', 'false');
  });

  it('uses aria-label when the label is hidden; disabled does not toggle', async () => {
    const onChange = vi.fn();
    render(<Switch label="Hidden" hideLabel checked disabled onChange={onChange} />);
    const s = screen.getByRole('switch', { name: 'Hidden' });
    await userEvent.click(s);
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe('SwitchChip', () => {
  it('is a switch with its label as name', async () => {
    const onChange = vi.fn();
    render(<SwitchChip label="Errors only" checked={false} onChange={onChange} />);
    const s = screen.getByRole('switch', { name: 'Errors only' });
    s.focus();
    await userEvent.keyboard(' ');
    expect(onChange).toHaveBeenCalledWith(true);
  });
});

describe('CheckboxRow', () => {
  it('is a labelled checkbox with a description', async () => {
    const onChange = vi.fn();
    render(<CheckboxRow title="Python wheels" description="Needs Docker" checked={false} onChange={onChange} />);
    const c = screen.getByRole('checkbox', { name: /Python wheels/ });
    expect(c).toHaveAccessibleDescription('Needs Docker');
    await userEvent.click(c);
    expect(onChange).toHaveBeenCalledWith(true);
  });
});

const OPTS = [
  { value: 'a', label: 'Alpha' },
  { value: 'b', label: 'Beta', disabled: true },
  { value: 'c', label: 'Gamma' },
];

function Controlled({ kind }: { kind: 'radio' | 'segmented' }) {
  const [v, setV] = useState('a');
  return kind === 'radio'
    ? <RadioGroup label="Model" value={v} onChange={setV} options={OPTS} />
    : <Segmented label="Category" value={v} onChange={setV} options={OPTS} size="sm" />;
}

describe.each(['radio', 'segmented'] as const)('%s keyboard', (kind) => {
  it('arrows move focus and selection, skipping disabled options, wrapping; Home/End jump', async () => {
    render(<Controlled kind={kind} />);
    const group = screen.getByRole('radiogroup', { name: kind === 'radio' ? 'Model' : 'Category' });
    expect(group).toBeInTheDocument();
    const [a, , c] = screen.getAllByRole('radio');
    expect(a).toHaveAttribute('aria-checked', 'true');
    expect(a).toHaveAttribute('tabindex', '0');
    expect(c).toHaveAttribute('tabindex', '-1');
    a.focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(c).toHaveAttribute('aria-checked', 'true');
    expect(c).toHaveFocus();
    await userEvent.keyboard('{ArrowDown}');
    expect(a).toHaveAttribute('aria-checked', 'true');
    await userEvent.keyboard('{ArrowLeft}');
    expect(c).toHaveAttribute('aria-checked', 'true');
    await userEvent.keyboard('{Home}');
    expect(a).toHaveFocus();
    await userEvent.keyboard('{End}');
    expect(c).toHaveFocus();
    expect(c).toHaveAttribute('tabindex', '0');
  });

  it('Tab enters on the checked option only', async () => {
    render(<><button>before</button><Controlled kind={kind} /></>);
    screen.getByRole('button', { name: 'before' }).focus();
    await userEvent.tab();
    expect(screen.getByRole('radio', { name: /Alpha/ })).toHaveFocus();
  });
});

describe('Segmented', () => {
  it('maps size', () => {
    render(<Controlled kind="segmented" />);
    expect(screen.getByRole('radiogroup')).toHaveAttribute('data-size', 'sm');
  });
});

describe('RadioGroup', () => {
  it('describes options and can hide the group label', () => {
    render(<RadioGroup label="Model" hideLabel value="a" onChange={() => {}} options={[{ value: 'a', label: 'A', description: 'Default' }]} />);
    expect(screen.getByRole('radio', { name: 'A Default' })).toHaveAccessibleDescription('Default');
    expect(screen.getByText('Model')).toHaveClass('nw-visually-hidden');
  });
});
