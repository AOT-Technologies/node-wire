// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// TanStack Query hooks: one key per server resource; the tenant is part of tenant-scoped keys.
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { get } from './api';
import { useTenant } from './tenant';
import type { ActionSchema, TenantRow, Circuit, CircuitRow, ConnectorDetail, ConnectorSummary, Models, Run, RunSummary, Status, Template } from './types';

export const keys = {
  status: ['status'] as const,
  tenants: ['tenants'] as const,
  connectors: (t: string | null) => ['connectors', t] as const,
  connector: (id: string, t: string | null, q = '') => ['connector', id, t, q] as const,
  schema: (id: string, action: string) => ['schema', id, action] as const,
  readme: (id: string) => ['readme', id] as const,
  circuits: ['circuits'] as const,
  circuit: (id: string) => ['circuit', id] as const,
  runs: (circuitId: string) => ['runs', circuitId] as const,
  run: (id: string) => ['run', id] as const,
  templates: ['templates'] as const,
  chats: ['chats'] as const,
  chat: (id: string) => ['chat', id] as const,
  models: ['models'] as const,
  builds: ['builds'] as const,
  build: (id: string) => ['build', id] as const,
};

export const useStatus = () => useQuery({ queryKey: keys.status, queryFn: () => get<Status>('status'), staleTime: Infinity });

export function useTenants(enabled: boolean) {
  return useQuery({
    queryKey: keys.tenants,
    enabled,
    // Every tenant the playground knows (created here, or with a config), less the disabled ones:
    // they can't run anything, so pickers never offer them.
    queryFn: async () => {
      const r = await get<{ items: TenantRow[] }>('tenants', { tenant: null });
      return r.items.filter((t) => t.enabled !== false).map((t) => t.id);
    },
  });
}

/** The tenant the screens use: the header tenant, or `__default__` with multitenancy off. */
export function useEffectiveTenant(): string | null {
  const status = useStatus().data;
  const tenant = useTenant((s) => s.tenant);
  if (!status) return null;
  return status.multitenancy ? tenant : status.default_tenant;
}

export function useConnectors() {
  const tenant = useEffectiveTenant();
  return useQuery({
    queryKey: keys.connectors(tenant),
    enabled: tenant !== null,
    queryFn: () => get<{ tenant: string; items: ConnectorSummary[] }>('connectors').then((r) => r.items),
  });
}

export function useConnector(id: string, q = '') {
  const tenant = useEffectiveTenant();
  return useQuery({
    queryKey: keys.connector(id, tenant, q),
    enabled: tenant !== null,
    queryFn: () => get<ConnectorDetail>(`connectors/${encodeURIComponent(id)}${q ? `?q=${encodeURIComponent(q)}` : ''}`),
    placeholderData: (prev) => prev,
  });
}

export function useActionSchema(id: string | null | undefined, action: string | null | undefined) {
  return useQuery({
    queryKey: keys.schema(id ?? '', action ?? ''),
    enabled: !!id && !!action,
    staleTime: Infinity,
    queryFn: () => get<ActionSchema>(`connectors/${id}/actions/${action}`),
  });
}

export function usePreloadConnector() {
  const qc = useQueryClient();
  const tenant = useEffectiveTenant();
  return (id: string) => qc.prefetchQuery({ queryKey: keys.connector(id, tenant, ''), queryFn: () => get<ConnectorDetail>(`connectors/${id}`) });
}

export const useTemplates = () => useQuery({ queryKey: keys.templates, queryFn: () => get<{ items: Template[] }>('templates').then((r) => r.items), staleTime: Infinity });
export const useCircuits = () => useQuery({ queryKey: keys.circuits, queryFn: () => get<{ items: CircuitRow[] }>('circuits').then((r) => r.items) });
export const useCircuit = (id: string) => useQuery({ queryKey: keys.circuit(id), queryFn: () => get<Circuit>(`circuits/${id}`), staleTime: Infinity });
export const useRuns = (circuitId: string) => useQuery({ queryKey: keys.runs(circuitId), queryFn: () => get<{ items: RunSummary[] }>(`circuits/${circuitId}/runs`).then((r) => r.items) });
export const useRun = (id: string | null) => useQuery({ queryKey: keys.run(id ?? ''), enabled: !!id, queryFn: () => get<Run>(`runs/${id}`) });
export const useModels = () => useQuery({ queryKey: keys.models, queryFn: () => get<Models>('models') });
