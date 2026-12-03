// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Bottom run panel: Run · N errors / Output / Context (ctx) tabs, run picker, step table, failed step's error view.
import { useMemo, useState } from 'react';
import { useReactFlow } from '@xyflow/react';
import { Button, DataTable, ErrorView, IconButton, Inline, JsonTree, LinkButton, NativeSelect, Stack, StatusIcon, SwitchChip, Tabs, TabPanel, Text } from '../../ui';
import { ago, clock, duration } from '../../lib/format';
import type { Run, RunSummary, StepRun } from '../../lib/types';
import { useEditor } from './editorStore';
import { RunOutput } from './RunOutput';
import { RetryDialog, ReuseNote } from './RetryDialog';
import css from './RunPanel.module.css';
import { post } from '../../lib/api';

export const runLabel = (r: RunSummary) => `Run #${r.number} · ${r.status}${r.retry_of ? ' · retry' : ''} · ${ago(r.started_at)}`;
export const stepWord = (s: StepRun) => (s.status === 'not_run' ? s.note ?? 'not run' : s.status === 'ok' && s.reused_from_run ? 'reused' : s.status === 'ok' && s.result != null ? `ok · ${s.result}` : s.status);

export function buildCtx(run: Run): Record<string, unknown> {
  const steps: Record<string, unknown> = {};
  for (const s of run.steps) {
    if (s.step_id === 'trigger') continue;
    steps[s.step_id] = { status: s.status, ...(s.output !== null && s.output !== undefined ? { output: s.output } : {}), ...(s.error ? { error: s.error } : {}), ...(s.result != null ? { result: s.result } : {}) };
  }
  return { tenant: run.tenant, trigger: run.inputs, steps };
}

/** The run's state for the tab bar: "Last run · failed at step 5". */
function runMeta(run: Run | null, numbers: Record<string, number>): string {
  if (!run) return 'Not run yet';
  if (run.status === 'running') return 'Running…';
  if (run.status === 'failed' && run.failed_step) return `Last run · failed at step ${numbers[run.failed_step] ?? '?'}`;
  return `Last run · ${run.status}${run.handled_errors ? ` · ${run.handled_errors} handled error${run.handled_errors === 1 ? '' : 's'}` : ''}`;
}

export function RunPanel({ circuitId, runs, run, numbers, onPickRun, showOnCanvas, onShowOnCanvas, open, onToggle, title }: {
  circuitId: string; runs: RunSummary[]; run: Run | null; numbers: Record<string, number>;
  onPickRun: (id: string) => void; showOnCanvas: boolean; onShowOnCanvas: (v: boolean) => void;
  open: boolean; onToggle: () => void; title: (stepId: string) => string;
}) {
  const [tab, setTab] = useState('run');
  const [errorsOnly, setErrorsOnly] = useState(false);
  const [retry, setRetry] = useState<string | null>(null);
  const rf = useReactFlow();
  const errors = run?.steps.filter((s) => s.status === 'failed').length ?? 0;
  const failed = run?.steps.find((s) => s.step_id === run.failed_step) ?? run?.steps.find((s) => s.status === 'failed' && !s.handled);
  const rows = useMemo(() => (run?.steps ?? []).filter((s) => !errorsOnly || s.status === 'failed'), [run, errorsOnly]);
  const goTo = (id: string) => {
    useEditor.getState().select(id);
    const n = useEditor.getState().nodes.find((x) => x.id === id);
    if (n) rf.setCenter(n.position.x + 100, n.position.y + 38, { zoom: 1, duration: 200 });
  };
  const has = runs.length > 0 && !!run;
  return (
    <>
      <Tabs value={tab} onValueChange={setTab} label="Run panel"
        items={[{ value: 'run', label: errors ? `Run · ${errors} error${errors === 1 ? '' : 's'}` : 'Run' }, { value: 'output', label: 'Output' }, { value: 'ctx', label: 'Context (ctx)' }]}
        end={<Inline gap={3} align="center" wrap={false}>
          <Text role="code" tone="muted" as="span" truncate>{runMeta(has ? run : null, numbers)}</Text>
          <IconButton icon={open ? 'chevron-down' : 'chevron-up'} variant="outline" size="sm" label={open ? 'Collapse run panel' : 'Expand run panel'} onClick={onToggle} />
        </Inline>}>
        {open && (
          <>
            <TabPanel value="run">
              {!has ? <Text role="small" tone="muted">Run the circuit to see each step and any errors here.</Text> : (
                <Stack gap={4}>
                  <Inline gap={3} align="center" wrap>
                    <NativeSelect label="Showing" size="sm" mono value={run.id} onChange={onPickRun} options={runs.map((r) => ({ value: r.id, label: runLabel(r) }))} />
                    <SwitchChip label="Show on canvas" checked={showOnCanvas} onChange={onShowOnCanvas} />
                    {run.status === 'running' && <Button size="sm" variant="outline" icon="square" onClick={() => post(`runs/${run.id}/cancel`)}>Cancel run</Button>}
                    <span className={css.spacer} />
                    <LinkButton to="/circuits/$id/runs/$runId" params={{ id: circuitId, runId: run.id }} variant="quiet" size="sm" iconRight="external-link">Open run view</LinkButton>
                  </Inline>
                  {run.message && <Text role="small" tone="fg2">{run.message}</Text>}
                  {failed?.error && (
                    <Stack gap={3}>
                      <Inline gap={3} align="center" wrap>
                        <Text role="h3" as="h3">Step {numbers[failed.step_id] ?? failed.ord} · {title(failed.step_id)}</Text>
                        <Text role="code" tone="muted" as="span">{failed.step_id}{failed.started_at ? ` · ${clock(failed.started_at)}` : ''}</Text>
                      </Inline>
                      <ErrorView error={failed.error} durationMs={failed.duration_ms} input={failed.inputs} ctxPath={`ctx.steps.${failed.step_id}.error`} titleAs="h4"
                        actions={<Inline gap={2} align="center" wrap>
                          <Button size="sm" variant="primary" onClick={() => goTo(failed.step_id)}>Go to node</Button>
                          {run.status !== 'running' && <>
                            <Button size="sm" variant="outline" icon="rotate-ccw" onClick={() => setRetry(failed.step_id)}>Retry from this step</Button>
                            <ReuseNote run={run} fromStep={failed.step_id} numbers={numbers} />
                          </>}
                        </Inline>} />
                    </Stack>
                  )}
                  <Stack gap={2}>
                    <Inline justify="between" align="center">
                      <Text role="label" as="h3">Steps</Text>
                      <SwitchChip label="Errors only" checked={errorsOnly} onChange={setErrorsOnly} />
                    </Inline>
                    <DataTable<StepRun> label="Steps" density="sm" rows={rows} rowKey={(s) => s.step_id} onRowClick={(s) => goTo(s.step_id)}
                      muted={(s) => s.status === 'skipped' || s.status === 'not_run'}
                      columns={[
                        { key: 'time', header: 'Time', width: 'sm', render: (s) => <Text role="code" as="span">{clock(s.started_at)}</Text> },
                        { key: 'n', header: '#', width: 'xs', render: (s) => numbers[s.step_id] ?? s.ord },
                        { key: 'node', header: 'Node', rowHeader: true, render: (s) => <Text role="code" as="span">{s.step_id}</Text> },
                        { key: 'call', header: 'Call', render: (s) => <Text role="caption" as="span">{s.config_used ?? ''}</Text> },
                        { key: 'took', header: 'Took', width: 'sm', render: (s) => duration(s.duration_ms) },
                        { key: 'status', header: 'Status', width: 'md', render: (s) => <Inline gap={2} align="center"><StatusIcon status={s.status === 'waiting' ? 'waiting' : s.status} decorative /><Text role="small" as="span">{stepWord(s)}</Text></Inline> },
                      ]} />
                  </Stack>
                </Stack>
              )}
            </TabPanel>
            <TabPanel value="output">{has ? <RunOutput run={run} numbers={numbers} title={title} /> : <Text role="small" tone="muted">Run the circuit to see its final output here.</Text>}</TabPanel>
            <TabPanel value="ctx">{has ? <JsonTree title="ctx" value={buildCtx(run)} /> : <Text role="small" tone="muted">Run the circuit to see its context here.</Text>}</TabPanel>
          </>
        )}
      </Tabs>
      {retry && run && <RetryDialog run={run} fromStep={retry} number={numbers[retry]} onClose={() => setRetry(null)} onStarted={(id) => { setRetry(null); onPickRun(id); }} />}
    </>
  );
}
