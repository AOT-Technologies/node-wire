// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { Callout, Card, Disclosure, EmptyState, InlineStatus, KeyValue, Tile } from '..';
import './helpers';

describe('Card', () => {
  it('maps variant/padding/as; interactive is a hover control', () => {
    render(<><Card as="article" variant="interactive" padding="lg" aria-label="c">x</Card><Card aria-label="d">y</Card></>);
    const c = screen.getByRole('article', { name: 'c' });
    expect(c).toHaveAttribute('data-variant', 'interactive');
    expect(c).toHaveAttribute('data-padding', 'lg');
    expect(c).toHaveAttribute('data-control', '');
    const d = screen.getByLabelText('d');
    expect(d).toHaveAttribute('data-variant', 'default');
    expect(d).not.toHaveAttribute('data-control');
  });
});

describe('Tile', () => {
  it('is decorative and shows the monogram or an icon', () => {
    const { container } = render(<><Tile text="Sl" size="sm" /><Tile text="ignored" icon="globe" /></>);
    const [a, b] = container.querySelectorAll('[aria-hidden="true"][data-size]');
    expect(a).toHaveTextContent('Sl');
    expect(a).toHaveAttribute('data-size', 'sm');
    expect(b).not.toHaveTextContent('ignored');
    expect(b.querySelector('svg')).not.toBeNull();
  });
});

describe('Callout', () => {
  it.each([
    ['error', 'alert'],
    ['ready', 'status'],
  ] as const)('kind=%s has role=%s', (kind, role) => {
    render(<Callout kind={kind} title="Title" action={<button>Act</button>}>Body</Callout>);
    const el = screen.getByRole(role);
    expect(el).toHaveAttribute('data-kind', kind);
    expect(el).toHaveTextContent('TitleBody');
    expect(screen.getByRole('button', { name: 'Act' })).toBeInTheDocument();
  });

  it('warning and info have no live role; noIcon drops the icon', () => {
    const { container } = render(<><Callout kind="warning">W</Callout><Callout kind="info" noIcon>I</Callout></>);
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByRole('status')).toBeNull();
    expect(container.querySelectorAll('svg')).toHaveLength(1);
  });
});

describe('InlineStatus', () => {
  it('is a status with its kind', () => {
    render(<InlineStatus kind="error">Could not save</InlineStatus>);
    expect(screen.getByRole('status')).toHaveAttribute('data-kind', 'error');
    expect(screen.getByRole('status')).toHaveTextContent('Could not save');
  });
});

describe('EmptyState', () => {
  it('renders title, body and action', () => {
    render(<EmptyState icon="workflow" title="No circuits" body="Make one" action={<button>New</button>} />);
    expect(screen.getByText('No circuits')).toBeInTheDocument();
    expect(screen.getByText('Make one')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'New' })).toBeInTheDocument();
  });
});

describe('Disclosure', () => {
  it('toggles a native details element', async () => {
    const { container } = render(<Disclosure summary="Raw response" variant="row">Body</Disclosure>);
    const details = container.querySelector('details')!;
    expect(details).toHaveAttribute('data-variant', 'row');
    expect(details.open).toBe(false);
    await userEvent.click(screen.getByText('Raw response'));
    expect(details.open).toBe(true);
  });

  it('defaultOpen starts open', () => {
    const { container } = render(<Disclosure summary="S" defaultOpen>Body</Disclosure>);
    expect(container.querySelector('details')!.open).toBe(true);
  });
});

describe('KeyValue', () => {
  it('is a description list with layout and mono values', () => {
    const { container } = render(<KeyValue layout="grid" items={[{ key: 'Transport', value: 'stdio', mono: true }]} />);
    expect(container.querySelector('dl')).toHaveAttribute('data-layout', 'grid');
    expect(screen.getByText('Transport').tagName).toBe('DT');
    expect(screen.getByText('stdio')).toHaveAttribute('data-mono', 'true');
  });
});
