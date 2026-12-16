// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Tenants (board 07): list, search, New tenant (saved on the server and usable at once),
// enable/disable, Delete; Rename is a visible, disabled placeholder for a later phase. A disabled
// tenant keeps its configs, but node-wire refuses its connector calls and the header switcher
// doesn't offer it. A tenant without configs has nothing to switch off, so its switch waits.
import { useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { AlertDialog, Button, Callout, Chip, DataTable, Dialog, EmptyState, Field, Inline, SearchInput, Stack, Switch, Text, TextInput } from '../../ui';
import { del, get, post, put } from '../../lib/api';
import { plural } from '../../lib/format';
import { ADMIN_ONLY_SETTINGS, useCanManageSettings } from '../../lib/auth';
import { keys, useStatus } from '../../lib/queries';
import { TENANT_ID, useTenant } from '../../lib/tenant';
import type { TenantRow } from '../../lib/types';
import css from './TenantsPage.module.css';

const LATER = 'coming in a later phase';


export default function TenantsPage() {
  const status = useStatus().data;
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { tenant, setTenant } = useTenant();
  const canManage = useCanManageSettings();
  const list = useQuery({ queryKey: ['tenant-list'], queryFn: () => get<{ items: TenantRow[] }>('tenants').then((r) => r.items) });
  const [creating, setCreating] = useState(false);
  const [newId, setNewId] = useState('');
  const [deleting, setDeleting] = useState<TenantRow | null>(null);
  const [busy, setBusy] = useState(false);
  const [search, setSearch] = useState('');
  const [switching, setSwitching] = useState<string | null>(null);
  const [switchError, setSwitchError] = useState<string | null>(null);
  const real = list.data ?? [];
  const rows: TenantRow[] = [...real].sort((a, b) => a.id.localeCompare(b.id));
  const q = search.trim().toLowerCase();
  const shown = q ? rows.filter((r) => r.id.includes(q)) : rows;
  const idError = newId && !TENANT_ID.test(newId) ? 'Lowercase letters, numbers and hyphens; starts with a letter or number.'
    : rows.some((r) => r.id === newId) ? 'That tenant already exists.' : newId === '__default__' ? 'Reserved.' : undefined;

  const [createError, setCreateError] = useState<string | null>(null);
  async function create() {
    if (!newId || idError) return;
    setBusy(true); setCreateError(null);
    try {
      await post('tenants', { id: newId }, { tenant: null });
      await Promise.all([qc.invalidateQueries({ queryKey: ['tenant-list'] }), qc.invalidateQueries({ queryKey: keys.tenants })]);
      setTenant(newId);
      setCreating(false);
      setNewId('');
      navigate({ to: '/connectors' });
    } catch (e) {
      setCreateError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }

  async function setEnabled(row: TenantRow, enabled: boolean) {
    setSwitching(row.id); setSwitchError(null);
    try {
      await put(`/v1/tenants/${encodeURIComponent(row.id)}/enabled`, { enabled }, { tenant: null });
      // The header list drops a disabled tenant; if it was the current one, the switcher moves on.
      await Promise.all([qc.invalidateQueries({ queryKey: ['tenant-list'] }), qc.invalidateQueries({ queryKey: keys.tenants })]);
    } catch (e) {
      setSwitchError(`Couldn't ${enabled ? 'enable' : 'disable'} ${row.id}: ${e instanceof Error ? e.message : String(e)}`);
    } finally { setSwitching(null); }
  }

  async function remove(row: TenantRow) {
    setBusy(true);
    try {
      for (const [cid, names] of Object.entries(row.connectors)) {
        const ordered = [...names].sort((a, b) => (a === 'default' ? 1 : 0) - (b === 'default' ? 1 : 0));
        for (const name of ordered) {
          // Deleting the last config of a scope is always allowed; others go first.
          await del(`/v1/connectors/${cid}/configs/${encodeURIComponent(name)}`, { tenant: row.id }).catch(async () => {
            const other = names.find((n) => n !== name);
            await del(`/v1/connectors/${cid}/configs/${encodeURIComponent(name)}${other ? `?new_default=${encodeURIComponent(other)}` : ''}`, { tenant: row.id });
          });
        }
      }
      await del(`tenants/${encodeURIComponent(row.id)}`, { tenant: null });
      if (tenant === row.id) setTenant(rows.find((r) => r.id !== row.id)?.id ?? null);
      setDeleting(null);
      qc.invalidateQueries();
    } finally { setBusy(false); }
  }

  if (status && !status.multitenancy) {
    return (
      <Stack gap={6}>
        <Text role="h1">Tenants</Text>
        <Callout kind="info" title="Multitenancy is off">Every call runs as the operator's default tenant. Set <code>NW_MULTITENANCY_ENABLED=true</code> and restart to work with tenants.</Callout>
      </Stack>
    );
  }
  return (
    <Stack gap={6}>
      <div className={css.head}>
        <Stack gap={3}>
          <Text role="h1">Tenants</Text>
          <div className={css.lede}><Text role="body" tone="fg2">Create, disable and delete tenants. Each tenant has its own connector configs and secrets, and the header tenant drives every screen.</Text></div>
        </Stack>
        {canManage && <Button variant="primary" icon="plus" onClick={() => setCreating(true)}>New tenant</Button>}
      </div>
      {!canManage && <Callout kind="info">Only an admin can create, disable or delete tenants.</Callout>}
      <div className={css.toolbar}>
        <div className={css.search}><SearchInput label="Search tenants" placeholder="Search tenants" value={search} onChange={setSearch} /></div>
        <Text role="code" tone="muted" as="span">{plural(rows.length, 'tenant')} · {rows.filter((r) => r.enabled !== false).length} enabled</Text>
      </div>
      {switchError && <Callout kind="error">{switchError}</Callout>}
      <DataTable<TenantRow>
        label="Tenants"
        rows={shown}
        rowKey={(r) => r.id}
        empty={q
          ? <EmptyState icon="search" title="No tenants match" body="Clear the search to see every tenant." />
          : <EmptyState icon="users" title="No tenants yet" body="Create one, then set up its first connector." />}
        columns={[
          { key: 'id', header: 'Tenant', rowHeader: true, render: (r) => (
            <Inline gap={2} align="center"><Text role="code" as="span" strong tone={r.enabled === false ? 'muted' : undefined}>{r.id}</Text>
              {r.id === tenant && <Chip tone="inverse">current</Chip>}</Inline>) },
          { key: 'connectors', header: 'Connectors set up', render: (r) => {
            const ids = Object.keys(r.connectors);
            return ids.length ? <Inline gap={2} wrap>{ids.map((c) => <Chip key={c} tone="code">{c}</Chip>)}</Inline> : <Text role="caption" as="span">None</Text>;
          } },
          { key: 'status', header: 'Status', width: 'md', render: (r) => (
            // Without a config there is nothing in node-wire to switch off yet.
            <Switch checked={r.enabled !== false} disabled={!canManage || r.has_configs === false || switching === r.id} hideLabel stateLabels={['Enabled', 'Disabled']}
              label={r.has_configs === false ? `${r.id} has no connector config yet, so there is nothing to disable` : `${r.id} enabled`}
              onChange={(v) => void setEnabled(r, v)} />
          ) },
          { key: 'actions', header: 'Actions', width: 'lg', align: 'end', render: (r) => (
            <Inline gap={2} justify="end" wrap={false}>
              <Button size="sm" disabled title={`Rename · ${LATER}`} aria-label={`Rename ${r.id} · ${LATER}`}>Rename</Button>
              <Button size="sm" variant="danger" icon="trash" disabled={!canManage} title={canManage ? undefined : ADMIN_ONLY_SETTINGS} aria-label={`Delete ${r.id}`} onClick={() => setDeleting(r)}>Delete</Button>
            </Inline>
          ) },
        ]}
      />
      <Text role="caption">Tenant IDs are sent in the X-Tenant-ID header and can&apos;t be changed. Connector configs for each tenant are managed on the Connectors pages. A disabled tenant keeps its configs, but its connector calls are refused and the header doesn&apos;t offer it. A new tenant can be used right away; it can be disabled once it has a connector config. Rename is coming in a later phase.</Text>
      <Dialog open={creating} onClose={() => setCreating(false)} title="New tenant"
        footer={<Inline gap={3} justify="end"><Button variant="text" onClick={() => setCreating(false)}>Cancel</Button><Button variant="primary" loading={busy} disabled={!newId || !!idError} onClick={() => void create()}>Create and set up connectors</Button></Inline>}>
        <form onSubmit={(e) => { e.preventDefault(); void create(); }}>
          {createError && <Callout kind="error">{createError}</Callout>}
          <Field label="Tenant ID" htmlFor="new-tenant" error={idError} hint="Lowercase letters, numbers and hyphens. Can't be changed later.">
            <TextInput id="new-tenant" mono autoFocus value={newId} placeholder="riverside-hospital" onChange={(e) => setNewId(e.target.value.trim())} />
          </Field>
        </form>
      </Dialog>
      {deleting && (
        <AlertDialog open onClose={() => setDeleting(null)} title={`Delete ${deleting.id}?`}
          body={(
            <Stack gap={3}>
              <span>This removes the tenant and all of its connector configs and secrets ({plural(Object.values(deleting.connectors).flat().length, 'config')}). Circuits and chats stay.</span>
              {deleting.id === tenant && (
                <span>You&apos;re using this tenant right now. After it&apos;s deleted, the app switches to <code>{rows.find((r) => r.id !== deleting.id)?.id ?? 'no tenant'}</code>.</span>
              )}
            </Stack>
          )}
          confirmLabel="Delete tenant" confirmText={deleting.id} busy={busy} onConfirm={() => remove(deleting)} />
      )}
    </Stack>
  );
}
