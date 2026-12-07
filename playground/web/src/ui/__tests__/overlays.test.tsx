// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useState } from 'react';
import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { Button, Combobox, Menu, Popover, Select, ThemeScope } from '..';
import './helpers';

const ITEMS = [
  { value: 'post', label: 'Post a message', hint: 'post_message', group: 'Messages' },
  { value: 'update', label: 'Update a message', group: 'Messages' },
  { value: 'list', label: 'List channels', group: 'Channels' },
];

function ControlledSelect(props: { pinned?: boolean; variant?: 'field' | 'pill' }) {
  const [v, setV] = useState('post');
  return <Select label="Action" value={v} onValueChange={setV} items={ITEMS} {...props} />;
}

describe('Select', () => {
  it('maps variant/size/warn/mono to the trigger', () => {
    render(<Select label="Tenant" variant="pill" size="sm" warn mono value="" onValueChange={() => {}} items={ITEMS} placeholder="Pick" />);
    const t = screen.getByRole('combobox', { name: /Tenant/ });
    expect(t).toHaveAttribute('data-variant', 'pill');
    expect(t).toHaveAttribute('data-size', 'sm');
    expect(t).toHaveAttribute('data-warn', 'true');
    expect(t).toHaveAttribute('data-mono', 'true');
    expect(t).toHaveTextContent('Pick');
  });

  it('opens from the keyboard, moves with arrows and selects with Enter', async () => {
    const user = userEvent.setup();
    render(<ThemeScope theme="dark"><ControlledSelect /></ThemeScope>);
    const trigger = screen.getByRole('combobox', { name: 'Action' });
    expect(trigger).toHaveTextContent('Post a message');
    trigger.focus();
    await user.keyboard('{Enter}');
    const listbox = await screen.findByRole('listbox');
    // Portals into the ThemeScope so it keeps the theme.
    expect(listbox.closest('[data-theme]')).toHaveAttribute('data-theme', 'dark');
    expect(within(listbox).getAllByRole('option')).toHaveLength(3);
    await user.keyboard('{ArrowDown}{ArrowDown}{Enter}');
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(trigger).toHaveTextContent('List channels');
  });

  it('Esc closes without changing the value', async () => {
    const user = userEvent.setup();
    render(<ControlledSelect />);
    const trigger = screen.getByRole('combobox', { name: 'Action' });
    trigger.focus();
    await user.keyboard('{ArrowDown}');
    await screen.findByRole('listbox');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('listbox')).toBeNull();
    expect(trigger).toHaveTextContent('Post a message');
  });

  it('pinned renders an inert, hidden preview of the list', () => {
    const { container } = render(<ControlledSelect pinned />);
    const preview = container.querySelector('[data-pinned="true"]')!;
    expect(preview).toHaveAttribute('aria-hidden', 'true');
    expect(preview).toHaveAttribute('inert');
    expect(preview).toHaveTextContent('Channels');
    expect(preview.querySelector('[data-state="checked"]')).toHaveTextContent('Post a message');
  });
});

describe('Menu', () => {
  const setup = () => {
    const onEdit = vi.fn();
    const onDelete = vi.fn();
    render(<Menu label="Row actions" items={[
      { label: 'Edit', icon: 'pencil', onSelect: onEdit },
      'separator',
      { label: 'Delete', icon: 'trash', danger: true, onSelect: onDelete },
    ]} />);
    return { onEdit, onDelete };
  };

  it('opens with Enter, arrows move, Enter selects and closes', async () => {
    const user = userEvent.setup();
    const { onDelete } = setup();
    const trigger = screen.getByRole('button', { name: 'Row actions' });
    expect(trigger).toHaveAttribute('aria-haspopup', 'menu');
    trigger.focus();
    await user.keyboard('{Enter}');
    const menu = await screen.findByRole('menu');
    expect(trigger).toHaveAttribute('aria-expanded', 'true');
    expect(within(menu).getAllByRole('menuitem')).toHaveLength(2);
    expect(within(menu).getByRole('menuitem', { name: 'Delete' })).toHaveAttribute('data-danger', 'true');
    await user.keyboard('{ArrowDown}{ArrowDown}');
    expect(within(menu).getByRole('menuitem', { name: 'Delete' })).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(onDelete).toHaveBeenCalledOnce();
    expect(screen.queryByRole('menu')).toBeNull();
  });

  it('opens with ArrowDown and closes with Escape', async () => {
    const user = userEvent.setup();
    const { onEdit } = setup();
    screen.getByRole('button', { name: 'Row actions' }).focus();
    await user.keyboard('{ArrowDown}');
    expect(await screen.findByRole('menu')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('menu')).toBeNull();
    expect(onEdit).not.toHaveBeenCalled();
  });

  it('pinned is open without interaction (button trigger)', () => {
    render(<Menu label="Recipe" trigger="button" pinned items={[{ label: 'Run', onSelect: () => {} }]} />);
    expect(screen.getByRole('button', { name: 'Recipe' })).toBeInTheDocument();
    expect(screen.getByRole('menu')).toBeInTheDocument();
  });
});

describe('Popover', () => {
  it('opens a labelled panel from its trigger and closes on Escape', async () => {
    const user = userEvent.setup();
    render(<Popover label="Run settings" width="lg" trigger={<Button>Settings</Button>}><p>Panel body</p></Popover>);
    await user.click(screen.getByRole('button', { name: 'Settings' }));
    const panel = await screen.findByRole('dialog', { name: 'Run settings' });
    expect(panel).toHaveAttribute('data-width', 'lg');
    expect(panel).toHaveTextContent('Panel body');
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('pinned stays open on outside clicks', async () => {
    const user = userEvent.setup();
    render(<><button>outside</button><Popover label="P" pinned trigger={<Button>T</Button>}>Body</Popover></>);
    expect(screen.getByRole('dialog', { name: 'P' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'outside' }));
    await user.keyboard('{Escape}');
    expect(screen.getByRole('dialog', { name: 'P' })).toBeInTheDocument();
  });
});

describe('Combobox', () => {
  const items = [
    { value: 'ctx.trigger.patient_id', label: 'trigger.patient_id', hint: 'string', group: 'Trigger' },
    { value: 'ctx.steps.read.name', label: 'read.output.name', hint: 'string', group: 'Steps' },
    { value: 'ctx.steps.read.age', label: 'read.output.age', hint: 'number', group: 'Steps' },
  ];

  it('filters as you type and calls onSelect with the value, then closes', async () => {
    const user = userEvent.setup();
    const onSelect = vi.fn();
    render(<Combobox label="Pick a value" items={items} onSelect={onSelect} emptyText="Nothing." trigger={<Button>Bind</Button>} />);
    await user.click(screen.getByRole('button', { name: 'Bind' }));
    const input = await screen.findByRole('combobox', { name: 'Pick a value' });
    expect(input).toHaveFocus();
    expect(screen.getAllByRole('option')).toHaveLength(3);
    await user.type(input, 'patient');
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual(['trigger.patient_idstring']);
    await user.keyboard('{Enter}');
    expect(onSelect).toHaveBeenCalledWith('ctx.trigger.patient_id');
    expect(screen.queryByRole('combobox', { name: 'Pick a value' })).toBeNull();
  });

  it('shows the full-path tooltip on hover and clears it when the search changes', async () => {
    const user = userEvent.setup();
    const titled = items.map((i) => ({ ...i, title: i.value }));
    render(<Combobox label="Pick" items={titled} onSelect={() => {}} trigger={<Button>Bind</Button>} />);
    await user.click(screen.getByRole('button', { name: 'Bind' }));
    await user.hover(await screen.findByRole('option', { name: /read\.output\.name/ }));
    expect(screen.getByRole('tooltip')).toHaveTextContent('ctx.steps.read.name');
    await user.type(screen.getByRole('combobox', { name: 'Pick' }), 'patient');
    expect(screen.queryByRole('tooltip')).toBeNull();
  });

  it('shows the empty text when nothing matches', async () => {
    const user = userEvent.setup();
    render(<Combobox label="Pick" items={items} onSelect={() => {}} emptyText="Nothing matches." trigger={<Button>Bind</Button>} />);
    await user.click(screen.getByRole('button', { name: 'Bind' }));
    await user.type(await screen.findByRole('combobox', { name: 'Pick' }), 'zzz');
    expect(screen.queryAllByRole('option')).toHaveLength(0);
    expect(screen.getByText('Nothing matches.')).toBeInTheDocument();
  });

  it('server-side search: hands the text to onSearchChange and does not filter', async () => {
    const user = userEvent.setup();
    function C() {
      const [s, setS] = useState('');
      return <><Combobox label="Search actions" items={items} search={s} onSearchChange={setS} onSelect={() => {}} trigger={<Button>Open</Button>} /><output>{s}</output></>;
    }
    render(<C />);
    await user.click(screen.getByRole('button', { name: 'Open' }));
    await user.type(await screen.findByRole('combobox', { name: 'Search actions' }), 'age');
    expect(screen.getByText('age', { selector: 'output' })).toBeInTheDocument();
    expect(screen.getAllByRole('option')).toHaveLength(3);
  });

  it('pinned is open without stealing focus', () => {
    render(<Combobox label="Pinned" pinned items={items} onSelect={() => {}} trigger={<Button>T</Button>} />);
    expect(screen.getByRole('combobox', { name: 'Pinned' })).not.toHaveFocus();
    expect(screen.getAllByRole('option')).toHaveLength(3);
  });
});
