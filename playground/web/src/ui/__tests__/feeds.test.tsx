// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { CodeBlock, CopyButton, DropZone, LiveLog } from '..';
import './helpers';

describe('CodeBlock', () => {
  const code = Array.from({ length: 10 }, (_, i) => `line ${i + 1}`).join('\n');

  it('collapses to maxLines with a Show full toggle', async () => {
    const { container } = render(<CodeBlock title="Response" code={code} maxLines={3} />);
    expect(screen.getByText('Response · 10 lines')).toBeInTheDocument();
    const pre = container.querySelector('pre')!;
    expect(pre).toHaveAttribute('data-collapsed', 'true');
    expect(pre).toHaveTextContent('line 3');
    expect(pre).not.toHaveTextContent('line 4');
    const toggle = screen.getByRole('button', { name: 'Show full (7 more lines)' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(toggle).toHaveAttribute('aria-controls', pre.id);
    await userEvent.click(toggle);
    expect(pre).not.toHaveAttribute('data-collapsed');
    expect(pre).toHaveTextContent('line 10');
    expect(screen.getByRole('button', { name: 'Show less' })).toHaveAttribute('aria-expanded', 'true');
  });

  it('short code has no toggle; bare hides the header; wrap maps', () => {
    const { container } = render(<CodeBlock code="one" bare wrap maxLines={3} />);
    expect(screen.queryByRole('button')).toBeNull();
    expect(container.querySelector('figcaption')).toBeNull();
    expect(container.querySelector('pre')).toHaveAttribute('data-wrap', 'true');
    expect(container.querySelector('pre')).toHaveAccessibleName('Code');
  });

  it('copy=false drops the Copy button', () => {
    render(<CodeBlock code="x" copy={false} />);
    expect(screen.getByText('1 line')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Copy' })).toBeNull();
  });
});

describe('CopyButton', () => {
  it('writes to the clipboard and says Copied', async () => {
    const user = userEvent.setup();
    const writeText = vi.spyOn(navigator.clipboard, 'writeText').mockResolvedValue();
    render(<CopyButton text="trace-1" />);
    await user.click(screen.getByRole('button', { name: 'Copy' }));
    expect(writeText).toHaveBeenCalledWith('trace-1');
    expect(await screen.findByRole('button', { name: 'Copied' })).toBeInTheDocument();
  });
});

describe('LiveLog', () => {
  it('is a labelled polite role=log with one row per line', () => {
    render(<LiveLog label="Build output" lines={['a', '', 'c']} status="Running" />);
    const log = screen.getByRole('log', { name: 'Build output' });
    expect(log).toHaveAttribute('aria-live', 'polite');
    expect(log).toHaveAttribute('tabindex', '0');
    expect(log.children).toHaveLength(3);
    expect(screen.getByText('Running')).toBeInTheDocument();
  });

  it('shows the placeholder while empty', () => {
    render(<LiveLog label="Log" lines={[]} placeholder="Not run yet." maxHeight="lg" />);
    expect(screen.getByRole('log')).toHaveTextContent('Not run yet.');
    expect(screen.getByRole('log')).toHaveAttribute('data-max', 'lg');
  });
});

describe('DropZone', () => {
  it('takes dropped files (first only unless multiple)', () => {
    const onFiles = vi.fn();
    render(<DropZone label="Spec" hint="YAML or JSON" onFiles={onFiles} />);
    const group = screen.getByRole('group', { name: 'Spec' });
    expect(group).toHaveAccessibleDescription('YAML or JSON');
    const a = new File(['a'], 'a.yaml');
    const b = new File(['b'], 'b.yaml');
    fireEvent.drop(screen.getByRole('button', { name: 'Browse' }).parentElement!, { dataTransfer: { files: [a, b] } });
    expect(onFiles).toHaveBeenCalledWith([a]);
  });

  it('takes files from the picker', async () => {
    const onFiles = vi.fn();
    const { container } = render(<DropZone label="Spec" multiple onFiles={onFiles} />);
    const f = new File(['x'], 'x.json');
    await userEvent.upload(container.querySelector('input[type=file]') as HTMLInputElement, f);
    expect(onFiles).toHaveBeenCalledWith([f]);
  });

  it('lists files with Replace and Remove', async () => {
    const onRemove = vi.fn();
    render(<DropZone label="Spec" files={[{ name: 'openapi.yaml', size: 2048 }]} onFiles={() => {}} onRemove={onRemove} />);
    expect(screen.getByText('openapi.yaml')).toBeInTheDocument();
    expect(screen.getByText('2.0 KB')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Replace' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Remove openapi.yaml' }));
    expect(onRemove).toHaveBeenCalledWith('openapi.yaml');
  });
});
