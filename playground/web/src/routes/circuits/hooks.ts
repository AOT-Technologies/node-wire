// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useEffect, useMemo } from 'react';
import { useQueries, useQueryClient } from '@tanstack/react-query';
import { get } from '../../lib/api';
import { keys, useConnectors, useRun } from '../../lib/queries';
import { useEventStream } from '../../lib/sse';
import type { ActionSchema, Run, StepDef, StepRun } from '../../lib/types';
import type { ActionInfo, ActionLookup } from '../../domain/circuit';
import { schemaFields, typeLabel } from '../shared/schema';

export function infoFromSchema(s: ActionSchema): ActionInfo {
  const out = s.output_schema;
  return {
    inputs: schemaFields(s.input_schema).map((f) => ({ key: f.key, type: f.type, required: f.required })),
    outputs: Object.entries<any>(out?.properties ?? {}).map(([key, v]) => ({ key, type: typeLabel(v, out) })),
  };
}

/** Everything the editor needs to know about connectors for the header tenant. */
export function useCircuitCatalog(steps: StepDef[]) {
  const connectors = useConnectors();
  const pairs = useMemo(() => {
    const seen = new Set<string>();
    return steps.filter((s) => s.kind === 'connector' && s.connector_id && s.action)
      .map((s) => [s.connector_id!, s.action!] as const)
      .filter(([c, a]) => { const k = `${c}.${a}`; if (seen.has(k)) return false; seen.add(k); return true; });
  }, [steps]);
  const schemas = useQueries({
    queries: pairs.map(([c, a]) => ({ queryKey: keys.schema(c, a), queryFn: () => get<ActionSchema>(`connectors/${c}/actions/${a}`), staleTime: Infinity, retry: false })),
  });
  const infoMap = useMemo(() => {
    const m: Record<string, ActionInfo> = {};
    schemas.forEach((q, i) => { if (q.data) m[`${pairs[i][0]}.${pairs[i][1]}`] = infoFromSchema(q.data); });
    return m;
  }, [schemas, pairs]);
  const lookup: ActionLookup = (c, a) => infoMap[`${c}.${a}`];
  const list = connectors.data ?? [];
  const configs = Object.fromEntries(list.filter((c) => c.configs.length).map((c) => [c.id, c.configs]));
  const names = Object.fromEntries(list.map((c) => [c.id, c.name]));
  const display = Object.fromEntries(list.map((c) => [c.id, { name: c.name, monogram: c.monogram }]));
  return { connectors: list, lookup, configs, names, display, infoMap };
}

/** A run kept live: snapshot then step events into the Query cache. */
export function useLiveRun(runId: string | null) {
  const qc = useQueryClient();
  const run = useRun(runId);
  const live = run.data?.status === 'running';
  const status = run.data?.status;
  const circuitId = run.data?.circuit_id;
  useEffect(() => {
    // A run that finished before its stream opened: refresh the run picker and the list.
    if (status && status !== 'running' && circuitId) {
      qc.invalidateQueries({ queryKey: keys.runs(circuitId) });
      qc.invalidateQueries({ queryKey: keys.circuits });
    }
  }, [status, circuitId, qc]);
  useEventStream(runId && (live || !run.data) ? `/playground/api/runs/${runId}/events` : null, (event, data) => {
    const key = keys.run(runId!);
    if (event === 'snapshot') { qc.setQueryData(key, data as Run); return; }
    qc.setQueryData<Run>(key, (prev) => {
      if (!prev) return prev;
      if (event === 'step_started') return { ...prev, steps: prev.steps.map((s) => (s.step_id === data.step_id ? { ...s, status: 'running', started_at: data.started_at } : s)) };
      if (event === 'step_finished') return { ...prev, steps: prev.steps.map((s) => (s.step_id === data.step_id ? { ...s, ...(data as Partial<StepRun>) } : s)) };
      if (event === 'run_finished') return { ...prev, ...data };
      return prev;
    });
    if (event === 'run_finished') {
      qc.invalidateQueries({ queryKey: ['runs'] });
      qc.invalidateQueries({ queryKey: keys.circuits });
    }
  }, ['run_finished']);
  return run;
}

export const stepMap = (run: Run | undefined | null): Record<string, StepRun> | null =>
  run ? Object.fromEntries(run.steps.map((s) => [s.step_id, s])) : null;
