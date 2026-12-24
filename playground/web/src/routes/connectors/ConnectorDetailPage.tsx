// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Connector detail (board 05): Configuration (configs, form, Test connection) and Docs (README, actions, Try it).
import { lazy, Suspense, useState } from 'react';
import { useParams } from '@tanstack/react-router';
import { Breadcrumb, Button, Chip, EmptyState, Inline, Stack, Tabs, TabPanel, Text } from '../../ui';
import { useConnector, useEffectiveTenant } from '../../lib/queries';
import { download } from '../../lib/api';
import { useCanManageSettings } from '../../lib/auth';
import { ErrorNote } from '../build/BuildShared';
import { useAct } from '../build/useBuildJob';
import { NoTenant } from '../shared/NoTenant';
import { ConfigurationTab } from './ConfigurationTab';
import { ConnectorTile } from './ConnectorsPage';
import css from './ConnectorDetailPage.module.css';

const DocsTab = lazy(() => import('./DocsTab'));

export default function ConnectorDetailPage() {
  const { id } = useParams({ strict: false }) as { id: string };
  const q = useConnector(id);
  const tenant = useEffectiveTenant();
  const canManage = useCanManageSettings();
  const { busy, error, run } = useAct();
  const [tab, setTab] = useState(() => (new URLSearchParams(window.location.search).get('tab') === 'docs' ? 'docs' : 'config'));
  if (q.isError) return <EmptyState icon="alert-circle" title="Connector not found" body={`${id} isn't loaded in this server.`} />;
  const c = q.data?.connector;
  return (
    <Stack gap={6}>
      <Breadcrumb items={[{ label: 'Connectors', to: '/connectors' }, { label: c?.name ?? id }]} />
      <div className={css.head}>
        <ConnectorTile id={id} monogram={c?.monogram} size="lg" />
        <Stack gap={2}>
          <Text role="h1">{c?.name ?? id}</Text>
          <Text role="body" tone="muted">{c?.description}</Text>
        </Stack>
        {c && (
          <Inline gap={3} align="center">
            <Chip tone="neutral">{c.category}</Chip>
            {canManage && (
              <Button size="sm" icon="download" loading={busy === 'export'} title="Save it as a file for another node-wire. Configs and secrets aren't included."
                onClick={() => run('export', () => download(`connectors/${encodeURIComponent(id)}/export`))}>Export</Button>
            )}
          </Inline>
        )}
      </div>
      <ErrorNote error={error} />
      <Tabs value={tab} onValueChange={setTab} label="Connector" items={[{ value: 'config', label: 'Configuration' }, { value: 'docs', label: 'Docs' }]}>
        <TabPanel value="config">
          <NoTenant>{q.data && tenant ? <ConfigurationTab id={id} detail={q.data} tenant={tenant} onShowDocs={() => setTab('docs')} /> : <Text role="small" tone="muted">Loading…</Text>}</NoTenant>
        </TabPanel>
        <TabPanel value="docs">
          <Suspense fallback={<Text role="small" tone="muted">Loading docs…</Text>}>
            {q.data && <DocsTab id={id} detail={q.data} tenant={tenant ?? ''} />}
          </Suspense>
        </TabPanel>
      </Tabs>
      <Inline gap={2}><Text role="caption">Connector id</Text><Chip tone="code">{id}</Chip></Inline>
    </Stack>
  );
}
