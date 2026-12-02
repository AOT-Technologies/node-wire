// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { Breadcrumb, DataTable, ListRow, Stepper } from '..';
import { renderWithRouter } from './helpers';

describe('Breadcrumb', () => {
  it('links earlier items and marks the last as the current page', async () => {
    renderWithRouter(<Breadcrumb items={[{ label: 'Connectors', to: '/connectors' }, { label: 'Slack' }]} />);
    const nav = await screen.findByRole('navigation', { name: 'Breadcrumb' });
    expect(screen.getByRole('link', { name: 'Connectors' })).toHaveAttribute('href', '/connectors');
    expect(screen.getByText('Slack')).toHaveAttribute('aria-current', 'page');
    expect(nav.querySelectorAll('li')).toHaveLength(2);
  });
});

describe('Stepper', () => {
  it('marks current/done states and can be clicked', async () => {
    const onStepClick = vi.fn();
    render(<Stepper label="Build" orientation="vertical" current={1} onStepClick={onStepClick} steps={[{ label: 'Spec', done: true }, { label: 'Auth' }, { label: 'Build' }]} />);
    const list = screen.getByRole('list', { name: 'Build' });
    expect(list).toHaveAttribute('data-orientation', 'vertical');
    const spec = screen.getByRole('button', { name: /Spec/ });
    expect(spec).toHaveAttribute('data-state', 'done');
    expect(spec).toHaveTextContent('(done)');
    expect(screen.getByRole('button', { name: /Auth/ })).toHaveAttribute('aria-current', 'step');
    expect(screen.getByRole('button', { name: 'Build' })).toHaveAttribute('data-state', 'todo');
    await userEvent.click(spec);
    expect(onStepClick).toHaveBeenCalledWith(0);
  });

  it('renders spans when not clickable', () => {
    render(<Stepper current={0} steps={[{ label: 'One' }]} />);
    expect(screen.queryByRole('button')).toBeNull();
    expect(screen.getByRole('list', { name: 'Progress' })).toHaveAttribute('data-orientation', 'horizontal');
  });
});

describe('ListRow', () => {
  it('is one link with title, description, meta and status', async () => {
    const onPreload = vi.fn();
    renderWithRouter(<ListRow to="/connectors" tile={<span>T</span>} title="Slack" description="Messages" meta="42 actions" status="Ready" onPreload={onPreload} />);
    const link = await screen.findByRole('link', { name: /Slack/ });
    expect(link).toHaveTextContent('SlackMessages42 actionsReady');
    link.focus();
    expect(onPreload).toHaveBeenCalled();
  });
});

interface Row { id: string; name: string; on: boolean }
const rows: Row[] = [{ id: 'a', name: 'Acme', on: true }, { id: 'b', name: 'Globex', on: false }];
const cols = [
  { key: 'name', header: 'Tenant', rowHeader: true, render: (r: Row) => r.name },
  { key: 'id', header: 'Id', align: 'end' as const, width: 'sm' as const, render: (r: Row) => r.id },
];

describe('DataTable', () => {
  it('is a captioned table with row headers and muted rows', () => {
    render(<DataTable label="Tenants" columns={cols} rows={rows} rowKey={(r) => r.id} muted={(r) => !r.on} density="sm" />);
    const table = screen.getByRole('table', { name: 'Tenants' });
    expect(table).toHaveAttribute('data-density', 'sm');
    expect(screen.getByRole('rowheader', { name: 'Acme' })).toBeInTheDocument();
    expect(screen.getByRole('columnheader', { name: 'Id' })).toHaveAttribute('data-align', 'end');
    expect(screen.getByRole('row', { name: /Globex/ })).toHaveAttribute('data-muted', 'true');
  });

  it('row click and Enter call onRowClick', async () => {
    const onRowClick = vi.fn();
    render(<DataTable label="T" columns={cols} rows={rows} rowKey={(r) => r.id} onRowClick={onRowClick} />);
    const row = screen.getByRole('row', { name: /Acme/ });
    await userEvent.click(screen.getByText('Globex'));
    row.focus();
    await userEvent.keyboard('{Enter}');
    expect(onRowClick.mock.calls.map((c) => c[0].id)).toEqual(['b', 'a']);
  });

  it('shows the empty cell', () => {
    render(<DataTable label="T" columns={cols} rows={[]} rowKey={(r) => r.id} empty="No tenants" />);
    expect(screen.getByRole('cell', { name: 'No tenants' })).toHaveAttribute('colspan', '2');
  });
});
