// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Chat models: pick a model from a connection, and manage connections (add, refresh, replace the
// key, remove). Connections are kept by the playground with their API key encrypted; .env
// provider keys are not used. The key is sent once when saved and never comes back.
import { useId, useMemo, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import {
  Button, Chip, Field, IconButton, Inline, InlineStatus, RadioGroup, SearchInput, SecretInput, Select, Stack, Text, TextInput,
} from '../../ui';
import { del, post } from '../../lib/api';
import { keys } from '../../lib/queries';
import type { ModelConnection, ModelKind, Models } from '../../lib/types';
import css from './ChatPage.module.css';

const SHOWN = 60;
type Found = { models: string[]; base_url: string | null; error: string | null };

/** The connection id inside a chat model id (`local/<id>/<model>`). */
export function connectionOf(id: string | null | undefined): string | null {
  if (!id?.startsWith('local/')) return null;
  return id.split('/')[1] || null;
}

export const kindLabel = (models: Models | undefined, kind: string) => models?.kinds.find((k) => k.kind === kind)?.label ?? kind;

export function ModelPicker({ models, model, onModel }: { models: Models | undefined; model: string | null; onModel: (id: string) => void }) {
  const conns = models?.local_models ?? [];
  const [picked, setPicked] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const current = connectionOf(model);
  const connId = picked ?? (conns.some((c) => c.id === current) ? current : conns[0]?.id) ?? null;
  const conn = conns.find((c) => c.id === connId);
  if (!conn) return <Text role="small" tone="fg2">No model yet. Add one with your provider's API key, or a local Ollama.</Text>;

  const prefix = `local/${conn.id}/`;
  const q = search.trim().toLowerCase();
  const matches = q ? conn.models.filter((m) => m.toLowerCase().includes(q)) : conn.models;
  const shown = matches.slice(0, SHOWN);
  const selected = model?.startsWith(prefix) ? model.slice(prefix.length) : '';
  if (selected && !shown.includes(selected)) shown.unshift(selected);
  const typed = search.trim();
  const canUseTyped = typed && !conn.models.includes(typed);

  return (
    <Stack gap={3}>
      <div className={css.modelSource}>
        <Select label="Connection" value={conn.id} onValueChange={(v) => { setPicked(v); setSearch(''); }}
          items={conns.map((c) => ({ value: c.id, label: c.name, hint: kindLabel(models, c.kind) }))} />
        <SearchInput label={`Search ${conn.name} models`} placeholder="Search or type a model id" value={search} onChange={setSearch} />
      </div>
      {canUseTyped && (
        <span><Button size="sm" variant="outline" onClick={() => { onModel(`${prefix}${typed}`); setSearch(''); }}>Use {typed}</Button></span>
      )}
      {shown.length > 0 ? (
        <div className={css.modelList}>
          <RadioGroup label={`${conn.name} models`} hideLabel value={selected} onChange={(m) => onModel(`${prefix}${m}`)}
            options={shown.map((m) => ({ value: m, label: m }))} />
        </div>
      ) : (
        <Text role="small" tone="muted">{q ? 'No model matches. Use the typed id instead.' : 'This connection listed no models.'}</Text>
      )}
      {matches.length > SHOWN && <Text role="caption">Showing {SHOWN} of {matches.length}. Search to narrow the list.</Text>}
    </Stack>
  );
}

/** The connections list (refresh, replace key, remove) and the Add model form. */
export function ModelConnections({ models }: { models: Models | undefined }) {
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const conns = models?.local_models ?? [];
  const done = () => qc.invalidateQueries({ queryKey: keys.models });
  return (
    <Stack gap={3}>
      {conns.length > 0 && (
        <Stack gap={2}>
          <Text role="label">Model connections</Text>
          <ul className={css.settingsList} aria-label="Model connections">
            {conns.map((c) => <ConnectionRow key={c.id} c={c} models={models} onChanged={done} />)}
          </ul>
        </Stack>
      )}
      {!adding ? (
        <span><Button variant="outline" size="sm" icon="plus" onClick={() => setAdding(true)}>Add model</Button></span>
      ) : (
        <AddModel kinds={models?.kinds ?? []} names={conns.map((c) => c.name)} onDone={() => { setAdding(false); done(); }} onCancel={() => setAdding(false)} />
      )}
    </Stack>
  );
}

function ConnectionRow({ c, models, onChanged }: { c: ModelConnection; models: Models | undefined; onChanged: () => void }) {
  const id = useId();
  const [keyOpen, setKeyOpen] = useState(false);
  const [key, setKey] = useState('');
  const refresh = useMutation({
    mutationFn: (apiKey?: string) => post<ModelConnection>(`local-models/${c.id}/refresh`, apiKey ? { api_key: apiKey } : {}),
    onSuccess: () => { setKeyOpen(false); setKey(''); onChanged(); },
  });
  const remove = useMutation({ mutationFn: () => del(`local-models/${c.id}`), onSuccess: onChanged });
  const kind = models?.kinds.find((k) => k.kind === c.kind);
  return (
    <li>
      <Stack gap={2}>
        <div className={css.localRow}>
          <Stack gap={0}>
            <Text role="small" strong>{c.name}</Text>
            <Text role="caption">
              {kindLabel(models, c.kind)} · {c.models.length} model{c.models.length === 1 ? '' : 's'}
              {kind?.needs_key ? (c.has_key ? ' · key saved' : ' · no key') : ''} · {c.endpoint}
            </Text>
          </Stack>
          <Inline gap={1} wrap={false}>
            <IconButton icon="refresh" label={`Refresh ${c.name} models`} size="sm" onClick={() => refresh.mutate(undefined)} />
            {kind?.needs_key && <IconButton icon="lock" label={`Replace ${c.name} API key`} size="sm" pressed={keyOpen} onClick={() => setKeyOpen(!keyOpen)} />}
            <IconButton icon="trash" label={`Remove ${c.name}`} size="sm" onClick={() => remove.mutate()} />
          </Inline>
        </div>
        {keyOpen && (
          <Inline gap={2} align="end">
            <Field label="New API key" htmlFor={`${id}-k`}>
              <SecretInput id={`${id}-k`} value={key} onChange={(e) => setKey(e.target.value)} autoComplete="off" />
            </Field>
            <Button size="sm" variant="primary" loading={refresh.isPending} disabled={!key.trim()} onClick={() => refresh.mutate(key)}>Save key</Button>
          </Inline>
        )}
        {refresh.error && <InlineStatus kind="error">{(refresh.error as Error).message}</InlineStatus>}
      </Stack>
    </li>
  );
}

function AddModel({ kinds, names, onDone, onCancel }: { kinds: ModelKind[]; names: string[]; onDone: () => void; onCancel: () => void }) {
  const id = useId();
  const [kindId, setKindId] = useState(kinds[0]?.kind ?? 'groq');
  const kind = kinds.find((k) => k.kind === kindId);
  const [name, setName] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [endpoint, setEndpoint] = useState('');
  const [found, setFound] = useState<Found | null>(null);
  const suggestedName = useMemo(() => {
    const base = kind?.label.split(' ')[0] ?? 'Model';
    let n = base; let i = 2;
    while (names.includes(n)) n = `${base} ${i++}`;
    return n;
  }, [kind, names]);
  const body = () => ({ kind: kindId, name: (name.trim() || suggestedName), endpoint: endpoint.trim() || kind?.endpoint || '', api_key: apiKey });
  const discover = useMutation({
    mutationFn: () => post<Found>('local-models/discover', body()),
    onSuccess: setFound,
    onError: (e) => setFound({ models: [], base_url: null, error: (e as Error).message }),
  });
  const save = useMutation({ mutationFn: () => post<ModelConnection>('local-models', body()), onSuccess: onDone });
  const reset = () => setFound(null);
  const ready = !kind?.needs_key || apiKey.trim().length > 0;
  return (
    <Stack gap={3} as="section" aria-label="Add model">
      <div className={css.localForm}>
        <Select label="Provider" value={kindId} onValueChange={(v) => { setKindId(v); setEndpoint(''); reset(); }}
          items={kinds.map((k) => ({ value: k.kind, label: k.label }))} />
        <Field label="Name" htmlFor={`${id}-n`} hint="Shown in the model picker.">
          <TextInput id={`${id}-n`} value={name} placeholder={suggestedName} onChange={(e) => setName(e.target.value)} />
        </Field>
      </div>
      {kind?.needs_key && (
        <Field label="API key" htmlFor={`${id}-k`} hint="Encrypted and kept by the playground on this machine. It is never shown again.">
          <SecretInput id={`${id}-k`} value={apiKey} autoComplete="off" onChange={(e) => { setApiKey(e.target.value); reset(); }} />
        </Field>
      )}
      {kind?.editable && (
        <Field label="Endpoint URL" htmlFor={`${id}-u`} hint={kind.kind === 'ollama' ? 'Your Ollama server.' : 'Change it only for an OpenAI-compatible gateway (public hosts only).'}>
          <TextInput id={`${id}-u`} mono value={endpoint} placeholder={kind.endpoint} onChange={(e) => { setEndpoint(e.target.value); reset(); }} />
        </Field>
      )}
      {found && (found.error ? <InlineStatus kind="error">{found.error}</InlineStatus> : (
        <Stack gap={2}>
          <Text role="caption">Found {found.models.length} model{found.models.length === 1 ? '' : 's'}</Text>
          <Inline gap={2}>
            {found.models.slice(0, 12).map((m) => <Chip key={m} tone="code">{m}</Chip>)}
            {found.models.length > 12 && <Text role="caption" as="span">and {found.models.length - 12} more</Text>}
          </Inline>
        </Stack>
      ))}
      {save.error && <InlineStatus kind="error">{(save.error as Error).message}</InlineStatus>}
      <Inline gap={2}>
        <Button size="sm" icon="search" loading={discover.isPending} disabled={!ready} onClick={() => discover.mutate()}>Discover models</Button>
        <Button size="sm" variant="primary" loading={save.isPending} disabled={!ready || !!found?.error} onClick={() => save.mutate()}>Save</Button>
        <Button size="sm" variant="text" onClick={onCancel}>Cancel</Button>
      </Inline>
    </Stack>
  );
}
