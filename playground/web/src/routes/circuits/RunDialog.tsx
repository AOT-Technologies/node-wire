// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Run dialog: trigger inputs + config warnings with Set up / Run anyway.
import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button, Callout, Dialog, Inline, LinkButton, Stack, Text } from '../../ui';
import { ApiError, post } from '../../lib/api';
import { keys } from '../../lib/queries';
import type { Circuit, RunSummary } from '../../lib/types';
import type { Warning } from '../../domain/circuit';
import { useEditor } from './editorStore';
import { SchemaForm } from '../shared/SchemaForm';
import { toPayload, type FormValues, type SchemaField } from '../shared/schema';

export function RunDialog({ open, onClose, circuit, warnings, tenant, onStarted }: {
  open: boolean; onClose: () => void; circuit: Circuit; warnings: Record<string, Warning[]>; tenant: string; onStarted: (runId: string) => void;
}) {
  const qc = useQueryClient();
  const inputs = useEditor((s) => s.nodes.find((n) => n.id === 'trigger')?.data.inputs ?? []);
  const nodes = useEditor((s) => s.nodes);
  const fields: SchemaField[] = inputs.map((i) => ({
    key: i.key, label: i.key, required: i.required, type: i.type,
    kind: i.type === 'number' ? 'number' : i.type === 'boolean' ? 'boolean' : i.type === 'object' ? 'json' : 'string',
  }));
  const [values, setValues] = useState<FormValues>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const configIssues = Object.entries(warnings).flatMap(([id, ws]) => ws.filter((w) => w.kind === 'config' || w.kind === 'setup').map((w) => ({ id, w })));
  async function run() {
    const { payload, errors: errs } = toPayload(fields, values);
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setBusy(true); setError(null);
    try {
      // Flush a pending autosave first so the run uses what's on screen.
      const s = useEditor.getState();
      const saved = await import('../../lib/api').then((m) => m.put<Circuit>(`circuits/${circuit.id}`, { definition: s.definition(), version: s.version }));
      s.setVersion(saved.version);
      const r = await post<RunSummary>(`circuits/${circuit.id}/runs`, { inputs: payload });
      qc.invalidateQueries({ queryKey: keys.runs(circuit.id) });
      qc.invalidateQueries({ queryKey: keys.circuits });
      onStarted(r.id);
    } catch (e) { setError(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(false); }
  }
  const connectorOf = (id: string) => nodes.find((n) => n.id === id)?.data.step?.connector_id ?? '';
  return (
    <Dialog open={open} onClose={onClose} title={`Run ${circuit.name}`} description={`Runs as ${tenant}. Each step uses ${tenant}'s configs.`}
      footer={<Inline gap={3} justify="end"><Button variant="text" onClick={onClose}>Cancel</Button>
        <Button variant="primary" icon="play" loading={busy} onClick={run}>{configIssues.length ? 'Run anyway' : 'Run circuit'}</Button></Inline>}>
      <Stack gap={5}>
        {fields.length ? <SchemaForm fields={fields} values={values} onChange={setValues} errors={errors} /> : <Text role="small" tone="muted">This circuit has no run inputs.</Text>}
        {configIssues.length > 0 && (
          <Callout kind="warning" title={`${configIssues.length} step${configIssues.length === 1 ? '' : 's'} will fail with CONFIG_NOT_FOUND`}>
            <Stack gap={2}>
              {configIssues.map(({ id, w }) => (
                <Inline key={id + w.text} gap={3} justify="between" align="center">
                  <Text role="small" as="span"><code>{id}</code>: {w.text}</Text>
                  <LinkButton to="/connectors/$id" params={{ id: connectorOf(id) }} size="sm" variant="outline">Set up</LinkButton>
                </Inline>
              ))}
              <Text role="caption">Those steps follow their On error setting.</Text>
            </Stack>
          </Callout>
        )}
        {error && <Callout kind="error">{error}</Callout>}
      </Stack>
    </Dialog>
  );
}
