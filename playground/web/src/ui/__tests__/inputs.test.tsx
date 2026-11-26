// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { Field, NativeSelect, SearchInput, SecretInput, TextArea, TextInput } from '..';
import './helpers';

describe('TextInput', () => {
  it('maps mono/size/invalid', () => {
    render(<TextInput aria-label="u" mono size="sm" invalid />);
    const i = screen.getByRole('textbox', { name: 'u' });
    expect(i).toHaveAttribute('data-mono', 'true');
    expect(i).toHaveAttribute('data-size', 'sm');
    expect(i).toHaveAttribute('aria-invalid', 'true');
  });
});

describe('SecretInput', () => {
  it('is masked until the show toggle is pressed', async () => {
    render(<SecretInput aria-label="Token" defaultValue="xoxb" />);
    const input = screen.getByLabelText('Token');
    expect(input).toHaveAttribute('type', 'password');
    expect(input).toHaveAttribute('autocomplete', 'off');
    const toggle = screen.getByRole('button', { name: 'Show value' });
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await userEvent.click(toggle);
    expect(input).toHaveAttribute('type', 'text');
    expect(screen.getByRole('button', { name: 'Hide value' })).toHaveAttribute('aria-pressed', 'true');
  });
});

describe('SearchInput', () => {
  it('is a labelled searchbox that reports typed text', async () => {
    function C() { const [v, setV] = useState(''); return <><SearchInput label="Search connectors" value={v} onChange={setV} /><output>{v}</output></>; }
    render(<C />);
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search connectors' }), 'sla');
    expect(screen.getByRole('status')).toHaveTextContent('sla');
  });
});

describe('TextArea', () => {
  it('maps mono/autoGrow/invalid and forwards refs', () => {
    const ref = { current: null as HTMLTextAreaElement | null };
    render(<TextArea aria-label="n" mono autoGrow invalid ref={ref} rows={2} />);
    const t = screen.getByRole('textbox', { name: 'n' });
    expect(t).toHaveAttribute('data-mono', 'true');
    expect(t).toHaveAttribute('data-autogrow', 'true');
    expect(t).toHaveAttribute('aria-invalid', 'true');
    expect(t).toHaveAttribute('rows', '2');
    expect(ref.current).toBe(t);
  });
});

describe('Field', () => {
  it('labels the control and wires hint and error', () => {
    render(
      <Field label="Client id" hint="From the developer console" error="Required" required>
        <TextInput />
      </Field>,
    );
    const input = screen.getByRole('textbox', { name: 'Client id' });
    expect(input).toBeRequired();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAccessibleDescription('From the developer console Required');
    expect(screen.getByRole('alert')).toHaveTextContent('Required');
    expect(screen.getByText('required')).toBeInTheDocument();
  });

  it('keeps an existing child id and shows "· optional"', () => {
    render(<Field label="Name" optional><TextInput id="my-name" /></Field>);
    expect(screen.getByRole('textbox', { name: /Name/ })).toHaveAttribute('id', 'my-name');
    expect(screen.getByText('· optional')).toBeInTheDocument();
  });
});

describe('NativeSelect', () => {
  it('is a labelled select that reports changes', async () => {
    const onChange = vi.fn();
    render(<NativeSelect label="Sort" value="a" onChange={onChange} options={[{ value: 'a', label: 'A' }, { value: 'b', label: 'B' }]} mono size="sm" />);
    const s = screen.getByRole('combobox', { name: 'Sort' });
    expect(s).toHaveAttribute('data-mono', 'true');
    await userEvent.selectOptions(s, 'b');
    expect(onChange).toHaveBeenCalledWith('b');
  });
});
