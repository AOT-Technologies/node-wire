// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// AI models: the one shared state for providers and models across every agent (Chat, circuit LLM
// steps, Build with AI). Server state is the `GET /models` query (keys.models): every picker and
// the AI models dialog read it, and every provider change writes it back, so a model turned on in
// the dialog shows up in an open picker straight away. The dialog's open/start state is a small
// zustand store, so any picker's "Add a model or provider…" opens the same dialog in the header.
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { create } from 'zustand';
import { del, patch, post } from './api';
import { keys, useModels } from './queries';
import type { CliConnection, ModelConnection, ModelKind, Models } from './types';

/* ------------------------------------ ids ------------------------------------ */

/** Which models a picker lists. Chat needs tool calling through a provider; Build with AI runs on Claude Code. */
export type PickerKinds = 'all' | 'claude' | 'connections';

/** `claude/sonnet` for a bare `sonnet` saved before model ids. */
export function normalizeModelId(id: string | null | undefined): string {
  if (!id) return '';
  return ['opus', 'sonnet', 'haiku'].includes(id) ? `claude/${id}` : id;
}

/** `{ provider, model }` for `local/<provider>/<model>`. */
export function splitLocal(id: string | null | undefined): { provider: string; model: string } | null {
  if (!id?.startsWith('local/')) return null;
  const [, provider, ...rest] = id.split('/');
  const model = rest.join('/');
  return provider && model ? { provider, model } : null;
}

export const localId = (provider: string, model: string) => `local/${provider}/${model}`;

/** What a circuit LLM step runs on when nothing was picked. */
export const DEFAULT_LLM_MODEL = 'claude/sonnet';

/** A short name without the shared state: `Claude Sonnet`, or the provider's model id. */
export function modelShortName(raw: string | null | undefined): string {
  const id = normalizeModelId(raw) || DEFAULT_LLM_MODEL;
  if (id.startsWith('claude/')) return claudeLabel(id.slice(7));
  return splitLocal(id)?.model ?? id;
}

/* ---------------------------------- providers -------------------------------- */

interface Meta { mono: string; hint: string; keyPh?: string; modelsHelp?: string; found?: boolean }
const META: Record<string, Meta> = {
  anthropic: { mono: 'An', hint: 'Claude models · API key', keyPh: 'sk-ant-…' },
  openai: { mono: 'OA', hint: 'OpenAI or a compatible gateway · API key', keyPh: 'sk-…' },
  groq: { mono: 'Gq', hint: 'API key', keyPh: 'gsk_…' },
  openrouter: { mono: 'OR', hint: 'One key for many vendors', keyPh: 'sk-or-…' },
  nvidia: { mono: 'NV', hint: 'NVIDIA API catalog · API key', keyPh: 'nvapi-…' },
  ollama: {
    mono: 'Ol', hint: 'Local models on your server · no key', found: true,
    modelsHelp: 'These are the models pulled on that server. Pull more with ollama pull, then test again.',
  },
};
export const KIND_ORDER = ['anthropic', 'openai', 'groq', 'openrouter', 'nvidia', 'ollama'];

export function kindMeta(kind: string): Meta {
  return META[kind] ?? { mono: kind.slice(0, 2).replace(/^./, (c) => c.toUpperCase()), hint: '' };
}

export const kindLabel = (models: Models | undefined, kind: string) =>
  models?.kinds.find((k) => k.kind === kind)?.label ?? kind;

/** The kinds in the order the "Add a provider" grid shows them. */
export function orderedKinds(kinds: ModelKind[]): ModelKind[] {
  const rank = (k: string) => { const i = KIND_ORDER.indexOf(k); return i < 0 ? KIND_ORDER.length : i; };
  return [...kinds].sort((a, b) => rank(a.kind) - rank(b.kind));
}

export interface CredentialField {
  key: 'api_key' | 'endpoint';
  label: string;
  secret?: boolean;
  optional?: boolean;
  url?: boolean;
  placeholder?: string;
  initial?: string;
  help?: string;
}

/** What a provider type asks for. */
export function credentialFields(kind: ModelKind): CredentialField[] {
  const out: CredentialField[] = [];
  if (kind.needs_key) out.push({ key: 'api_key', label: 'API key', secret: true, placeholder: kindMeta(kind.kind).keyPh });
  if (kind.kind === 'ollama') {
    out.push({ key: 'endpoint', label: 'Server URL', url: true, initial: kind.endpoint, help: 'Must be reachable from the playground server.' });
  } else if (kind.editable) {
    out.push({ key: 'endpoint', label: 'Base URL', optional: true, url: true, placeholder: kind.endpoint, help: 'Only if you go through a proxy or gateway (public hosts only).' });
  }
  return out;
}

/** Validation the dialog runs before it asks the server to test the credentials. */
export function fieldError(f: CredentialField, value: string, keeping: boolean): string | null {
  const v = value.trim();
  if (!v && !f.optional && !keeping) return `${f.label} is required.`;
  if (v && f.url && !/^https?:\/\/\S+$/.test(v)) return 'Enter a full URL starting with http:// or https://.';
  return null;
}

export const PROVIDER_NAME = /^[a-z0-9][a-z0-9_-]{0,39}$/;

/** `groq`, or `groq-2` when `groq` is taken. */
export function suggestName(kind: string, taken: string[]): string {
  if (!taken.includes(kind)) return kind;
  let n = 2;
  while (taken.includes(`${kind}-${n}`)) n += 1;
  return `${kind}-${n}`;
}

/** Group title in pickers: `Groq` for a provider named after its type, else `groq-team · Groq`. */
export function providerTitle(models: Models | undefined, p: ModelConnection): string {
  const label = kindLabel(models, p.kind);
  return p.id === p.kind ? label : `${p.id} · ${label}`;
}

/** Every model a provider's detail lists: the catalog, then the ids added by hand; turned-on first when long. */
export function providerModelList(p: ModelConnection): { id: string; on: boolean; custom: boolean }[] {
  return modelSwitchList(p.catalog, p.models);
}

/** Claude Code's connection, when the server reports one. */
export const claudeCli = (models: Models | undefined): CliConnection | undefined => models?.cli?.find((c) => c.id === 'claude');

const CLAUDE_LABELS: Record<string, string> = { opus: 'Claude Opus', sonnet: 'Claude Sonnet', haiku: 'Claude Haiku' };
/** `Claude Sonnet` for `sonnet`; a full model id stays as it is. */
export const claudeLabel = (model: string) => CLAUDE_LABELS[model] ?? model;

/** The catalog then the ids added by hand, each with whether it's turned on. */
export function modelSwitchList(catalog: string[], on: string[]): { id: string; on: boolean; custom: boolean }[] {
  const custom = on.filter((m) => !catalog.includes(m));
  return [...catalog, ...custom].map((id) => ({ id, on: on.includes(id), custom: !catalog.includes(id) }));
}

/** Turn one model on or off, keeping the catalog's order, then the ids added by hand. */
export function flipModel(catalog: string[], on: string[], model: string, value: boolean): string[] {
  const set = new Set(value ? [...on, model] : on.filter((x) => x !== model));
  return [...catalog.filter((x) => set.has(x)), ...[...set].filter((x) => !catalog.includes(x))];
}

/** The header dot: a provider (or installed Claude Code) failed its last test, or has nothing turned on. */
export function needsAttention(models: Models | undefined): boolean {
  const cli = claudeCli(models);
  if (cli?.installed && (cli.status === 'fail' || cli.models.length === 0)) return true;
  return (models?.local_models ?? []).some((p) => p.status === 'fail' || p.models.length === 0);
}

/* ----------------------------------- pickers --------------------------------- */

export interface PickerGroup { title: string; items: { id: string; name: string }[]; emptyText: string; note?: string }

export function pickerGroups(models: Models | undefined, kinds: PickerKinds, hideProvider?: string): PickerGroup[] {
  const groups: PickerGroup[] = [];
  if (kinds !== 'connections') {
    groups.push({
      title: 'Claude Code',
      items: (models?.claude ?? []).map((c) => ({ id: c.id, name: c.label })),
      emptyText: 'No Claude models turned on in Claude Code.',
      note: models && !models.claude_available ? 'Not installed on the server' : claudeCli(models)?.status === 'fail' ? 'Last test failed' : undefined,
    });
  }
  const provs = (models?.local_models ?? []).filter((p) => p.id !== hideProvider && (kinds !== 'claude' || p.kind === 'anthropic'));
  for (const p of provs) {
    groups.push({
      title: providerTitle(models, p),
      items: p.models.map((m) => ({ id: localId(p.id, m), name: m })),
      emptyText: 'No models turned on for this provider.',
    });
  }
  if (!provs.length && kinds !== 'claude') groups.push({ title: 'Providers', items: [], emptyText: 'No providers yet.' });
  return groups;
}

export interface ModelDescription { name: string; sub: string; kind: string }

export function describeModel(models: Models | undefined, raw: string | null | undefined, defaultLabel?: string): ModelDescription {
  const id = normalizeModelId(raw);
  if (!id) {
    return defaultLabel
      ? { name: `Use default (${describeModel(models, defaultLabel).name})`, sub: defaultLabel, kind: 'DEFAULT' }
      : { name: 'Choose a model', sub: 'Nothing picked yet', kind: 'MODEL' };
  }
  if (id.startsWith('claude/')) return { name: claudeLabel(id.slice(7)), sub: id, kind: 'CLAUDE CODE' };
  const local = splitLocal(id);
  if (local) {
    const p = models?.local_models.find((x) => x.id === local.provider);
    return { name: local.model, sub: id, kind: p ? kindLabel(models, p.kind).split(' ')[0].toUpperCase() : 'PROVIDER' };
  }
  return { name: id, sub: id, kind: 'MODEL' };
}

/** Why the picked model can't run (provider removed, model turned off, Claude Code missing), or null. */
export function modelProblem(models: Models | undefined, raw: string | null | undefined, kinds: PickerKinds = 'all'): string | null {
  const id = normalizeModelId(raw);
  if (!id || !models) return null;
  if (id.startsWith('claude/')) {
    if (kinds === 'connections') return 'Chat needs a model from a provider. Pick one, or add a provider in AI models.';
    if (!models.claude_available) return 'Claude Code isn’t installed on the server, so this model can’t run. Pick one from a provider.';
    const cli = claudeCli(models);
    const m = id.slice(7);
    if (cli && !cli.models.includes(m)) return `${claudeLabel(m)} is turned off in Claude Code. Pick another model or turn it back on.`;
    return null;
  }
  const local = splitLocal(id);
  if (!local) return 'Pick a model turned on in AI models.';
  const p = models.local_models.find((x) => x.id === local.provider);
  if (!p) return `The provider ${local.provider} was removed. Pick another model.`;
  if (kinds === 'claude' && p.kind !== 'anthropic') return 'Only Claude models can run this agent: Claude Code, or an Anthropic provider.';
  if (!p.models.includes(local.model)) return `${local.model} is turned off in ${local.provider}. Pick another model or turn it back on.`;
  return null;
}

/* ------------------------------------ state ---------------------------------- */

/** Where the AI models dialog opens: the list, the type grid, `claude` (Claude Code), or a type's credentials form. */
export type DialogStart = '' | 'choose' | string;

interface DialogState {
  open: boolean;
  start: DialogStart;
  /** Bumped on every open, so a re-open with the same start resets the dialog's navigation. */
  nonce: number;
  openDialog: (start?: DialogStart) => void;
  close: () => void;
}

export const useAiModelsDialog = create<DialogState>()((set, getState) => ({
  open: false,
  start: '',
  nonce: 0,
  openDialog: (start = '') => set({ open: true, start, nonce: getState().nonce + 1 }),
  close: () => set({ open: false }),
}));

export const openAiModels = (start?: DialogStart) => useAiModelsDialog.getState().openDialog(start);

/** The shared server state: providers, their turned-on models, Claude Code availability. */
export const useAiModels = useModels;

type Tested = ModelConnection & { error?: string | null };

/** Provider changes. Each one writes the provider into the shared query, then refetches options. */
export function useProviderActions() {
  const qc = useQueryClient();
  const write = (p: ModelConnection | null, removed?: string) => {
    qc.setQueryData<Models>(keys.models, (prev) => {
      if (!prev) return prev;
      let list = prev.local_models.filter((x) => x.id !== (removed ?? p?.id));
      if (p) {
        const at = prev.local_models.findIndex((x) => x.id === p.id);
        list = at < 0 ? [...list, p] : prev.local_models.map((x) => (x.id === p.id ? p : x));
      }
      return { ...prev, local_models: list };
    });
    qc.invalidateQueries({ queryKey: keys.models });
  };
  const add = useMutation({
    mutationFn: (body: { kind: string; name: string; api_key?: string; endpoint?: string }) => post<ModelConnection>('local-models', body),
    onSuccess: (p) => write(p),
  });
  const test = useMutation({
    mutationFn: ({ id, ...body }: { id: string; api_key?: string; endpoint?: string }) => post<Tested>(`local-models/${encodeURIComponent(id)}/refresh`, body),
    onSuccess: (p) => write(p),
  });
  const setModels = useMutation({
    mutationFn: ({ id, models }: { id: string; models: string[] }) => patch<ModelConnection>(`local-models/${encodeURIComponent(id)}`, { models }),
    onMutate: ({ id, models }) => {
      // Optimistic: switches flip at once, in the dialog and in every open picker.
      const prev = qc.getQueryData<Models>(keys.models);
      qc.setQueryData<Models>(keys.models, (m) => m && { ...m, local_models: m.local_models.map((x) => (x.id === id ? { ...x, models } : x)) });
      return { prev };
    },
    onError: (_e, _v, ctx) => { if (ctx?.prev) qc.setQueryData(keys.models, ctx.prev); },
    onSuccess: (p) => write(p),
  });
  const remove = useMutation({
    mutationFn: (id: string) => del(`local-models/${encodeURIComponent(id)}`),
    onSuccess: (_r, id) => write(null, id),
  });
  const writeCli = (c: CliConnection) => {
    qc.setQueryData<Models>(keys.models, (prev) => prev && { ...prev, cli: [c, ...(prev.cli ?? []).filter((x) => x.id !== c.id)] });
    qc.invalidateQueries({ queryKey: keys.models });
  };
  const testClaude = useMutation({
    mutationFn: () => post<CliConnection & { error: string | null }>('cli/claude/test'),
    onSuccess: writeCli,
  });
  const setClaudeModels = useMutation({
    mutationFn: (models: string[]) => patch<CliConnection>('cli/claude', { models }),
    onMutate: (models) => {
      const prev = qc.getQueryData<Models>(keys.models);
      qc.setQueryData<Models>(keys.models, (m) => m && {
        ...m,
        cli: (m.cli ?? []).map((c) => (c.id === 'claude' ? { ...c, models } : c)),
        claude: models.map((x) => ({ id: `claude/${x}`, label: claudeLabel(x) })),
      });
      return { prev };
    },
    onError: (_e, _v, ctx) => { if (ctx?.prev) qc.setQueryData(keys.models, ctx.prev); },
    onSuccess: writeCli,
  });
  return { add, test, setModels, remove, testClaude, setClaudeModels };
}
