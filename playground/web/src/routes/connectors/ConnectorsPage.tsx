// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Connectors (board 04): every connector with its config count for the header tenant.
import { useMemo, useState } from 'react';
import { type DotStatus, Button, Callout, EmptyState, Inline, LinkButton, ListRow, NativeSelect, SearchInput, Stack, StatusDot, SwitchChip, Text, Tile, type IconName } from '../../ui';
import { useConnectors, usePreloadConnector } from '../../lib/queries';
import { plural } from '../../lib/format';
import type { ConnectorSummary } from '../../lib/types';
import { useCanManageSettings } from '../../lib/auth';
import { NoTenant } from '../shared/NoTenant';
import { ImportDialog } from './ImportDialog';
import css from './ConnectorsPage.module.css';

/** Config health per connector: green when every config passed Test connection; amber when any
 *  config has an issue (its last test failed, or only some configs passed); hollow when no config
 *  has been tested yet. "Set up only" lists connectors with at least one passing config. */
export function configHealth(c: Pick<ConnectorSummary, 'configs' | 'ready_configs' | 'failed_configs'>): DotStatus {
  const ready = c.ready_configs ?? 0;
  const failed = c.failed_configs ?? 0;
  if (c.configs.length > 0 && ready >= c.configs.length) return 'ok';
  if (failed > 0 || ready > 0) return 'warn';
  return 'idle';
}

const HEALTH_LABEL: Record<string, string> = { ok: 'every config passed its test', warn: 'a config failed its test or is untested', idle: 'no config tested yet' };

export function StatusLabel({ c }: { c: Pick<ConnectorSummary, 'status' | 'configs' | 'ready_configs' | 'failed_configs'> }) {
  if (c.status === 'not_set_up') return <Inline gap={2} align="center" wrap={false}><StatusDot status="idle" /><Text role="small" as="span">Not set up</Text></Inline>;
  const health = configHealth(c);
  return <Inline gap={2} align="center" wrap={false}><StatusDot status={health} label={HEALTH_LABEL[health]} /><Text role="small" as="span">{plural(c.configs.length, 'config')}</Text></Inline>;
}

/** Board 04: generic protocols get a line icon instead of letters (no vendor logos, spec §5). */
const TILE_ICON: Record<string, IconName> = { http_generic: 'globe', smtp: 'mail' };

export function ConnectorTile({ id, monogram, size }: { id: string; monogram?: string; size?: 'md' | 'lg' }) {
  return <Tile text={monogram ?? '…'} icon={TILE_ICON[id]} size={size} />;
}

export default function ConnectorsPage() {
  const q = useConnectors();
  const preload = usePreloadConnector();
  const canManage = useCanManageSettings();
  const [importing, setImporting] = useState(false);
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('all');
  const [setUpOnly, setSetUpOnly] = useState(false);
  const [sort, setSort] = useState('name');
  const items = useMemo(() => q.data ?? [], [q.data]);
  const categories = useMemo(() => [...new Set(items.map((i) => i.category))].sort(), [items]);
  const shown = useMemo(() => {
    const s = search.trim().toLowerCase();
    const list = items.filter((c) => (category === 'all' || c.category === category)
      && (!setUpOnly || c.status === 'ready')
      && (!s || `${c.name} ${c.id} ${c.description}`.toLowerCase().includes(s)));
    const rank = (c: ConnectorSummary) => c.status === 'not_set_up' ? 3 : ({ ok: 0, warn: 1 } as Record<string, number>)[configHealth(c)] ?? 2;
    return list.sort((a, b) => (sort === 'setup' ? rank(a) - rank(b) : 0)
      || (sort === 'category' ? a.category.localeCompare(b.category) : 0)
      || a.name.localeCompare(b.name));
  }, [items, search, category, setUpOnly, sort]);

  return (
    <Stack gap={8}>
      <div className={css.head}>
        <Stack gap={3}>
          <Text role="h1">Connectors</Text>
          <div className={css.lede}><Text role="body" tone="fg2">Every system node-wire can connect to. Open one to configure it and read its docs.</Text></div>
        </Stack>
        <SearchInput label="Search connectors" placeholder="Search connectors" value={search} onChange={setSearch} />
      </div>
      <Callout kind="info" noIcon action={(
        <Inline gap={2} align="center">
          {canManage && <Button variant="outline" size="sm" icon="upload" onClick={() => setImporting(true)}>Import</Button>}
          <LinkButton to="/connectors/build" variant="outline" size="sm">Build a connector</LinkButton>
        </Inline>
      )}>
        Need a system that isn't listed? Generate a connector from an OpenAPI spec with the node-wire CLI, or build one with AI.
      </Callout>
      {canManage && <ImportDialog open={importing} onClose={() => setImporting(false)} />}
      <NoTenant>
        <Stack gap={8}>
          <div className={css.filters}>
            <Inline gap={3} align="center">
              <NativeSelect label="Category" hideLabel value={category} onChange={setCategory}
                options={[{ value: 'all', label: 'All categories' }, ...categories.map((c) => ({ value: c, label: c }))]} />
              <SwitchChip label="Set up only" checked={setUpOnly} onChange={setSetUpOnly} />
            </Inline>
            <Inline gap={4} align="center">
              <Text role="code" tone="muted" as="span">{plural(shown.length, 'connector')}</Text>
              <NativeSelect label="Sort" hideLabel value={sort} onChange={setSort}
                options={[{ value: 'name', label: 'Name A–Z' }, { value: 'setup', label: 'Set up first' }, { value: 'category', label: 'Category' }]} />
            </Inline>
          </div>
          {q.isPending ? <div className={css.loading}><Text role="small" tone="muted">Loading connectors…</Text></div> : shown.length === 0 ? (
            <EmptyState icon="search" title="No connectors match" body="Clear the search or the filters." />
          ) : (
            <ul className={css.list} aria-label="Connectors">
              {shown.map((c) => (
                <li key={c.id}>
                  <ListRow to="/connectors/$id" params={{ id: c.id }} onPreload={() => preload(c.id)}
                    tile={<ConnectorTile id={c.id} monogram={c.monogram} />} title={c.name} description={c.description}
                    meta={c.category} status={<StatusLabel c={c} />} />
                </li>
              ))}
            </ul>
          )}
        </Stack>
      </NoTenant>
    </Stack>
  );
}
