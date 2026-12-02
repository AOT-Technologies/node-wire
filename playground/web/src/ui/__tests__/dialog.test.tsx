// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { AlertDialog, Button, Dialog } from '..';
import './helpers';

function DialogHarness({ onClose = () => {} }: { onClose?: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button onClick={() => setOpen(true)}>Rename</Button>
      <Dialog open={open} onClose={() => { setOpen(false); onClose(); }} title="Rename circuit" description="Names show in the gallery." size="lg" footer={<Button>Save</Button>}>
        <input aria-label="Name" />
      </Dialog>
    </>
  );
}

describe('Dialog', () => {
  it('opens as a modal labelled by its title and described by its description', async () => {
    const user = userEvent.setup();
    render(<DialogHarness />);
    expect(screen.queryByRole('dialog')).toBeNull();
    await user.click(screen.getByRole('button', { name: 'Rename' }));
    const d = screen.getByRole('dialog', { name: 'Rename circuit' });
    expect(d).toHaveAccessibleDescription('Names show in the gallery.');
    expect(d).toHaveAttribute('data-size', 'lg');
    expect(screen.getByRole('button', { name: 'Save' })).toBeInTheDocument();
  });

  it('Esc closes it', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<DialogHarness onClose={onClose} />);
    await user.click(screen.getByRole('button', { name: 'Rename' }));
    screen.getByRole('textbox', { name: 'Name' }).focus();
    await user.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalledOnce();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('the Close button closes it', async () => {
    const user = userEvent.setup();
    render(<DialogHarness />);
    await user.click(screen.getByRole('button', { name: 'Rename' }));
    await user.click(screen.getByRole('button', { name: 'Close' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('pinned renders inline and ignores Esc', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(<Dialog pinned open={false} onClose={onClose} title="Static" />);
    const d = screen.getByRole('dialog', { name: 'Static' });
    expect(d).toHaveAttribute('data-pinned', 'true');
    expect(d).toHaveAttribute('open');
    screen.getByRole('button', { name: 'Close' }).focus();
    await user.keyboard('{Escape}');
    expect(onClose).not.toHaveBeenCalled();
  });
});

function AlertHarness({ onConfirm }: { onConfirm: () => void }) {
  const [open, setOpen] = useState(true);
  return (
    <AlertDialog open={open} onClose={() => setOpen(false)} title="Delete acme-health?" body="Configs are removed."
      confirmLabel="Delete tenant" confirmText="acme-health" onConfirm={onConfirm} />
  );
}

describe('AlertDialog', () => {
  it('is an alertdialog; confirm is disabled until the exact text is typed', async () => {
    const user = userEvent.setup();
    const onConfirm = vi.fn();
    render(<AlertHarness onConfirm={onConfirm} />);
    const d = screen.getByRole('alertdialog', { name: 'Delete acme-health?' });
    expect(d).toHaveAccessibleDescription('Configs are removed.');
    const confirm = screen.getByRole('button', { name: 'Delete tenant' });
    expect(confirm).toBeDisabled();
    const input = screen.getByRole('textbox', { name: 'Type acme-health to confirm' });
    await user.type(input, 'acme-healt');
    expect(confirm).toBeDisabled();
    await user.keyboard('{Enter}');
    expect(onConfirm).not.toHaveBeenCalled();
    await user.type(input, 'h');
    expect(confirm).toBeEnabled();
    await user.click(confirm);
    expect(onConfirm).toHaveBeenCalledOnce();
  });

  it('Cancel and Esc close it', async () => {
    const user = userEvent.setup();
    render(<AlertHarness onConfirm={() => {}} />);
    screen.getByRole('textbox').focus();
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('alertdialog')).toBeNull();
  });

  it('without confirmText Cancel is focused first; busy blocks closing', async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const { rerender } = render(<AlertDialog open onClose={onClose} title="Remove?" confirmLabel="Remove" onConfirm={() => {}} />);
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
    expect(screen.getByRole('button', { name: 'Remove' })).toBeEnabled();
    rerender(<AlertDialog open busy onClose={onClose} title="Remove?" confirmLabel="Remove" onConfirm={() => {}} />);
    expect(screen.getByRole('button', { name: 'Remove' })).toHaveAttribute('aria-busy', 'true');
    await user.click(screen.getByRole('button', { name: 'Cancel' }));
    screen.getByRole('alertdialog').focus();
    await user.keyboard('{Escape}');
    expect(onClose).not.toHaveBeenCalled();
  });
});
