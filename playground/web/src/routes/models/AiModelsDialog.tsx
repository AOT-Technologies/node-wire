// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// AI models (board "Component · AI models dialog"): the providers every agent shares. Opened from
// the header and from any model picker. Providers list → choose a type → credentials (tested
// before saving) → provider detail: test, edit credentials, turn models on/off, add a model id,
// remove. Every change saves at once into the shared AI models state (lib/aiModels).
import { useEffect, useId, useState } from 'react';
import {
  Button, Callout, Chip, Dialog, Field, IconButton, Icon, Inline, SearchInput, SecretInput, Stack, StatusDot, Switch, Text, TextInput, Tile,
} from '../../ui';
import {
  PROVIDER_NAME, claudeCli, claudeLabel, credentialFields, fieldError, flipModel, kindLabel, kindMeta, modelSwitchList, orderedKinds,
  suggestName, useAiModels, useAiModelsDialog, useProviderActions, type CredentialField,
} from '../../lib/aiModels';
import { useCanManageSettings } from '../../lib/auth';
import type { CliConnection, ModelConnection, ModelKind, Models } from '../../lib/types';
import css from './AiModels.module.css';

type View =
  | { view: 'list' }
  | { view: 'choose' }
  | { view: 'form'; kind: string; mode: 'add' | 'edit'; id?: string }
  | { view: 'detail'; id: string; fresh?: boolean }
  | { view: 'claude' }
  /** Claude: connect with an Anthropic API key, or with the Claude Code CLI's login. */
  | { view: 'claude-method' };

const SEARCH_FROM = 12;

function startView(start: string, models: Models | undefined): View {
  if (start === 'choose') return { view: 'choose' };
  if (start === 'claude') return { view: 'claude' };
  if (start === 'claude-method') return { view: 'claude-method' };
  if (start && (!models || models.kinds.some((k) => k.kind === start))) return { view: 'form', kind: start, mode: 'add' };
  return { view: 'list' };
}

/** Mounted once, in the app shell; any screen opens it through `openAiModels()`. */
export function AiModelsDialog() {
  const { open, start, nonce, close } = useAiModelsDialog();
  const models = useAiModels().data;
  const [nav, setNav] = useState<View>({ view: 'list' });
  useEffect(() => { if (open) setNav(startView(start, models)); }, [open, nonce]); // eslint-disable-line react-hooks/exhaustive-deps

  const kind = nav.view === 'form' ? models?.kinds.find((k) => k.kind === nav.kind) : undefined;
  const detail = nav.view === 'detail' ? models?.local_models.find((p) => p.id === nav.id) : undefined;
  const cli = claudeCli(models);
  const canManage = useCanManageSettings();

  if (!canManage) {
    // Providers, their keys and which models are on are shared settings: admins only.
    const on = models ? models.local_models.flatMap((p) => p.models.map((m) => `${p.name} · ${m}`)) : [];
    return (
      <Dialog open={open} onClose={close} size="lg" title="AI models"
        description="The models Chat, circuits and Build with AI can use. Applies to the whole playground."
        footer={<Inline gap={3} justify="end"><Button onClick={close}>Close</Button></Inline>}>
        <Stack gap={3}>
          <Callout kind="info">Only an admin can add providers or turn models on and off.</Callout>
          {!models ? <Text role="small" tone="muted">Loading providers…</Text>
            : on.length ? <Inline gap={2} wrap>{on.map((m) => <Chip key={m} tone="code">{m}</Chip>)}</Inline>
            : <Text role="small" tone="muted">No models are turned on yet. Ask an admin to add a provider.</Text>}
        </Stack>
      </Dialog>
    );
  }

  return (
    <Dialog open={open} onClose={close} size="lg" title="AI models"
      description="Claude Code and the providers whose models Chat, circuits and Build with AI can use. Applies to the whole playground."
      footer={
        <Inline gap={3} justify="between" wrap>
          <Text role="caption" as="span">Changes save as soon as you make them.</Text>
          <Button onClick={close}>Close</Button>
        </Inline>
      }>
      {!models ? <Text role="small" tone="muted">Loading providers…</Text>
        : nav.view === 'choose' ? <ChooseKind models={models} onBack={() => setNav({ view: 'list' })}
          onPick={(k) => setNav(k === 'anthropic' && cli ? { view: 'claude-method' } : { view: 'form', kind: k, mode: 'add' })} />
        // No CLI entry (a deployed playground): Anthropic is an API key only, so skip the method step.
        : nav.view === 'claude-method' && !cli ? <ChooseKind models={models} onBack={() => setNav({ view: 'list' })}
          onPick={(k) => setNav({ view: 'form', kind: k, mode: 'add' })} />
        : nav.view === 'claude-method' ? <ClaudeMethod cli={cli} onBack={() => setNav({ view: 'choose' })}
          onApiKey={() => setNav({ view: 'form', kind: 'anthropic', mode: 'add' })} onCli={() => setNav({ view: 'claude' })} />
        : nav.view === 'claude' && cli ? <ClaudeCodeDetail c={cli} onBack={() => setNav({ view: 'list' })} />
        : nav.view === 'form' && kind ? (
          <CredentialsForm key={`${nav.kind}-${nav.mode}-${nav.id ?? ''}`} models={models} kind={kind} mode={nav.mode}
            provider={nav.mode === 'edit' ? models.local_models.find((p) => p.id === nav.id) : undefined}
            onBack={() => setNav(nav.mode === 'edit' && nav.id ? { view: 'detail', id: nav.id } : nav.kind === 'anthropic' && cli ? { view: 'claude-method' } : { view: 'choose' })}
            onSaved={(id, fresh) => setNav({ view: 'detail', id, fresh })} />
        )
        : nav.view === 'detail' && detail ? (
          <ProviderDetail key={detail.id} models={models} p={detail} fresh={!!nav.fresh}
            onBack={() => setNav({ view: 'list' })}
            onEdit={() => setNav({ view: 'form', kind: detail.kind, mode: 'edit', id: detail.id })}
            onRemoved={() => setNav({ view: 'list' })} />
        )
        : <ProviderList models={models} onOpen={(id) => setNav({ view: 'detail', id })} onAdd={() => setNav({ view: 'choose' })}
            onOpenClaude={() => setNav({ view: 'claude' })} />}
    </Dialog>
  );
}

/* ----------------------------------- pieces ---------------------------------- */

function Back({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button type="button" className={css.back} onClick={onClick}>
      <Icon name="chevron-left" size={16} />{label}
    </button>
  );
}

function statusOf(p: ModelConnection, testing: boolean): { dot: 'ok' | 'fail' | 'run' | 'idle'; text: string } {
  if (testing) return { dot: 'run', text: 'Testing…' };
  if (p.status === 'ok') return { dot: 'ok', text: 'Connected' };
  if (p.status === 'fail') return { dot: 'fail', text: 'Test failed' };
  return { dot: 'idle', text: 'Not tested' };
}

function whereOf(models: Models, p: ModelConnection): string {
  const kind = models.kinds.find((k) => k.kind === p.kind);
  if (p.kind === 'ollama' || (kind?.editable && p.endpoint && p.endpoint !== kind.endpoint)) return p.endpoint;
  if (p.key_hint) return `API key ${p.key_hint}`;
  return kind?.needs_key ? 'No API key' : p.endpoint;
}

/* ------------------------------------ list ----------------------------------- */

function ProviderList({ models, onOpen, onAdd, onOpenClaude }: { models: Models; onOpen: (id: string) => void; onAdd: () => void; onOpenClaude: () => void }) {
  const provs = models.local_models;
  const cli = claudeCli(models);
  return (
    <Stack gap={4}>
      {cli && (
        <Stack gap={2}>
          <Text role="label" as="h3">CLI on this server</Text>
          <ClaudeCodeRow c={cli} onOpen={onOpenClaude} />
        </Stack>
      )}
      <Text role="label" as="h3">Providers</Text>
      <Text role="small" tone="fg2">A provider holds the credentials for one AI service. Save it, then turn on the models that should appear in model pickers.</Text>
      {provs.length > 0 ? (
        <ul className={css.provList} aria-label="Providers">
          {provs.map((p) => {
            const st = statusOf(p, false);
            return (
              <li key={p.id}>
                <button type="button" className={css.provRow} onClick={() => onOpen(p.id)} aria-label={`Manage ${p.id}`}>
                  <Tile text={kindMeta(p.kind).mono} size="md" />
                  <span className={css.provMain}>
                    <span className={css.provId}>{p.id}</span>
                    <span className={css.provSub}>{kindLabel(models, p.kind)} · {whereOf(models, p)}</span>
                  </span>
                  <span className={css.provCount} data-none={p.models.length ? undefined : 'true'}>
                    {p.models.length ? `${p.models.length} ${p.models.length === 1 ? 'model' : 'models'} on` : 'No models on'}
                  </span>
                  <span className={css.provStatus}><StatusDot status={st.dot} />{st.text}</span>
                  <Icon name="chevron-right" size={16} />
                </button>
              </li>
            );
          })}
        </ul>
      ) : (
        <div className={css.emptyBox}>
          No providers yet.{models.claude_available ? ' Chat, circuit LLM steps and Build with AI can use Claude Code without one.' : ' Add one, or install Claude Code on the server.'}
        </div>
      )}
      <span><Button variant="outline" icon="plus" onClick={onAdd}>Add provider</Button></span>
    </Stack>
  );
}

/* ----------------------------------- choose ---------------------------------- */

function ChooseKind({ models, onBack, onPick }: { models: Models; onBack: () => void; onPick: (kind: string) => void }) {
  return (
    <Stack gap={4}>
      <Back label="Providers" onClick={onBack} />
      <Stack gap={1}>
        <Text role="h3" as="h3">Add a provider</Text>
        <Text role="small" tone="muted">Step 1 · Choose the service. The next step asks for what that service needs.</Text>
      </Stack>
      <div role="list" className={css.kindGrid}>
        {orderedKinds(models.kinds).map((k) => (
          <button key={k.kind} type="button" role="listitem" className={css.kindCard} onClick={() => onPick(k.kind)}>
            <Tile text={kindMeta(k.kind).mono} size="md" />
            <span className={css.provMain}>
              <span className={css.kindName}>{k.kind === 'anthropic' ? 'Claude' : k.label}</span>
              <span className={css.provSub}>{k.kind === 'anthropic' && claudeCli(models) ? 'Anthropic API key, or the Claude Code CLI on this server' : kindMeta(k.kind).hint}</span>
            </span>
          </button>
        ))}
      </div>
    </Stack>
  );
}

/* -------------------------------- Claude: how --------------------------------- */

function ClaudeMethod({ cli, onBack, onApiKey, onCli }: { cli: CliConnection | undefined; onBack: () => void; onApiKey: () => void; onCli: () => void }) {
  const cliState = !cli ? null : !cli.installed ? 'Not installed on the server' : cli.status === 'ok' ? 'Installed · logged in' : cli.status === 'fail' ? 'Installed · last test failed' : 'Installed · not tested yet';
  return (
    <Stack gap={4}>
      <Back label="Choose a provider" onClick={onBack} />
      <Inline gap={3} wrap={false}>
        <Tile text={kindMeta('anthropic').mono} size="md" />
        <Stack gap={0}>
          <Text role="h3" as="h3">Connect Claude</Text>
          <Text role="small" tone="muted">Step 2 · How should the playground reach Claude?</Text>
        </Stack>
      </Inline>
      <div role="group" aria-label="How to connect Claude" className={css.methodGrid}>
        <button type="button" className={css.methodCard} onClick={onApiKey}>
          <span className={css.methodHead}><Icon name="lock" size={16} /><span className={css.kindName}>API key</span></span>
          <span className={css.provSub}>An Anthropic API key from console.anthropic.com, stored encrypted by the playground.</span>
          <span className={css.methodUse}>Works in Chat, circuit LLM steps and Build with AI.</span>
        </button>
        <button type="button" className={css.methodCard} onClick={onCli} disabled={!cli}>
          <span className={css.methodHead}><Icon name="terminal" size={16} /><span className={css.kindName}>Claude Code CLI</span></span>
          <span className={css.provSub}>The claude CLI on the playground server, with the account signed in there. No key is stored.</span>
          <span className={css.methodUse}>Works in Chat, circuit LLM steps and Build with AI.</span>
          {cliState && <span className={css.methodState}><StatusDot status={cli?.installed ? (cli.status === 'ok' ? 'ok' : cli.status === 'fail' ? 'fail' : 'idle') : 'idle'} />{cliState}</span>}
        </button>
      </div>
      <Text role="caption">You can use both: add an API key provider and set up Claude Code; every model picker lists them separately.</Text>
    </Stack>
  );
}

/* --------------------------------- credentials -------------------------------- */

function CredentialsForm({ models, kind, mode, provider, onBack, onSaved }: {
  models: Models; kind: ModelKind; mode: 'add' | 'edit'; provider?: ModelConnection;
  onBack: () => void; onSaved: (id: string, fresh: boolean) => void;
}) {
  const id = useId();
  const { add, test } = useProviderActions();
  const editing = mode === 'edit' && !!provider;
  const fields = credentialFields(kind);
  const taken = models.local_models.map((p) => p.id);
  const suggested = suggestName(kind.kind, taken);
  const [name, setName] = useState('');
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(fields.map((f) => [
    f.key, editing ? (f.key === 'endpoint' && provider && (kind.kind === 'ollama' || provider.endpoint !== kind.endpoint) ? provider.endpoint : '') : (f.initial ?? ''),
  ])));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failText, setFailText] = useState('');
  const busy = add.isPending || test.isPending;
  const finalName = editing ? provider.id : (name.trim() || suggested);
  const keeping = (f: CredentialField) => !!(editing && f.secret && provider.has_key);

  const set = (k: string, v: string) => { setValues((s) => ({ ...s, [k]: v })); setErrors((e) => ({ ...e, [k]: '' })); setFailText(''); };
  const submit = async () => {
    if (busy) return;
    const errs: Record<string, string> = {};
    if (!editing) {
      if (!PROVIDER_NAME.test(finalName)) errs._name = 'Use lowercase letters, numbers, - or _.';
      else if (taken.includes(finalName)) errs._name = `There’s already a provider called ${finalName}.`;
    }
    for (const f of fields) {
      const e = fieldError(f, values[f.key] ?? '', keeping(f));
      if (e) errs[f.key] = e;
    }
    setErrors(errs);
    if (Object.values(errs).some(Boolean)) return;
    const body: { api_key?: string; endpoint?: string } = {};
    for (const f of fields) { const v = (values[f.key] ?? '').trim(); if (v) body[f.key] = v; }
    try {
      if (editing) {
        if (!body.api_key && !body.endpoint) { onSaved(provider.id, false); return; }
        await test.mutateAsync({ id: provider.id, ...body });
        onSaved(provider.id, false);
      } else {
        const p = await add.mutateAsync({ kind: kind.kind, name: finalName, ...body });
        onSaved(p.id, true);
      }
    } catch (e) {
      setFailText(`${kind.label} refused these credentials: ${(e as Error).message}`);
    }
  };

  return (
    <form className={css.form} noValidate onSubmit={(e) => { e.preventDefault(); submit(); }}>
      <Back label={editing ? provider.id : kind.kind === 'anthropic' ? 'How to connect' : 'Choose a provider'} onClick={onBack} />
      <Inline gap={3} wrap={false}>
        <Tile text={kindMeta(kind.kind).mono} size="md" />
        <Stack gap={0}>
          <Text role="h3" as="h3">{editing ? `Edit ${provider.id} credentials` : kind.kind === 'anthropic' ? 'Connect Claude with an API key' : `Connect ${kind.label}`}</Text>
          <Text role="small" tone="muted">{editing ? `${kind.label} · saving tests the connection again` : (kind.kind === 'anthropic' ? 'Step 3 · An Anthropic API key. We test the connection before saving.' : 'Step 2 · We test the connection before saving.')}</Text>
        </Stack>
      </Inline>
      {editing ? (
        <Field label="Name" hint="The name can’t change: circuits and chats refer to it.">
          <span className={css.fixedName}>{provider.id}</span>
        </Field>
      ) : (
        <Field label="Name" htmlFor={`${id}-name`} error={errors._name || undefined}
          hint={errors._name ? undefined : `Pickers show its models as local/${finalName}/<model>.`}>
          <TextInput id={`${id}-name`} mono value={name} placeholder={suggested} onChange={(e) => { setName(e.target.value); setErrors((x) => ({ ...x, _name: '' })); }} />
        </Field>
      )}
      {fields.map((f) => (
        <Field key={f.key} label={f.label} htmlFor={`${id}-${f.key}`} optional={f.optional} error={errors[f.key] || undefined} hint={errors[f.key] ? undefined : f.help}>
          {f.secret ? (
            <SecretInput id={`${id}-${f.key}`} value={values[f.key] ?? ''} autoComplete="off" onChange={(e) => set(f.key, e.target.value)}
              placeholder={keeping(f) ? `Saved ${provider?.key_hint ?? ''}. Leave empty to keep it.` : f.placeholder} />
          ) : (
            <TextInput id={`${id}-${f.key}`} mono type="url" value={values[f.key] ?? ''} autoComplete="off" onChange={(e) => set(f.key, e.target.value)} placeholder={f.placeholder} />
          )}
        </Field>
      ))}
      {!editing && kind.needs_key && <Text role="caption">Encrypted and kept by the playground on this machine. It is never shown again.</Text>}
      {failText && (
        <div role="alert" className={css.failBox}><StatusDot status="fail" /><span>{failText}</span></div>
      )}
      <Inline gap={3}>
        <Button variant="primary" type="submit" loading={busy}>{busy ? 'Testing…' : editing ? 'Test and save' : 'Test and save provider'}</Button>
        <Button variant="text" onClick={onBack}>Cancel</Button>
        <span className={css.note} aria-live="polite">{busy ? `Checking the credentials with ${kind.label}…` : ''}</span>
      </Inline>
    </form>
  );
}

/* ----------------------------------- detail ---------------------------------- */

function ProviderDetail({ models, p, fresh, onBack, onEdit, onRemoved }: {
  models: Models; p: ModelConnection; fresh: boolean; onBack: () => void; onEdit: () => void; onRemoved: () => void;
}) {
  const id = useId();
  const { test, setModels, remove } = useProviderActions();
  const [confirming, setConfirming] = useState(false);
  const [testErr, setTestErr] = useState<string | null>(null);
  const kind = models.kinds.find((k) => k.kind === p.kind);
  const meta = kindMeta(p.kind);
  const st = statusOf(p, test.isPending);
  const runTest = async () => {
    setTestErr(null);
    try { const r = await test.mutateAsync({ id: p.id }); setTestErr(r.error ?? null); } catch (e) { setTestErr((e as Error).message); }
  };

  return (
    <Stack gap={5}>
      <Back label="Providers" onClick={onBack} />
      {fresh && (
        <div role="status" className={css.savedBox}>
          <span className={css.savedTick} aria-hidden="true"><Icon name="check" size={16} /></span>
          <span><strong>{p.id} is saved and connected.</strong> Choose which of its models to offer.</span>
        </div>
      )}
      <div className={css.detailHead}>
        <Tile text={meta.mono} size="md" />
        <span className={css.provMain}>
          <Text role="h3" as="h3"><span className={css.mono}>{p.id}</span></Text>
          <Text role="small" tone="muted" as="span">{kindLabel(models, p.kind)}</Text>
        </span>
        <span className={css.provStatus}><StatusDot status={st.dot} />{st.text}</span>
        <Button size="sm" onClick={runTest} loading={test.isPending}>{test.isPending ? 'Testing…' : 'Test connection'}</Button>
      </div>
      {testErr && <div role="alert" className={css.failBox}><StatusDot status="fail" /><span>{testErr}</span></div>}

      <section aria-labelledby={`${id}-cred`} className={css.section}>
        <Inline gap={3} justify="between">
          <Text role="body" strong as="h4" id={`${id}-cred`}>Credentials</Text>
          <Button size="sm" onClick={onEdit}>Edit</Button>
        </Inline>
        <dl className={css.creds}>
          {kind?.needs_key && (
            <div className={css.credRow}><dt>API key</dt><dd>{p.key_hint ?? (p.has_key ? 'saved' : '—')}</dd></div>
          )}
          <div className={css.credRow}>
            <dt>{p.kind === 'ollama' ? 'Server URL' : 'Endpoint'}</dt>
            <dd>{p.endpoint}{kind && !kind.editable ? ' · fixed' : ''}</dd>
          </div>
        </dl>
      </section>

      <ModelSwitches title={meta.found ? 'Models on this server' : 'Models'} owner={p.id}
        help={meta.modelsHelp ?? 'Turn on the models Chat, circuits and Build with AI can offer. Add any model ID the provider serves that isn’t listed.'}
        catalog={p.catalog} on={p.models} onSave={(next) => setModels.mutate({ id: p.id, models: next })}
        error={setModels.error ? (setModels.error as Error).message : null}
        placeholder={meta.found ? 'llama3.2:3b' : 'Model ID'} prefix={`local/${p.id}/`} />

      <section className={css.removeSection}>
        {!confirming ? (
          <span><Button variant="danger" icon="trash" size="sm" onClick={() => setConfirming(true)}>Remove provider</Button></span>
        ) : (
          <div role="alert" className={css.confirmBox}>
            <span className={css.confirmText}>Remove {p.id} and its credentials? Its models disappear from every picker, and chats or circuit steps using them will ask for another model.</span>
            <Button variant="text" size="sm" onClick={() => setConfirming(false)}>Cancel</Button>
            <Button variant="primary" size="sm" loading={remove.isPending} onClick={() => remove.mutate(p.id, { onSuccess: onRemoved })}>Remove</Button>
          </div>
        )}
        {remove.error && <span role="alert" className={css.err}>{(remove.error as Error).message}</span>}
      </section>
    </Stack>
  );
}

/* -------------------------------- model switches ------------------------------- */

/** Turn models on/off and add model ids by hand: a provider's, or Claude Code's. */
function ModelSwitches({ title, help, owner, catalog, on, onSave, error, placeholder, prefix, labelOf, noSlash }: {
  title: string; help: string; owner: string;
  catalog: string[]; on: string[]; onSave: (next: string[]) => void; error: string | null;
  placeholder: string; prefix: string;
  /** A friendlier name next to the id (Claude Code's aliases). */
  labelOf?: (id: string) => string | undefined;
  /** Model ids can't hold a slash (Claude Code: `claude/<model>`). */
  noSlash?: boolean;
}) {
  const id = useId();
  const [draft, setDraft] = useState('');
  const [addErr, setAddErr] = useState('');
  const [search, setSearch] = useState('');
  const all = modelSwitchList(catalog, on);
  const q = search.trim().toLowerCase();
  // Long catalogs (OpenRouter lists hundreds): turned-on first, and a search.
  const long = all.length > SEARCH_FROM;
  const shown = (long ? [...all].sort((a, b) => Number(b.on) - Number(a.on)) : all).filter((m) => !q || m.id.toLowerCase().includes(q));
  const addModel = () => {
    const m = draft.trim();
    if (!m) return;
    if (/\s/.test(m)) { setAddErr('Model names can’t contain spaces.'); return; }
    if (noSlash && m.includes('/')) { setAddErr('Model names can’t contain a slash.'); return; }
    if (on.includes(m)) { setAddErr(`${m} is already on.`); return; }
    onSave([...on, m]);
    setDraft(''); setAddErr('');
  };
  return (
    <section aria-labelledby={`${id}-models`} className={css.section}>
      <Inline gap={3} justify="between">
        <Text role="body" strong as="h4" id={`${id}-models`}>{title}</Text>
        <span className={css.note} aria-live="polite">{on.length} of {all.length} on</span>
      </Inline>
      <Text role="caption">{help}</Text>
      {long && <SearchInput label={`Search ${owner} models`} placeholder="Search models" value={search} onChange={setSearch} />}
      {shown.length > 0 && (
        <ul className={css.modelList} aria-label={title}>
          {shown.map((m) => {
            const label = labelOf?.(m.id);
            return (
              <li key={m.id} className={css.modelRow}>
                <Switch label={`Offer ${m.id}`} hideLabel checked={m.on} onChange={(v) => onSave(flipModel(catalog, on, m.id, v))} />
                <span className={css.provMain}>
                  <span className={css.modelId} data-on={m.on ? 'true' : undefined}>{m.id}</span>
                  <span className={css.provSub}>{[label, m.custom ? 'Added by you' : m.on ? 'Offered in pickers' : 'Not offered'].filter(Boolean).join(' · ')}</span>
                </span>
                {m.custom && <IconButton icon="x" size="sm" label={`Remove ${m.id}`} onClick={() => onSave(on.filter((x) => x !== m.id))} />}
              </li>
            );
          })}
        </ul>
      )}
      {q && shown.length === 0 && <Text role="small" tone="muted">No model matches. Add it below if it’s served.</Text>}
      {on.length === 0 && (
        <span role="status" className={css.warn}><StatusDot status="run" />Nothing is on, so {owner} won’t appear in any model picker.</span>
      )}
      <Inline gap={2} wrap={false}>
        <TextInput mono aria-label="Add a model ID" placeholder={placeholder} value={draft}
          onChange={(e) => { setDraft(e.target.value); setAddErr(''); }} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addModel(); } }} />
        <Button onClick={addModel}>Add model</Button>
      </Inline>
      {addErr && <span role="alert" className={css.err}>{addErr}</span>}
      {error && <span role="alert" className={css.err}>{error}</span>}
      <Text role="caption">Pickers show them as <span className={css.mono}>{prefix}&lt;model&gt;</span>.</Text>
    </section>
  );
}

/* --------------------------------- Claude Code -------------------------------- */

function cliStatus(c: CliConnection, testing: boolean): { dot: 'ok' | 'fail' | 'run' | 'idle'; text: string } {
  if (!c.installed) return { dot: 'idle', text: 'Not installed' };
  if (testing) return { dot: 'run', text: 'Testing…' };
  if (c.status === 'ok') return { dot: 'ok', text: 'Logged in' };
  if (c.status === 'fail') return { dot: 'fail', text: 'Test failed' };
  return { dot: 'idle', text: 'Installed · not tested' };
}

const cliWhere = (c: CliConnection) => (c.installed ? `claude ${c.version ?? ''} · ${c.binary ?? ''}`.replace('  ', ' ') : 'Not installed on the server');

/** The Claude Code row at the top of the list. */
function ClaudeCodeRow({ c, onOpen }: { c: CliConnection; onOpen: () => void }) {
  const st = cliStatus(c, false);
  return (
    <ul className={css.provList} aria-label="CLI on this server">
      <li>
        <button type="button" className={css.provRow} onClick={onOpen} aria-label="Manage Claude Code">
          <Tile text="CC" size="md" />
          <span className={css.provMain}>
            <span className={css.provId}>claude</span>
            <span className={css.provSub}>Claude Code · {cliWhere(c)}</span>
          </span>
          {c.installed && (
            <span className={css.provCount} data-none={c.models.length ? undefined : 'true'}>
              {c.models.length ? `${c.models.length} ${c.models.length === 1 ? 'model' : 'models'} on` : 'No models on'}
            </span>
          )}
          <span className={css.provStatus}><StatusDot status={st.dot} />{st.text}</span>
          <Icon name="chevron-right" size={16} />
        </button>
      </li>
    </ul>
  );
}

/** Claude Code: no key; it uses the CLI's own login on the playground server. */
function ClaudeCodeDetail({ c, onBack }: { c: CliConnection; onBack: () => void }) {
  const id = useId();
  const { testClaude, setClaudeModels } = useProviderActions();
  const [testErr, setTestErr] = useState<string | null>(null);
  const st = cliStatus(c, testClaude.isPending);
  const runTest = async () => {
    setTestErr(null);
    try { const r = await testClaude.mutateAsync(); setTestErr(r.error); } catch (e) { setTestErr((e as Error).message); }
  };
  const failText = testErr ?? (c.status === 'fail' ? c.detail : null);
  return (
    <Stack gap={5}>
      <Back label="AI models" onClick={onBack} />
      <div className={css.detailHead}>
        <Tile text="CC" size="md" />
        <span className={css.provMain}>
          <Text role="h3" as="h3">Claude Code</Text>
          <Text role="small" tone="muted" as="span">CLI on this server · uses its own login, no API key</Text>
        </span>
        <span className={css.provStatus}><StatusDot status={st.dot} />{st.text}</span>
        {c.installed && <Button size="sm" onClick={runTest} loading={testClaude.isPending}>{testClaude.isPending ? 'Testing…' : 'Test connection'}</Button>}
      </div>
      {failText && <div role="alert" className={css.failBox}><StatusDot status="fail" /><span>{failText}</span></div>}
      {c.status === 'ok' && !testErr && c.installed && (
        <div role="status" className={css.savedBox}>
          <span className={css.savedTick} aria-hidden="true"><Icon name="check" size={16} /></span>
          <span><strong>Claude Code answered.</strong> Its login works for circuit LLM steps and Build with AI.</span>
        </div>
      )}

      <section aria-labelledby={`${id}-conn`} className={css.section}>
        <Text role="body" strong as="h4" id={`${id}-conn`}>Connection</Text>
        <dl className={css.creds}>
          <div className={css.credRow}><dt>CLI</dt><dd>{c.installed ? c.binary : 'Not found'}</dd></div>
          {c.version && <div className={css.credRow}><dt>Version</dt><dd>{c.version}</dd></div>}
          <div className={css.credRow}><dt>Login</dt><dd>The Claude Code account signed in on the server</dd></div>
        </dl>
        {c.installed ? (
          <Text role="caption">
            To connect, sign in once on the server: run <span className={css.mono}>claude</span> and use <span className={css.mono}>/login</span>, then select
            Test connection. The test sends one short prompt (no tools) with Claude Haiku.
          </Text>
        ) : (
          <Text role="caption">
            Install Claude Code on the server (<span className={css.mono}>npm install -g @anthropic-ai/claude-code</span>), sign in with
            {' '}<span className={css.mono}>claude</span>, then restart the playground. Or point <span className={css.mono}>NW_CLAUDE_BIN</span> at the binary.
          </Text>
        )}
      </section>

      {c.installed && (
        <ModelSwitches title="Models" owner="Claude Code"
          help="Turn on the Claude models Chat, circuit LLM steps and Build with AI can offer. Add a full model ID (for example claude-opus-4-1) to pin a version."
          catalog={c.catalog} on={c.models} onSave={(next) => setClaudeModels.mutate(next)}
          error={setClaudeModels.error ? (setClaudeModels.error as Error).message : null}
          placeholder="claude-opus-4-1" prefix="claude/" labelOf={(m) => (claudeLabel(m) !== m ? claudeLabel(m) : undefined)} noSlash />
      )}
    </Stack>
  );
}
