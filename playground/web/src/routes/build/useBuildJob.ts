// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// One build job per visit: its id lives in `?job=` (a refresh reattaches), its view in the Query
// cache, kept current by the job's SSE stream.
import { useCallback, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate, useSearch } from '@tanstack/react-router';
import { API, ApiError, get, post } from '../../lib/api';
import { keys } from '../../lib/queries';
import { useEventStream } from '../../lib/sse';
import { applyBuildEvent, marksFromEvent, type BuildView } from './buildModel';

export interface BuildRow { id: string; kind: 'cli' | 'ai'; connector_id: string; stage: string; status: string; created_at: string }

export function useBuildJob(kind: 'cli' | 'ai') {
  const search = useSearch({ strict: false }) as { job?: string };
  const navigate = useNavigate();
  const qc = useQueryClient();
  const jobId = typeof search.job === 'string' && search.job ? search.job : null;
  const [marks, setMarks] = useState<string[]>([]);

  const job = useQuery({
    queryKey: keys.build(jobId ?? ''),
    enabled: !!jobId,
    queryFn: () => get<BuildView>(`builds/${jobId}`),
    staleTime: Infinity,
    retry: (n, e) => !(e instanceof ApiError && e.status === 404) && n < 2,
  });

  // The latest running job of this kind (offered for reattaching when there's no ?job=).
  const list = useQuery({
    queryKey: keys.builds,
    enabled: !jobId,
    queryFn: () => get<{ items: BuildRow[]; busy: string | null }>('builds'),
  });
  const running = list.data?.items.find((b) => b.kind === kind && (b.status === 'running' || b.id === list.data?.busy)) ?? null;

  const live = job.data && job.data.status !== 'discarded';
  useEventStream(jobId && live ? `${API}/builds/${jobId}/events` : null, (event, data) => {
    const m = marksFromEvent(event, data);
    if (m) { setMarks(m); return; }
    qc.setQueryData<BuildView | undefined>(keys.build(jobId!), (old) => applyBuildEvent(old, event, data));
  });

  const attach = useCallback((id: string | null) => {
    setMarks([]);
    navigate({ to: '.', search: (id ? { job: id } : {}) as never, replace: !!id });
  }, [navigate]);

  const setView = useCallback((view: BuildView) => {
    qc.setQueryData(keys.build(view.id), view);
  }, [qc]);

  /** Creates the job on the first action that needs one; returns its id. */
  const ensure = useCallback(async (connectorId = ''): Promise<string> => {
    if (jobId && job.data && job.data.status !== 'discarded') return jobId;
    const view = await post<BuildView>('builds', { kind, connector_id: connectorId });
    qc.setQueryData(keys.build(view.id), view);
    qc.invalidateQueries({ queryKey: keys.builds });
    attach(view.id);
    return view.id;
  }, [jobId, job.data, kind, qc, attach]);

  return { jobId, job, running, marks, attach, ensure, setView };
}

/** Runs one request at a time per screen; keeps the last error for a Callout. */
export function useAct() {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const run = useCallback(async <T,>(key: string, fn: () => Promise<T>): Promise<T | undefined> => {
    setBusy(key);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(e as Error);
      return undefined;
    } finally {
      setBusy(null);
    }
  }, []);
  return { busy, error, setError, run };
}
