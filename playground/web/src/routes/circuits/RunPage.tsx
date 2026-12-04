// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Circuit run (board 09): read-only canvas with statuses and the path taken, run meta, per-step panel.
import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useParams } from '@tanstack/react-router';
import { useQueryClient } from '@tanstack/react-query';
import { ReactFlowProvider } from '@xyflow/react';
import { Button, Callout, Card, CodeBlock, DataTable, EmptyState, ErrorView, Icon, Inline, JsonTree, KeyValue, LinkButton, NativeSelect, Spinner, Stack, StatusDot, StatusIcon, TabPanel, Tabs, Text, attemptsText } from '../../ui';
import { post } from '../../lib/api';
import { clock, dateTime, duration } from '../../lib/format';
import { keys, useCircuit, useRuns } from '../../lib/queries';
import type { Run, RunSummary, StepRun } from '../../lib/types';
import { computeWarnings, stepNumbers, type StepNode } from '../../domain/circuit';
import { Canvas, CanvasZoom } from '../../canvas/Canvas';
import { CanvasInfoContext } from '../../canvas/CanvasInfo';
import { useEditor } from './editorStore';
import { stepMap, useCircuitCatalog, useLiveRun } from './hooks';
import { RetryDialog, ReuseNote } from './RetryDialog';
import { RunOutput } from './RunOutput';
import { buildCtx, runLabel, stepWord } from './RunPanel';
import { stepLabels } from '../../canvas/StepNode';
import css from './RunPage.module.css';

export default function RunPage() {
  const { id, runId } = useParams({ strict: false }) as { id: string; runId: string };
  const run = useLiveRun(runId);
  const circuit = useCircuit(id);
  const load = useEditor((s) => s.load);
  // Show the run's own definition snapshot (what actually ran).
  useEffect(() => {
    if (run.data && circuit.data) load({ ...circuit.data, definition: run.data.definition });
  }, [run.data?.id, circuit.data?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  if (run.isError) return <div className={css.center}><EmptyState icon="alert-circle" title="Run not found" body="Old runs are pruned (the latest 50 per circuit are kept)." /></div>;
  if (!run.data || !circuit.data) return <div className={css.center}><Spinner label="Loading run" /></div>;
  return <ReactFlowProvider><RunView run={run.data} circuitName={circuit.data.name} /></ReactFlowProvider>;
}

const RUN_ICON = { succeeded: 'ok', failed: 'failed', running: 'running', cancelled: 'cancelled' } as const;

function inputsText(inputs: Record<string, unknown>): string {
  const e = Object.entries(inputs);
  return e.length ? e.map(([k, v]) => `${k} = ${typeof v === 'string' ? v : JSON.stringify(v)}`).join(', ') : 'none';
}

function RunView({ run, circuitName }: { run: Run; circuitName: string }) {
  const navigate = useNavigate();
  const qc = useQueryClient();
  const runs = useRuns(run.circuit_id);
  const nodes = useEditor((s) => s.nodes);
  const edges = useEditor((s) => s.edges);
  const selected = useEditor((s) => s.selectedId);
  const steps = useMemo(() => nodes.map((n: StepNode) => n.data.step).filter(Boolean) as NonNullable<StepNode['data']['step']>[], [nodes]);
  const cat = useCircuitCatalog(steps);
  const numbers = useMemo(() => stepNumbers(nodes, edges), [nodes, edges]);
  const info = useMemo(() => ({ run: stepMap(run), warnings: computeWarnings(nodes, edges, { lookup: cat.lookup, tenant: run.tenant, configs: cat.configs, names: cat.names }), connectors: cat.display, readOnly: true }), [run, nodes, edges, cat]);
  const failedId = run.failed_step ?? run.steps.find((s) => s.status === 'failed')?.step_id ?? null;
  const focus = selected ?? failedId;
  const step = run.steps.find((s) => s.step_id === focus);
  const [tab, setTab] = useState('steps');
  const [retry, setRetry] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const total = run.finished_at ? Date.parse(run.finished_at) - Date.parse(run.started_at) : null;
  const latest = runs.data?.[0]?.id === run.id;
  const failures = run.steps.filter((s) => s.status === 'failed');
  const labels = (id: string) => stepLabels(steps.find((x) => x.id === id) ?? null, cat.display);
  const num = (id: string) => numbers[id] ?? run.steps.find((s) => s.step_id === id)?.ord;
  async function again() {
    setBusy(true);
    try {
      const r = await post<RunSummary>(`circuits/${run.circuit_id}/runs`, { inputs: run.inputs });
      qc.invalidateQueries({ queryKey: keys.runs(run.circuit_id) });
      navigate({ to: '/circuits/$id/runs/$runId', params: { id: run.circuit_id, runId: r.id } });
    } finally { setBusy(false); }
  }
  const show = (id: string) => { useEditor.getState().select(id); setTab('steps'); };
  const headline = run.status === 'failed' && failedId ? <>Failed at step {num(failedId)} · <code>{failedId}</code></>
    : run.status === 'running' ? 'Running…'
      : run.status === 'cancelled' ? 'Cancelled'
        : `Succeeded${run.handled_errors ? ` · ${run.handled_errors} handled error${run.handled_errors === 1 ? '' : 's'}` : ''}`;
  const sel = step ? labels(step.step_id) : null;
  const selDef = step ? steps.find((x) => x.id === step.step_id) : undefined;
  return (
    <CanvasInfoContext.Provider value={info}>
      <div className={css.page}>
        <div className={css.bar}>
          <Button variant="text" size="sm" icon="chevron-left" onClick={() => navigate({ to: '/circuits' })}>Circuits</Button>
          <Stack gap={0}>
            <Text role="label" as="span">{latest ? 'Latest run' : `Run #${run.number}`}</Text>
            <Text role="h3" as="h1">{circuitName}</Text>
          </Stack>
          <NativeSelect label="Choose a run" hideLabel size="sm" mono value={run.id} onChange={(r) => navigate({ to: '/circuits/$id/runs/$runId', params: { id: run.circuit_id, runId: r } })}
            options={(runs.data ?? [run]).map((r) => ({ value: r.id, label: runLabel(r) }))} />
          <span className={css.spacer} />
          {run.status === 'running' && <Button variant="outline" icon="square" onClick={() => post(`runs/${run.id}/cancel`)}>Cancel run</Button>}
          <LinkButton to="/circuits/$id" params={{ id: run.circuit_id }} variant="outline" icon="pencil">Edit circuit</LinkButton>
          <Button variant="primary" icon="play" loading={busy} disabled={run.status === 'running'} onClick={again}>Run again</Button>
        </div>
        <section className={css.canvas} aria-label="Run canvas (read-only)">
          <Canvas readOnly onNodeClick={(nid) => show(nid)}>
            <div className={css.note}><Inline gap={2} align="center"><Icon name="lock" size={16} /><Text role="caption" as="span">Read only · click a step to inspect it</Text></Inline></div>
            <div className={css.legend}>
              <Inline gap={4} align="center" wrap>
                <Inline gap={2} align="center"><StatusDot status="ok" /><Text role="caption" as="span">ok</Text></Inline>
                <Inline gap={2} align="center"><StatusIcon status="failed" decorative /><Text role="caption" as="span">failed</Text></Inline>
                <Inline gap={2} align="center"><StatusDot status="skip" /><Text role="caption" as="span">skipped</Text></Inline>
                <Inline gap={2} align="center"><span className={css.pathKey} aria-hidden="true" /><Text role="caption" as="span">path taken</Text></Inline>
              </Inline>
            </div>
            <div className={css.zoom}><CanvasZoom /></div>
          </Canvas>
        </section>
        <aside className={css.side} aria-label="Run details">
          <div className={css.head}>
            <Stack gap={4}>
              <Inline gap={2} align="center">
                <StatusIcon status={RUN_ICON[run.status]} size={20} decorative />
                <Text role="h3" as="h2">{headline}</Text>
              </Inline>
              {run.retry_of && <Text role="caption">Retry of an earlier run from <code>{run.from_step}</code>.</Text>}
              {run.message && <Callout kind={run.status === 'failed' ? 'error' : 'info'}>{run.message}</Callout>}
              <KeyValue layout="grid" items={[
                { key: 'Started', value: dateTime(run.started_at), mono: true },
                { key: 'Duration', value: total != null ? duration(total) : 'running…', mono: true },
                { key: 'Ran as', value: run.tenant, mono: true },
                { key: 'Inputs', value: inputsText(run.inputs), mono: true },
              ]} />
              {failedId && run.status !== 'running' && (
                <Inline gap={3} align="center" wrap>
                  <Button size="sm" variant="primary" icon="rotate-ccw" onClick={() => setRetry(failedId)}>Retry from step {num(failedId)}</Button>
                  <ReuseNote run={run} fromStep={failedId} numbers={numbers} />
                </Inline>
              )}
            </Stack>
          </div>
          <div className={css.body}>
            <Tabs value={tab} onValueChange={setTab} label="Run details"
              items={[{ value: 'steps', label: 'Steps' }, { value: 'errors', label: failures.length ? `Errors · ${failures.length}` : 'Errors' }, { value: 'output', label: 'Output' }, { value: 'ctx', label: 'Context (ctx)' }]}>
              <TabPanel value="steps">
                <Stack gap={5}>
                  <DataTable<StepRun> label="Steps" density="sm" rows={run.steps} rowKey={(s) => s.step_id} onRowClick={(s) => show(s.step_id)}
                    muted={(s) => s.status === 'skipped' || s.status === 'not_run'}
                    columns={[
                      { key: 'n', header: '#', width: 'xs', render: (s) => num(s.step_id) },
                      { key: 'node', header: 'Step', rowHeader: true, render: (s) => <Text role="code" as="span" strong={s.step_id === focus}>{s.step_id}</Text> },
                      { key: 'took', header: 'Took', width: 'sm', align: 'end', render: (s) => <Text role="code" tone="muted" as="span">{s.duration_ms != null ? duration(s.duration_ms) : '—'}</Text> },
                      { key: 'status', header: 'Status', width: 'sm', align: 'end', render: (s) => <Inline gap={2} align="center" justify="end"><StatusIcon status={s.status === 'waiting' ? 'waiting' : s.status} decorative /><Text role="small" as="span">{stepWord(s)}</Text></Inline> },
                    ]} />
                  {step && sel ? (
                    <section aria-label="Selected step">
                      <Stack gap={4}>
                        <Stack gap={1}>
                          <Text role="label" as="span">Step {num(step.step_id)} · {sel.kind}</Text>
                          <Text role="h2" as="h3">{sel.title}</Text>
                          <Text role="code" tone="fg2" as="span">
                            {selDef?.kind === 'connector' ? `${selDef.connector_id}.${selDef.action ?? '?'}` : step.step_id} · {stepWord(step)}{step.duration_ms != null ? ` · ${duration(step.duration_ms)}` : ''}{step.config_used ? ` · config ${step.config_used}` : ''}
                          </Text>
                        </Stack>
                        {step.note && step.status !== 'ok' && <Text role="small" tone="fg2">{step.note}</Text>}
                        {step.reused_from_run && <Text role="caption">Reused from an earlier run: not called again.</Text>}
                        {step.inputs && Object.keys(step.inputs).length > 0 && <CodeBlock title="Input" code={JSON.stringify(step.inputs, null, 2)} copy maxLines={16} />}
                        {step.result != null && <Text role="code">result: {String(step.result)}</Text>}
                        {step.output != null && <CodeBlock title={`Output · ctx.steps.${step.step_id}.output`} code={JSON.stringify(step.output, null, 2)} copy maxLines={20} />}
                        {step.error && <ErrorView error={step.error} durationMs={step.duration_ms} input={step.inputs} ctxPath={`ctx.steps.${step.step_id}.error`}
                          actions={run.status !== 'running' && step.step_id !== 'trigger' && step.step_id !== failedId
                            ? <Button size="sm" variant="outline" icon="rotate-ccw" onClick={() => setRetry(step.step_id)}>Retry from step {num(step.step_id)}</Button> : undefined} />}
                      </Stack>
                    </section>
                  ) : <Text role="small" tone="muted">Select a step on the canvas to see its input, output and error.</Text>}
                </Stack>
              </TabPanel>
              <TabPanel value="errors">
                <Stack gap={3}>
                  {failures.map((f) => {
                    const l = labels(f.step_id);
                    return (
                      <Card key={f.step_id} padding="sm">
                        <Stack gap={2}>
                          <Inline gap={2} align="center"><StatusIcon status="failed" decorative /><Text role="small" strong as="span">Step {num(f.step_id)} · {l.kind} · {l.title}</Text></Inline>
                          {f.error && <Text role="code" tone="fg2" as="span">{f.error.vendor_code ?? f.error.code} · {attemptsText(f.error) ?? 'attempt ?'}{f.started_at ? ` · ${clock(f.started_at)}` : ''}</Text>}
                          <div><Button variant="text" size="sm" iconRight="arrow-right" onClick={() => show(f.step_id)}>Show this step</Button></div>
                        </Stack>
                      </Card>
                    );
                  })}
                  <Text role="caption">{failures.length ? `${failures.length} error${failures.length === 1 ? '' : 's'} in this run.` : 'No errors in this run.'}</Text>
                </Stack>
              </TabPanel>
              <TabPanel value="output"><RunOutput run={run} numbers={numbers} title={(sid) => labels(sid).title} /></TabPanel>
              <TabPanel value="ctx"><JsonTree title="ctx" value={buildCtx(run)} /></TabPanel>
            </Tabs>
          </div>
        </aside>
      </div>
      {retry && <RetryDialog run={run} fromStep={retry} number={numbers[retry]} onClose={() => setRetry(null)}
        onStarted={(rid) => { setRetry(null); navigate({ to: '/circuits/$id/runs/$runId', params: { id: run.circuit_id, runId: rid } }); }} />}
    </CanvasInfoContext.Provider>
  );
}
