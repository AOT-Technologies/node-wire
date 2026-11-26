// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import {
  Button, Grid, Icon, IconButton, Inline, LinkButton, Stack, Text, TextLink, ThemeScope, usePortalContainer, ZoomControls,
} from '..';
import { renderWithRouter } from './helpers';

describe('Text', () => {
  it('maps role to a default tag and data attributes', () => {
    render(<><Text role="h2">Title</Text><Text role="label" tone="muted" truncate strong>L</Text><Text role="display" as="p">D</Text></>);
    const h = screen.getByRole('heading', { level: 2, name: 'Title' });
    expect(h).toHaveAttribute('data-role', 'h2');
    const l = screen.getByText('L');
    expect(l.tagName).toBe('SPAN');
    expect(l).toHaveAttribute('data-tone', 'muted');
    expect(l).toHaveAttribute('data-truncate', 'true');
    expect(l).toHaveAttribute('data-strong', 'true');
    expect(screen.getByText('D').tagName).toBe('P');
  });
});

describe('layout', () => {
  it('Stack, Inline and Grid expose gap/align/columns as data attributes', () => {
    render(
      <>
        <Stack gap={6} align="center" aria-label="s">a</Stack>
        <Inline gap={3} justify="between" wrap={false} as="ul" aria-label="i">b</Inline>
        <Grid columns={3} aria-label="g">c</Grid>
      </>,
    );
    const s = screen.getByLabelText('s');
    expect(s).toHaveAttribute('data-gap', '6');
    expect(s).toHaveAttribute('data-align', 'center');
    const i = screen.getByLabelText('i');
    expect(i.tagName).toBe('UL');
    expect(i).toHaveAttribute('data-wrap', 'false');
    expect(i).toHaveAttribute('data-justify', 'between');
    const g = screen.getByLabelText('g');
    expect(g).toHaveAttribute('data-columns', 'fixed');
    expect(g.style.getPropertyValue('--nw-grid-cols')).toBe('3');
  });
});

describe('Icon', () => {
  it('is decorative without a label and an img with one', () => {
    const { container } = render(<><Icon name="plus" /><Icon name="check" label="Done" spin /></>);
    expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true');
    const img = screen.getByRole('img', { name: 'Done' });
    expect(img).toHaveAttribute('data-spin', 'true');
  });
});

describe('Button', () => {
  it('maps variant and size to data attributes (default outline/md)', () => {
    render(<><Button>Save</Button><Button variant="primary" size="sm" full>Run</Button></>);
    const save = screen.getByRole('button', { name: 'Save' });
    expect(save).toHaveAttribute('data-variant', 'outline');
    expect(save).toHaveAttribute('data-size', 'md');
    expect(save).toHaveAttribute('type', 'button');
    const run = screen.getByRole('button', { name: 'Run' });
    expect(run).toHaveAttribute('data-variant', 'primary');
    expect(run).toHaveAttribute('data-size', 'sm');
    expect(run).toHaveAttribute('data-full', 'true');
  });

  it('loading sets aria-busy and blocks clicks', async () => {
    const onClick = vi.fn();
    render(<Button loading onClick={onClick}>Saving</Button>);
    const b = screen.getByRole('button', { name: 'Saving' });
    expect(b).toHaveAttribute('aria-busy', 'true');
    expect(b).toBeDisabled();
    await userEvent.click(b);
    expect(onClick).not.toHaveBeenCalled();
  });

  it('Space and Enter activate it', async () => {
    const onClick = vi.fn();
    render(<Button variant="danger" onClick={onClick}>Delete</Button>);
    screen.getByRole('button').focus();
    await userEvent.keyboard(' ');
    await userEvent.keyboard('{Enter}');
    expect(onClick).toHaveBeenCalledTimes(2);
  });
});

describe('IconButton', () => {
  it('has the label as its name, aria-pressed and variant data', () => {
    render(<><IconButton icon="filter" label="Errors only" pressed variant="outline" size="sm" /><IconButton icon="braces" glyph="{ }" label="Bind" /></>);
    const b = screen.getByRole('button', { name: 'Errors only' });
    expect(b).toHaveAttribute('aria-pressed', 'true');
    expect(b).toHaveAttribute('data-variant', 'outline');
    expect(b).toHaveAttribute('data-size', 'sm');
    expect(screen.getByRole('button', { name: 'Bind' })).toHaveTextContent('{ }');
  });
});

describe('LinkButton and TextLink', () => {
  it('render router links with button data attributes', async () => {
    renderWithRouter(
      <>
        <LinkButton to="/connectors" variant="primary" size="sm">Connectors</LinkButton>
        <TextLink to="/tenants" tone="muted">Tenants</TextLink>
        <TextLink href="https://example.com" external>Docs</TextLink>
      </>,
    );
    const lb = await screen.findByRole('link', { name: 'Connectors' });
    expect(lb).toHaveAttribute('href', '/connectors');
    expect(lb).toHaveAttribute('data-variant', 'primary');
    expect(lb).toHaveAttribute('data-size', 'sm');
    expect(screen.getByRole('link', { name: 'Tenants' })).toHaveAttribute('data-tone', 'muted');
    const ext = screen.getByRole('link', { name: /Docs/ });
    expect(ext).toHaveAttribute('target', '_blank');
    expect(ext).toHaveAttribute('rel', 'noreferrer noopener');
    expect(ext).toHaveAccessibleName('Docs (opens in a new tab)');
  });
});

describe('ThemeScope', () => {
  it('sets data-theme/variant, labels the group and provides itself as the portal container', () => {
    let seen: HTMLElement | undefined;
    function Probe() { seen = usePortalContainer(); return null; }
    render(<ThemeScope theme="dark" variant="panel" label="Dark panel"><Probe /></ThemeScope>);
    const g = screen.getByRole('group', { name: 'Dark panel' });
    expect(g).toHaveAttribute('data-theme', 'dark');
    expect(g).toHaveAttribute('data-variant', 'panel');
    expect(seen).toBe(g);
  });
});

describe('ZoomControls', () => {
  it('shows the percentage and calls the handlers', async () => {
    const h = { onZoomIn: vi.fn(), onZoomOut: vi.fn(), onFit: vi.fn(), onTidy: vi.fn() };
    render(<ZoomControls zoom={0.754} {...h} />);
    expect(screen.getByRole('group', { name: 'Zoom' })).toHaveTextContent('75%');
    await userEvent.click(screen.getByRole('button', { name: 'Zoom in' }));
    await userEvent.click(screen.getByRole('button', { name: 'Zoom out' }));
    await userEvent.click(screen.getByRole('button', { name: 'Fit' }));
    await userEvent.click(screen.getByRole('button', { name: 'Tidy' }));
    Object.values(h).forEach((f) => expect(f).toHaveBeenCalledOnce());
  });
});
