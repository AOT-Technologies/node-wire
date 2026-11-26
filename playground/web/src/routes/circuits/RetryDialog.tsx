// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Retry from step: preview which earlier results are reused and which steps rerun, then start a linked run.
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Callout, Chip, Dialog, Inline, Stack, Text } from '../../ui';
import { ApiError, post } from '../../lib/api';
import { keys } from '../../lib/queries';
import type { RetryPlan, Run, RunSummary } from '../../lib/types';
import { useState } from 'react';

/** "1–4" for a contiguous list of step numbers, else "1, 3". */
export function stepRange(nums: number[]): string {
  const n = [...nums].sort((x, y) => x - y);
  if (!n.length) return '';
  const contiguous = n.every((x, i) => i === 0 || x === n[i - 1] + 1);
  return contiguous && n.length > 2 ? `${n[0]}–${n[n.length - 1]}` : n.join(', ');
}

const planQuery = (run: Run, fromStep: string) => ({
  queryKey: ['retry-plan', run.id, fromStep],
  queryFn: () => post<{ plan: RetryPlan }>(`runs/${run.id}/retry`, { from_step: fromStep, preview: true }).then((r) => r.plan),
  gcTime: 0,
});

/** The reuse preview next to a Retry button: "Reuses saved results from steps 1–4." */
export function ReuseNote({ run, fromStep, numbers }: { run: Run; fromStep: string; numbers: Record<string, number> }) {
  const p = useQuery(planQuery(run, fromStep)).data;
  if (!p) return null;
  if (!p.possible) return <Text role="caption" as="span">Only Run again is possible.</Text>;
  const nums = p.reuse.map((s) => numbers[s]).filter((n): n is number => n != null);
  if (!nums.length) return <Text role="caption" as="span">Every step reruns.</Text>;
  return <Text role="caption" as="span">Reuses saved results from step{nums.length === 1 ? '' : 's'} {stepRange(nums)}.</Text>;
}

export function RetryDialog({ run, fromStep, number, onClose, onStarted }: { run: Run; fromStep: string; number?: number; onClose: () => void; onStarted: (id: string) => void }) {
  const qc = useQueryClient();
  const plan = useQuery(planQuery(run, fromStep));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function start(again: boolean) {
    setBusy(true); setError(null);
    try {
      const r = again
        ? await post<RunSummary>(`circuits/${run.circuit_id}/runs`, { inputs: run.inputs })
        : await post<RunSummary>(`runs/${run.id}/retry`, { from_step: fromStep });
      qc.invalidateQueries({ queryKey: keys.runs(run.circuit_id) });
      onStarted(r.id);
    } catch (e) { setError(e instanceof ApiError ? e.message : String(e)); } finally { setBusy(false); }
  }
  const p = plan.data;
  return (
    <Dialog open onClose={onClose} title={`Retry from step ${number ?? ''} · ${fromStep}`}
      description={`A new run linked to run #${run.number}, on the circuit as it is now, as ${run.tenant}. Run #${run.number} stays as it was.`}
      footer={<Inline gap={3} justify="end">
        <Button variant="text" onClick={onClose}>Cancel</Button>
        <Button variant="outline" disabled={busy} onClick={() => start(true)}>Run again</Button>
        {p?.possible && <Button variant="primary" icon="rotate-ccw" loading={busy} onClick={() => start(false)}>Retry from {fromStep}</Button>}
      </Inline>}>
      <Stack gap={4}>
        {!p ? <Text role="small" tone="muted">Working out what can be reused…</Text> : !p.possible ? (
          <Callout kind="warning" title="Only Run again is possible">{p.reason}</Callout>
        ) : (
          <>
            <Stack gap={2}><Text role="label" as="h3">Reused from run #{run.number}</Text>
              <Inline gap={2} wrap>{p.reuse.length ? p.reuse.map((s) => <Chip key={s} tone="code">{s}</Chip>) : <Text role="caption">Nothing: every step reruns.</Text>}</Inline></Stack>
            <Stack gap={2}><Text role="label" as="h3">Rerun</Text>
              <ul>{p.rerun.map((r) => <li key={r.step}><Text role="small" as="span"><code>{r.step}</code> · {r.why}</Text></li>)}</ul></Stack>
            <Text role="caption">Configs and credentials are resolved fresh. A call already sent in the earlier run can't be undone.</Text>
          </>
        )}
        {error && <Callout kind="error">{error}</Callout>}
      </Stack>
    </Dialog>
  );
}
