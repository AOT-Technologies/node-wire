// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Docs tab: README (raw HTML off), tenant note, code sample, and the Actions list with Try it.
import { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { useQuery } from '@tanstack/react-query';
import { Button, Chip, CodeBlock, Disclosure, ErrorView, Inline, NativeSelect, SearchInput, Stack, StatusLine, Text } from '../../ui';
import { get, post } from '../../lib/api';
import { duration } from '../../lib/format';
import { keys, useActionSchema, useConnector } from '../../lib/queries';
import type { ActionSummary, ConnectorDetail, RunActionResult } from '../../lib/types';
import { SchemaForm } from '../shared/SchemaForm';
import { schemaFields, toPayload, type FormValues } from '../shared/schema';
import css from './ConnectorDetailPage.module.css';

export default function DocsTab({ id, detail, tenant }: { id: string; detail: ConnectorDetail; tenant: string }) {
  const readme = useQuery({ queryKey: keys.readme(id), queryFn: () => get<{ markdown: string }>(`connectors/${id}/readme`), staleTime: Infinity });
  const [search, setSearch] = useState('');
  const actions = useConnector(id, search.trim()).data?.actions ?? detail.actions;
  const first = actions.items.find((a) => a.read_only) ?? actions.items[0];
  const sample = first
    ? `curl -X POST http://127.0.0.1:8000/connectors/${id}/${first.name} \\\n  -H 'Content-Type: application/json' \\\n${tenant && tenant !== '__default__' ? `  -H 'X-Tenant-ID: ${tenant}' \\\n` : ''}  -d '{}'`
    : '';
  return (
    <div className={css.docs}>
      <section aria-label="README">
        {readme.data?.markdown
          ? <div className={css.prose}><ReactMarkdown remarkPlugins={[remarkGfm]}>{readme.data.markdown}</ReactMarkdown></div>
          : <Text role="small" tone="muted">{readme.isLoading ? 'Loading README…' : 'This connector has no README.'}</Text>}
      </section>
      <Text role="body" tone="fg2">
        {tenant === '__default__'
          ? 'Multitenancy is off: every call uses the configs from connectors.yaml.'
          : <>Configs belong to one tenant, so tenants never see each other's settings. Every call is scoped to a tenant: send it in the <code>X-Tenant-ID</code> header (here <code>{tenant}</code>) and pick one of its configs by name with <code>config_name</code>, or leave it out to use the tenant's default config.</>}
      </Text>
      {sample && <CodeBlock title="REST call" code={sample} copy />}
      <section aria-labelledby="actions-h" className={css.actionsSection}>
        <Stack gap={4}>
          <Inline justify="between" align="center" gap={3} wrap>
            <Text role="h3" as="h2" id="actions-h">Actions <Text role="caption" as="span">{actions.total}</Text></Text>
            <div className={css.actionSearch}><SearchInput label="Search actions" placeholder="Search actions" size="sm" value={search} onChange={setSearch} /></div>
          </Inline>
          {actions.profile && <Text role="caption">Exposure profile <code>{actions.profile}</code> is active: hidden actions are labelled and still runnable here.</Text>}
          <ul className={css.actions} aria-label="Actions">
            {actions.items.map((a) => <li key={a.name}><ActionRow cid={id} action={a} configs={detail.configs.map((c) => c.name)} /></li>)}
          </ul>
          {actions.total > actions.items.length && <Text role="caption">Showing {actions.items.length} of {actions.total}. Search to find the rest.</Text>}
        </Stack>
      </section>
    </div>
  );
}

function ActionRow({ cid, action, configs }: { cid: string; action: ActionSummary; configs: string[] }) {
  return (
    <Disclosure variant="list" summary={
      <Inline gap={3} align="center" wrap={false}>
        <Text role="code" as="span" strong>{action.name}</Text>
        {action.method && <Chip tone="type">{action.method}</Chip>}
        {action.read_only && <Chip tone="neutral">read-only</Chip>}
        {action.hidden_by && <Chip tone="dashed">hidden by profile {action.hidden_by}</Chip>}
        <Text role="caption" as="span" truncate>{action.summary}</Text>
      </Inline>
    }>
      <ActionBody cid={cid} action={action.name} configs={configs} />
    </Disclosure>
  );
}

function ActionBody({ cid, action, configs }: { cid: string; action: string; configs: string[] }) {
  const schema = useActionSchema(cid, action);
  const [values, setValues] = useState<FormValues>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [config, setConfig] = useState('tenant_default');
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<RunActionResult | null>(null);
  if (!schema.data) return <Text role="small" tone="muted">Loading schema…</Text>;
  const fields = schemaFields(schema.data.input_schema);
  const outputs = schemaFields(schema.data.output_schema);
  async function run() {
    const { payload, errors: errs } = toPayload(fields, values);
    setErrors(errs);
    if (Object.keys(errs).length) return;
    setBusy(true);
    try { setResult(await post<RunActionResult>(`connectors/${cid}/actions/${action}/run`, { input: payload, config })); } finally { setBusy(false); }
  }
  return (
    <Stack gap={5}>
      {schema.data.description && <Text role="small" tone="fg2">{schema.data.description}</Text>}
      <Stack gap={2}>
        <Text role="label" as="h4">Output</Text>
        <Inline gap={2} wrap>{outputs.length ? outputs.map((o) => <Chip key={o.key} tone="code">{o.key}: {o.type}</Chip>) : <Text role="caption">Free-form</Text>}</Inline>
      </Stack>
      <Stack gap={4}>
        <Text role="label" as="h4">Try it</Text>
        <SchemaForm fields={fields} values={values} onChange={setValues} errors={errors} />
        <Inline gap={3} align="end" wrap>
          <NativeSelect label="Config" size="sm" value={config} onChange={setConfig}
            options={[{ value: 'tenant_default', label: 'Tenant default' }, ...configs.map((c) => ({ value: c, label: c }))]} />
          <Button variant="primary" size="sm" icon="play" loading={busy} onClick={run}>Run</Button>
        </Inline>
        {result && (result.error
          ? <ErrorView error={result.error} durationMs={result.duration_ms} input={toPayload(fields, values).payload} />
          : (
            <Stack gap={2}>
              <StatusLine status="ok">Succeeded · {duration(result.duration_ms)} · {result.config_used}</StatusLine>
              <CodeBlock title="Response data" code={JSON.stringify(result.response.data, null, 2)} copy maxLines={30} />
            </Stack>
          ))}
      </Stack>
    </Stack>
  );
}
