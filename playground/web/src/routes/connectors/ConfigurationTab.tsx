// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Configuration tab: the tenant's configs, a form per config, Test connection, Ready.
import { useEffect, useId, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { AlertDialog, Button, Callout, Card, EmptyState, ErrorView, Field, Inline, InlineStatus, LinkButton, OptionButton, SecretInput, Stack, StatusDot, Text, TextInput } from '../../ui';
import { ApiError, del, post, put } from '../../lib/api';
import { useCanManageSettings } from '../../lib/auth';
import { ago } from '../../lib/format';
import type { ConfigEntry, ConfigTest, ConnectorDetail } from '../../lib/types';
import css from './ConnectorDetailPage.module.css';

const NEW = '__new__';
const CONFIG_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

function TestBadge({ c }: { c: ConfigEntry }) {
  if (c.ready) return <Inline gap={2} align="center" wrap={false}><StatusDot status="ok" /><Text role="caption" tone="fg2" as="span">Ready</Text></Inline>;
  if (c.test && !c.test.passed) return <Inline gap={2} align="center" wrap={false}><StatusDot status="fail" /><Text role="caption" tone="fg2" as="span">Test failed</Text></Inline>;
  return <Inline gap={2} align="center" wrap={false}><StatusDot status="idle" /><Text role="caption" tone="fg2" as="span">Not tested</Text></Inline>;
}

export function ConfigurationTab({ id, detail: given, tenant, onShowDocs }: { id: string; detail: ConnectorDetail; tenant: string; onShowDocs?: () => void }) {
  const qc = useQueryClient();
  // Configs and secrets are shared settings: only an admin changes them on a deployed playground.
  const canManage = useCanManageSettings();
  const detail = canManage ? given : { ...given, editable: false };
  const adminOnly = given.editable && !canManage;
  const configs = detail.configs;
  const [selected, setSelected] = useState<string>(() => configs.find((c) => c.default)?.name ?? configs[0]?.name ?? NEW);
  useEffect(() => {
    if (selected !== NEW && !configs.some((c) => c.name === selected)) setSelected(configs[0]?.name ?? NEW);
  }, [configs, selected]);
  const current = configs.find((c) => c.name === selected) ?? null;
  const [creatingFirst, setCreatingFirst] = useState(false);
  const refresh = () => Promise.all([
    qc.invalidateQueries({ queryKey: ['connector', id] }),
    qc.invalidateQueries({ queryKey: ['connectors'] }),
    qc.invalidateQueries({ queryKey: ['tenants'] }),
  ]);
  if (!configs.length && selected !== NEW) setSelected(NEW);
  if (!configs.length && detail.editable && !creatingFirst) {
    return (
      <div className={css.emptyWrap}>
        <EmptyState size="lg" title={`No configs for ${tenant} yet`}
          body={`A config holds the URL and credentials ${detail.connector.name} needs. Create one, test it, and the connector is ready to use in Chat and circuits.`}
          action={(
            <Stack gap={2} align="center">
              <Button variant="primary" onClick={() => setCreatingFirst(true)}>Create first config</Button>
              {onShowDocs && <Button variant="text" onClick={onShowDocs}>What do I need before I start?</Button>}
            </Stack>
          )} />
      </div>
    );
  }
  return (
    <div className={css.split}>
      <div className={css.configCol}>
        <Text role="label" as="h2">Configs</Text>
        {configs.length === 0 && <Text role="small" tone="muted">No configs for {tenant} yet.</Text>}
        <ul className={css.configList} aria-label="Configs">
          {configs.map((c) => (
            <li key={c.name}>
              <OptionButton selected={c.name === selected} onClick={() => setSelected(c.name)}>
                <span className={css.grow}><Inline gap={2} align="center"><Text role="code" as="span" strong>{c.name}</Text>{c.default && <Text role="caption" as="span">default</Text>}</Inline></span>
                <TestBadge c={c} />
              </OptionButton>
            </li>
          ))}
        </ul>
        {detail.editable && configs.length > 0 && <OptionButton variant="add" icon="plus" onClick={() => setSelected(NEW)}>New config</OptionButton>}
        <Text role="caption">Ready means the last connection test passed. Configs belong to {tenant} only.</Text>
      </div>
      <Stack gap={4}>
        {current?.ready && (
          <Callout kind="ready" action={<Inline gap={2}><LinkButton to="/chat" variant="primary" size="sm">Ask in chat</LinkButton><LinkButton to="/circuits" variant="outline" size="sm">Use in a circuit</LinkButton></Inline>}>
            <code>{current.name}</code> is ready. Try it now:
          </Callout>
        )}
        {!detail.editable && (
          <Callout kind="info" title="Read-only here">
            {adminOnly
              ? 'Only an admin can add or change connector configs and secrets.'
              : tenant === '__default__'
              ? 'With multitenancy off, configs come from config/connectors.yaml and the server environment. Edit them there, then restart.'
              : 'This tenant\'s configs can\'t be edited from the playground.'}
          </Callout>
        )}
        {selected === NEW && !detail.editable ? (
          <EmptyState icon="settings" title="No config" body={adminOnly ? `Ask an admin to set up a config for ${tenant}.` : 'Add this connector to config/connectors.yaml to configure it.'} />
        ) : (
          <ConfigForm key={selected} id={id} detail={detail} config={selected === NEW ? null : current} tenant={tenant}
            // Select a saved config only once the refetched list has it: selecting it first lets the
            // effect above see a list without it and fall back to the first config.
            onSaved={async (name) => { await refresh(); setSelected(name); }} onDeleted={() => { setSelected(NEW); void refresh(); }}
            onCancel={selected === NEW ? () => {
              if (configs.length) setSelected(configs.find((c) => c.default)?.name ?? configs[0].name);
              else setCreatingFirst(false);
            } : undefined} />
        )}
      </Stack>
    </div>
  );
}

function ConfigForm({ id, detail, config, tenant, onSaved, onDeleted, onCancel }: {
  id: string; detail: ConnectorDetail; config: ConfigEntry | null; tenant: string;
  onSaved: (name: string) => void; onDeleted: () => void; onCancel?: () => void;
}) {
  const base = useId();
  const fields = detail.config_fields;
  const docCfg = { ...(config?.doc.config ?? {}), ...(config?.doc.base_url ? { base_url: config.doc.base_url } : {}) };
  const [name, setName] = useState(config?.name ?? (detail.configs.length ? '' : 'default'));
  const [settings, setSettings] = useState<Record<string, string>>(() =>
    Object.fromEntries(fields.settings.map((s) => [s.key, String(docCfg[s.key] ?? (config ? '' : s.default ?? ''))])));
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<'save' | 'test' | 'delete' | null>(null);
  const [message, setMessage] = useState<{ kind: 'ok' | 'error' | 'info'; text: string } | null>(null);
  const [test, setTest] = useState<ConfigTest | null>(config?.test ?? null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const renaming = !!config && name !== config.name;
  const editable = detail.editable;

  async function save() {
    if (!CONFIG_NAME.test(name)) { setMessage({ kind: 'error', text: 'Config name: letters, digits, - _ . (no spaces).' }); return; }
    const needSecrets = !config || renaming;
    const missing = fields.secrets.filter((s) => s.required && needSecrets && !secrets[s.key]?.trim()).map((s) => s.label);
    if (missing.length) { setMessage({ kind: 'error', text: `${renaming ? 'Renaming re-saves the secrets: enter' : 'Enter'} ${missing.join(', ')}.` }); return; }
    // "One of" secrets (e.g. Google Drive token or service-account key): a new config needs at least one.
    const group = fields.secrets.filter((s) => s.one_of.length);
    if (needSecrets && group.length && !group.some((s) => secrets[s.key]?.trim())) {
      setMessage({ kind: 'error', text: `Enter at least one of ${group.map((s) => s.label).join(' or ')}.` }); return;
    }
    setBusy('save'); setMessage(null);
    const body: Record<string, unknown> = {
      name,
      default: config ? config.default : detail.configs.length === 0,
      config: Object.fromEntries(Object.entries(settings).filter(([, v]) => v !== '').map(([k, v]) => [k, /^\d+$/.test(v) ? Number(v) : v])),
      auth: config?.doc.auth ?? fields.auth_template,
    };
    // Named extra schemes (e.g. fineract's basicAuth + tenantid): without them a multi-scheme
    // connector's config has no credentials at all.
    // An empty stored block (saved before schemes were carried) falls back to the template.
    const stored = config?.doc.auth_schemes;
    const schemes = stored && Object.keys(stored).length ? stored : fields.auth_schemes_template;
    if (schemes && Object.keys(schemes).length) body.auth_schemes = schemes;
    const filled = Object.fromEntries(Object.entries(secrets).filter(([, v]) => v.trim()));
    if (Object.keys(filled).length || !config) body.secrets = filled;
    try {
      if (config && !renaming) {
        await put(`/v1/connectors/${id}/configs/${encodeURIComponent(config.name)}`, body);
      } else {
        await post(`/v1/connectors/${id}/configs`, body);
        if (renaming && config) {
          if (config.default) await put(`/v1/connectors/${id}/configs/${encodeURIComponent(name)}/default`);
          await del(`/v1/connectors/${id}/configs/${encodeURIComponent(config.name)}`);
          await post('circuits/rename-config', { connector_id: id, from: config.name, to: name });
        }
      }
      setSecrets({});
      setMessage({ kind: 'ok', text: 'Saved. Test the connection to mark it ready.' });
      onSaved(name);
    } catch (e) {
      setMessage({ kind: 'error', text: e instanceof ApiError ? e.message : String(e) });
    } finally { setBusy(null); }
  }

  async function runTest() {
    if (!config) return;
    setBusy('test'); setMessage(null);
    try {
      const r = await post<ConfigTest>(`connectors/${id}/test`, { config: config.name });
      setTest(r);
      onSaved(config.name);
    } catch (e) {
      setMessage({ kind: 'error', text: e instanceof ApiError ? e.message : String(e) });
    } finally { setBusy(null); }
  }

  async function remove() {
    if (!config) return;
    setBusy('delete');
    try {
      const other = detail.configs.find((c) => c.name !== config.name);
      await del(`/v1/connectors/${id}/configs/${encodeURIComponent(config.name)}${config.default && other ? `?new_default=${encodeURIComponent(other.name)}` : ''}`);
      setConfirmDelete(false);
      onDeleted();
    } catch (e) {
      setMessage({ kind: 'error', text: e instanceof ApiError ? e.message : String(e) });
    } finally { setBusy(null); }
  }

  return (
    <Card padding="lg" as="section" aria-label={config ? `Config ${config.name}` : 'New config'}>
      <Stack gap={5}>
        {!config && <Text role="h3" as="h3">New config for {tenant}</Text>}
        <Field label="Config name" htmlFor={`${base}-name`} hint="Chat and circuit steps pick a config by this name. Renaming it updates them.">
          <TextInput id={`${base}-name`} mono value={name} disabled={!editable} onChange={(e) => setName(e.target.value)} />
        </Field>
        {fields.settings.map((s) => (
          <Field key={s.key} label={s.label} htmlFor={`${base}-${s.key}`} required={s.required} optional={!s.required}>
            <TextInput id={`${base}-${s.key}`} mono disabled={!editable} value={settings[s.key] ?? ''}
              placeholder={s.key === 'base_url' ? 'https://' : undefined}
              onChange={(e) => setSettings({ ...settings, [s.key]: e.target.value })} />
          </Field>
        ))}
        {fields.secrets.map((s) => (
          <Field key={s.key} label={s.label} htmlFor={`${base}-${s.key}`} required={s.required} optional={!s.required && !s.one_of.length}
            hint={(s.one_of.length ? `Fill in this or ${s.one_of.map((k) => fields.secrets.find((o) => o.key === k)?.label ?? k).join(', ')} (at least one is needed). ` : '') + (config && !renaming ? 'Stored as a secret and never shown again. Leave empty to keep the saved value.' : 'Stored as a secret and never shown again after saving.')}>
            <SecretInput id={`${base}-${s.key}`} disabled={!editable} value={secrets[s.key] ?? ''}
              placeholder={config && !renaming ? '•••••••• (saved)' : s.key}
              onChange={(e) => setSecrets({ ...secrets, [s.key]: e.target.value })} />
          </Field>
        ))}
        {!fields.settings.length && !fields.secrets.length && <Text role="small" tone="muted">This connector needs no settings or secrets.</Text>}
        {message && <InlineStatus kind={message.kind}>{message.text}</InlineStatus>}
        {test && (test.passed
          ? <Callout kind="ready" title={test.live ? 'Connection works' : 'Configuration valid'}>{test.message} · tested {ago(test.tested_at)}</Callout>
          : test.error
            ? <ErrorView error={test.error} titleAs="h4" />
            : <Callout kind="error" title={`Test failed at: ${({ complete: 'config complete', build: 'connector builds', probe: 'live check' } as Record<string, string>)[test.stage] ?? test.stage}`}>{test.error_code ? <><code>{test.error_code}</code> · </> : null}{test.message}</Callout>)}
        {editable && (
          <Inline justify="between" align="center" wrap gap={3}>
            <Inline gap={3}>
              <Button variant="primary" loading={busy === 'save'} disabled={!!busy} onClick={save}>Save</Button>
              {config && <Button variant="outline" loading={busy === 'test'} disabled={!!busy || renaming} onClick={runTest}>Test connection</Button>}
              {onCancel && <Button variant="text" disabled={!!busy} onClick={onCancel}>Cancel</Button>}
            </Inline>
            {config && <Button variant="text" icon="trash" disabled={!!busy} onClick={() => setConfirmDelete(true)}>Delete config</Button>}
          </Inline>
        )}
      </Stack>
      {config && (
        <AlertDialog open={confirmDelete} onClose={() => setConfirmDelete(false)} title={`Delete ${config.name}?`}
          body={`The config and its secrets are removed for ${tenant}. Circuit steps pinned to it will show "config missing".`}
          confirmLabel="Delete config" busy={busy === 'delete'} onConfirm={remove} />
      )}
    </Card>
  );
}
