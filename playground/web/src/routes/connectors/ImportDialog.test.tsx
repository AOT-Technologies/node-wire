// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderWithRouter } from '../../ui/__tests__/helpers';
import { ImportDialog } from './ImportDialog';

const bundle = {
  connector_id: 'pet_store', version: '1.0.0', exported_with: '1.1.3', entry: { base_url: 'https://pets.test' },
  secrets: ['PET_KEY'], file_count: 8, exists: false, installed_version: null as string | null, problems: [] as string[], warnings: [] as string[],
};
const job = (over = {}, b = {}) => ({
  id: 'build_1', kind: 'import', connector_id: 'pet_store', stage: 'preview', status: 'idle', log: [], error: null, publish: null,
  bundle: { ...bundle, ...b }, ...over,
});

let calls: { path: string; body: any }[] = [];
let answers: Record<string, { status: number; body: unknown }> = {};

class FakeEventSource {
  static last: FakeEventSource | null = null;
  listeners: Record<string, (e: { data: string }) => void> = {};
  constructor() { FakeEventSource.last = this; }
  addEventListener(name: string, fn: (e: { data: string }) => void) { this.listeners[name] = fn; }
  close() {}
}

beforeEach(() => {
  calls = [];
  answers = {};
  vi.stubGlobal('EventSource', FakeEventSource);
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    const path = url.replace('/playground/api/', '');
    calls.push({ path, body: JSON.parse(String(init.body)) });
    const a = answers[path] ?? { status: 200, body: job({ status: 'discarded' }) };
    return new Response(JSON.stringify(a.body), { status: a.status });
  }));
});
afterEach(() => vi.unstubAllGlobals());

async function openWith(answer: unknown, status = 201, onClose = () => {}) {
  answers.imports = { status, body: answer };
  renderWithRouter(<QueryClientProvider client={new QueryClient()}><ImportDialog open onClose={onClose} /></QueryClientProvider>);
  await userEvent.upload(await screen.findByLabelText('Connector file', { selector: 'input' }), new File(['zip'], 'pet_store-1.0.0.zip', { type: 'application/zip' }));
}

describe('ImportDialog', () => {
  it('previews the file, imports it, then offers to open the connector', async () => {
    await openWith(job());
    expect(await screen.findByText('pet_store 1.0.0')).toBeInTheDocument();
    expect(calls[0]).toEqual({ path: 'imports', body: { content_b64: btoa('zip') } });
    expect(screen.getByText('PET_KEY')).toBeInTheDocument();
    expect(screen.getByText('Only import files from people you trust')).toBeInTheDocument();
    expect(calls).toHaveLength(1);

    answers['imports/build_1/install'] = { status: 200, body: job({ stage: 'install', status: 'running' }) };
    await userEvent.click(screen.getByRole('button', { name: 'Import connector' }));
    expect(await screen.findByRole('button', { name: 'Cancel import' })).toBeInTheDocument();
    FakeEventSource.last!.listeners.build_finished({ data: JSON.stringify(job({ stage: 'done', status: 'published', publish: { restart_note: 'Later.' } })) });
    expect(await screen.findByRole('link', { name: 'Open connector' })).toHaveAttribute('href', '/connectors/pet_store');
    await userEvent.click(screen.getByRole('button', { name: 'Undo import' }));
    expect(await screen.findByText('Import undone')).toBeInTheDocument();
  });

  it('replaces an existing connector only once that is ticked', async () => {
    await openWith(job({}, { exists: true, installed_version: '0.9.0' }));
    const go = await screen.findByRole('button', { name: 'Replace connector' });
    expect(go).toBeDisabled();
    await userEvent.click(screen.getByRole('checkbox'));
    await userEvent.click(go);
    await waitFor(() => expect(calls[1]).toEqual({ path: 'imports/build_1/install', body: { replace: true } }));
  });

  it('blocks a file that cannot work here, and cleans up when closed', async () => {
    const onClose = vi.fn();
    await openWith(job({}, { problems: ['It needs Python packages.'] }), 201, onClose);
    expect(await screen.findByText('It needs Python packages.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Import connector' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onClose).toHaveBeenCalledOnce();
    expect(calls[1].path).toBe('imports/build_1/discard');
  });

  it('says why a file was refused', async () => {
    await openWith({ message: "Can't import this file: it is damaged" }, 400);
    expect(await screen.findByRole('alert')).toHaveTextContent('it is damaged');
    expect(screen.queryByRole('button', { name: 'Import connector' })).toBeNull();
  });
});
