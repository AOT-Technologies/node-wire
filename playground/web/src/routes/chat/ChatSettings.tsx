// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Chat settings: model (env-keyed providers + local models) and the connectors this chat may use.
import { useId, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Button, Callout, Chip, Dialog, Field, IconButton, Inline, InlineStatus, LinkButton, RadioGroup, Stack, Switch, Text, TextInput, Tile,
} from '../../ui';
import { del, post } from '../../lib/api';
import { keys } from '../../lib/queries';
import type { Models } from '../../lib/types';
import type { ChatTool } from './chatQueries';
import { connectorsOnLabel, transportLine } from './chatState';
import css from './ChatPage.module.css';

export interface ChatSettingsProps {
  open: boolean;
  onClose: () => void;
  models: Models | undefined;
  model: string | null;
  onModel: (id: string) => void;
  tools: ChatTool[] | undefined;
  tenant: string | null;
  onSwitch: (connectorId: string, on: boolean) => void;
  transport: string | null | undefined;
}

export function ChatSettings({ open, onClose, models, model, onModel, tools, tenant, onSwitch, transport }: ChatSettingsProps) {
  const on = (tools ?? []).filter((t) => t.enabled).length;
  return (
    <Dialog open={open} onClose={onClose} size="lg" title="Chat settings" description="Applies to this chat only."
      footer={
        <Inline gap={4} justify="between">
          <Text role="code" tone="muted" as="span">{`Transport: ${transportLine(transport).replace(/^MCP (via )?/, '')}`}</Text>
          <Button variant="primary" onClick={onClose}>Done</Button>
        </Inline>
      }>
      <Stack gap={8}>
        <Stack gap={4} as="section" aria-label="Model">
          <Text role="h3">Model</Text>
          {models && models.options.length > 0 ? (
            <RadioGroup label="Model" hideLabel value={model ?? ''} onChange={onModel}
              options={models.options.map((o) => ({ value: o.id, label: o.label, description: o.note ?? o.id }))} />
          ) : (
            <Text role="small" tone="fg2">No model yet. Add an API key or a local model.</Text>
          )}
          <MissingKeys models={models} />
          <LocalModels models={models} />
        </Stack>
        <Stack gap={4} as="section" aria-label="Connectors the agent can use">
          <Inline gap={3} justify="between">
            <Text role="h3">Connectors the agent can use</Text>
            <Text role="caption" as="span">{connectorsOnLabel(on)}</Text>
          </Inline>
          {!tools ? <Text role="small" tone="muted">Loading connectors…</Text> : tools.length === 0 ? (
            <Text role="small" tone="fg2">No connectors installed.</Text>
          ) : (
            <ul className={css.settingsList}>
              {tools.map((t) => (
                <li key={t.id} className={css.settingsRow}>
                  <Tile text={t.monogram} size="sm" />
                  <Stack gap={0}>
                    <Text role="small" strong tone={t.set_up ? undefined : 'muted'}>{t.name}</Text>
                    <Text role="caption">{t.set_up ? (t.default_config ? `config: ${t.default_config}` : 'Uses the tenant default config') : `Not set up for ${tenant ?? 'this tenant'}`}</Text>
                  </Stack>
                  {t.set_up ? (
                    <Switch label={t.name} hideLabel checked={t.enabled} onChange={(v) => onSwitch(t.id, v)} />
                  ) : (
                    <LinkButton to="/connectors/$id" params={{ id: t.id }} variant="outline" size="sm">Set up</LinkButton>
                  )}
                </li>
              ))}
            </ul>
          )}
        </Stack>
      </Stack>
    </Dialog>
  );
}

function MissingKeys({ models }: { models: Models | undefined }) {
  const [shown, setShown] = useState<string | null>(null);
  const missing = (models?.providers ?? []).filter((p) => !p.configured);
  if (missing.length === 0) return null;
  return (
    <Stack gap={2}>
      <Text role="label">Other providers</Text>
      <ul className={css.settingsList}>
        {missing.map((p) => (
          <li key={p.provider}>
            <Stack gap={2}>
              <Inline gap={3} justify="between">
                <Text role="small" tone="fg2">{p.label}</Text>
                <Button variant="outline" size="sm" icon="lock" aria-expanded={shown === p.provider}
                  onClick={() => setShown(shown === p.provider ? null : p.provider)}>Add API key</Button>
              </Inline>
              {shown === p.provider && (
                <Callout kind="info">
                  {p.hint ?? <>Set <Text role="code">{p.env}</Text> in the server's environment (.env), then restart the playground.</>}
                  {' '}The playground never asks for or stores keys.
                </Callout>
              )}
            </Stack>
          </li>
        ))}
      </ul>
    </Stack>
  );
}

function LocalModels({ models }: { models: Models | undefined }) {
  const id = useId();
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState('');
  const [endpoint, setEndpoint] = useState('');
  const [found, setFound] = useState<{ models: string[]; error: string | null } | null>(null);
  const discover = useMutation({
    mutationFn: () => post<{ models: string[]; base_url: string | null; error: string | null }>('local-models/discover', { endpoint }),
    onSuccess: (r) => setFound(r),
    onError: (e) => setFound({ models: [], error: (e as Error).message }),
  });
  const save = useMutation({
    mutationFn: () => post('local-models', { name: name.trim(), endpoint: endpoint.trim() }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: keys.models });
      setAdding(false); setName(''); setEndpoint(''); setFound(null);
    },
  });
  const remove = useMutation({
    mutationFn: (lmId: string) => del(`local-models/${lmId}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.models }),
  });
  const local = models?.local_models ?? [];
  return (
    <Stack gap={3}>
      {local.length > 0 && (
        <ul className={css.settingsList} aria-label="Local models">
          {local.map((lm) => (
            <li key={lm.id} className={css.localRow}>
              <Stack gap={0}>
                <Text role="small" strong>{lm.name}</Text>
                <Text role="caption">{lm.endpoint} · {lm.models.length} model{lm.models.length === 1 ? '' : 's'}</Text>
              </Stack>
              <IconButton icon="trash" label={`Remove ${lm.name}`} size="sm" onClick={() => remove.mutate(lm.id)} />
            </li>
          ))}
        </ul>
      )}
      {!adding ? (
        <span><Button variant="text" size="sm" icon="plus" onClick={() => setAdding(true)}>Add local model</Button></span>
      ) : (
        <Stack gap={3} as="section" aria-label="Add local model">
          <div className={css.localForm}>
            <Field label="Name" htmlFor={`${id}-n`}>
              <TextInput id={`${id}-n`} value={name} onChange={(e) => setName(e.target.value)} placeholder="Llama 3 (local)" />
            </Field>
            <Field label="Endpoint URL" htmlFor={`${id}-u`} hint="An Ollama server, e.g. http://localhost:11434">
              <TextInput id={`${id}-u`} mono value={endpoint} onChange={(e) => { setEndpoint(e.target.value); setFound(null); }} placeholder="http://localhost:11434" />
            </Field>
          </div>
          {found && (found.error ? <InlineStatus kind="error">{found.error}</InlineStatus> : (
            <Stack gap={2}>
              <Text role="caption">Found {found.models.length} model{found.models.length === 1 ? '' : 's'}</Text>
              <Inline gap={2}>{found.models.map((m) => <Chip key={m} tone="code">{m}</Chip>)}</Inline>
            </Stack>
          ))}
          {save.error && <InlineStatus kind="error">{(save.error as Error).message}</InlineStatus>}
          <Inline gap={2}>
            <Button size="sm" icon="search" loading={discover.isPending} disabled={!endpoint.trim()} onClick={() => discover.mutate()}>Discover models</Button>
            <Button size="sm" variant="primary" loading={save.isPending} disabled={!name.trim() || !endpoint.trim() || !!found?.error}
              onClick={() => save.mutate()}>Save</Button>
            <Button size="sm" variant="text" onClick={() => { setAdding(false); setFound(null); }}>Cancel</Button>
          </Inline>
        </Stack>
      )}
    </Stack>
  );
}
