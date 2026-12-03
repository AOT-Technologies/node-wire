// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Inspector: the selected step's settings. Inputs are a literal or one ctx path ({ } binds a path).
import { useEffect, useId, useMemo, useState } from 'react';
import { Button, Callout, Chip, Combobox, EmptyState, Field, IconButton, Inline, InlineStatus, LinkButton, NativeSelect, Segmented, Select, Stack, StatusIcon, Switch, Text, TextArea, TextInput } from '../../ui';
import { useConnector } from '../../lib/queries';
import { DEFAULT_LLM_MODEL, normalizeModelId, splitLocal } from '../../lib/aiModels';
import { ModelPicker } from '../models/ModelPicker';
import type { CondOp, StepDef, StepRun, TriggerInput, Value } from '../../lib/types';
import { COND_OPS, LLM_ACTIONS, TENANT_DEFAULT, TRIGGER, ctxOptions, isExpr, isRef, isTemplate, type ActionLookup, type Warning } from '../../domain/circuit';
import { jsonataError } from '../../lib/jsonataCheck';
import { useEditor } from './editorStore';
import { stepLabels } from '../../canvas/StepNode';
import { humanise } from '../../lib/format';
import type { useCircuitCatalog } from './hooks';
import css from './Inspector.module.css';

type Catalog = ReturnType<typeof useCircuitCatalog>;

export function Inspector({ catalog, warnings, tenant, run }: { catalog: Catalog; warnings: Record<string, Warning[]>; tenant: string; run: Record<string, StepRun> | null }) {
  const selectedId = useEditor((s) => s.selectedId);
  const node = useEditor((s) => s.nodes.find((n) => n.id === s.selectedId));
  if (!selectedId || !node) {
    return <EmptyState icon="workflow" title="Select a step" body="Pick a step on the canvas to edit it, or drag one in from the palette." />;
  }
  if (selectedId === TRIGGER) return <TriggerInspector inputs={node.data.inputs ?? []} />;
  const step = node.data.step!;
  const all = warnings[step.id] ?? [];
  const titleIssue = all.find((x) => x.kind === 'title')?.text;
  const w = all.filter((x) => x.kind !== 'title'); // the title's own problem shows on its field
  const r = run?.[step.id];
  return (
    <Stack gap={6}>
      <Stack gap={1}>
        <Text role="label">{step.kind === 'connector' ? catalog.names[step.connector_id ?? ''] ?? step.connector_id : step.kind} · step id</Text>
        <Text role="code" tone="fg2">ctx.steps.{step.id}</Text>
        <Text role="h2" as="h2">{stepLabels(step, catalog.display).title}</Text>
      </Stack>
      {/* A fixed id: the step's id follows its title, so an id built from it would change while typing. */}
      <Field label="Title" htmlFor="step-title" required error={titleIssue}
        hint={titleIssue ? undefined : <>Names the step in ctx paths: <code>ctx.steps.{step.id}</code>. Unique within the circuit.</>}>
        <TextInput id="step-title" value={step.title ?? ''} onChange={(e) => useEditor.getState().setTitle(step.id, e.target.value)} />
      </Field>
      {r && r.status === 'failed' && r.error ? (
        <Callout kind="error" title={<>Failed · <code>{r.error.vendor_code ?? r.error.code}</code></>} />
      ) : r && r.status !== 'waiting' && (
        <Inline gap={2} align="center"><StatusIcon status={r.status === 'not_run' ? 'not_run' : r.status} /><Text role="small" as="span">
          {r.status === 'ok' && r.result != null ? `result: ${r.result}` : r.note ?? r.status}
        </Text></Inline>
      )}
      {step.kind === 'connector' && <ConnectorFields step={step} catalog={catalog} tenant={tenant} />}
      {step.kind === 'llm' && <LlmFields step={step} />}
      {step.kind === 'condition' && <ConditionFields step={step} lookup={catalog.lookup} />}
      {step.kind === 'transform' && <TransformFields step={step} lookup={catalog.lookup} />}
      {w.length > 0 && (
        <Callout kind="warning" title="Warnings">
          <ul className={css.warnList}>{w.map((x, i) => <li key={i}>{x.text}</li>)}</ul>
        </Callout>
      )}
      <Inline justify="end"><Button variant="text" icon="trash" onClick={() => useEditor.getState().deleteStep(step.id)}>Delete step</Button></Inline>
    </Stack>
  );
}

function TriggerInspector({ inputs }: { inputs: TriggerInput[] }) {
  const set = (next: TriggerInput[]) => useEditor.getState().setTriggerInputs(next);
  return (
    <Stack gap={5}>
      <Stack gap={1}><Text role="label">Trigger · manual</Text><Text role="h3" as="h2">Run inputs</Text></Stack>
      <Text role="small" tone="fg2">Typed values asked for when the circuit runs, available as <code>ctx.trigger.&lt;key&gt;</code>.</Text>
      {inputs.map((inp, i) => (
        <Inline key={i} gap={2} align="end">
          <Field label="Key" htmlFor={`tin-${i}`}><TextInput id={`tin-${i}`} mono size="sm" value={inp.key} onChange={(e) => set(inputs.map((x, j) => (j === i ? { ...x, key: e.target.value.replace(/[^A-Za-z0-9_]/g, '') } : x)))} /></Field>
          <NativeSelect label="Type" size="sm" value={inp.type} onChange={(v) => set(inputs.map((x, j) => (j === i ? { ...x, type: v } : x)))}
            options={['string', 'number', 'boolean', 'object'].map((t) => ({ value: t, label: t }))} />
          <Switch label="Required" checked={inp.required} onChange={(v) => set(inputs.map((x, j) => (j === i ? { ...x, required: v } : x)))} />
          <IconButton icon="trash" size="sm" label={`Remove ${inp.key || 'input'}`} onClick={() => set(inputs.filter((_, j) => j !== i))} />
        </Inline>
      ))}
      <div><Button variant="outline" size="sm" icon="plus" onClick={() => set([...inputs, { key: `input_${inputs.length + 1}`, type: 'string', required: false }])}>Add run input</Button></div>
    </Stack>
  );
}

/** Literal ↔ typed value. Numbers/booleans/JSON are parsed only for those field types. */
export function parseLiteral(text: string, type: string): Value {
  if (text === '') return '';
  if (type === 'number' && /^-?\d+(\.\d+)?$/.test(text.trim())) return Number(text);
  if (type === 'boolean' && (text === 'true' || text === 'false')) return text === 'true';
  if ((type === 'object' || type === 'any' || type.endsWith('[]')) && /^[[{]/.test(text.trim())) {
    try { return JSON.parse(text); } catch { return text; }
  }
  return text;
}
const literalText = (v: Value) => (v === undefined || v === null ? '' : typeof v === 'string' ? v : JSON.stringify(v));

export function ValueInput({ stepId, label, value, type, onChange, lookup, allowTemplate }: {
  stepId: string; label: string; value: Value; type: string; onChange: (v: Value) => void; lookup: ActionLookup; allowTemplate?: boolean;
}) {
  const id = useId();
  const nodes = useEditor((s) => s.nodes);
  const edges = useEditor((s) => s.edges);
  const options = useMemo(() => ctxOptions(nodes, edges, stepId, lookup), [nodes, edges, stepId, lookup]);
  const bound = isRef(value);
  const picker = (
    <Combobox label={`Pick a value from context for ${label}`} placeholder="Search ctx paths" emptyText="Nothing upstream yet"
      items={options.map((o) => ({ value: o.path, label: <code>{o.path}</code>, group: o.group, hint: o.type, keywords: [o.group] }))}
      onSelect={(p) => onChange({ $ref: p })}
      trigger={<IconButton icon="braces" glyph="{ }" size="sm" variant="outline" label={`Bind ${label} to a ctx value`} />} />
  );
  return (
    <div className={css.valueRow}>
      {bound
        ? <span className={css.bound}><Chip tone="code">{value.$ref}</Chip><IconButton icon="x" size="sm" label={`Unbind ${label}`} onClick={() => onChange('')} /></span>
        : isTemplate(value) && allowTemplate
          ? <TextInput id={id} aria-label={label} mono size="sm" value={value.$template} onChange={(e) => onChange({ $template: e.target.value })} />
          : <TextInput id={id} aria-label={label} mono={type !== 'string'} size="sm" value={literalText(value)} placeholder="Not set" onChange={(e) => onChange(parseLiteral(e.target.value, type))} />}
      {picker}
    </div>
  );
}

function ConnectorFields({ step, catalog, tenant }: { step: StepDef; catalog: Catalog; tenant: string }) {
  const [q, setQ] = useState('');
  const detail = useConnector(step.connector_id ?? '', q.trim());
  const info = step.action ? catalog.lookup(step.connector_id!, step.action) : undefined;
  const update = (patch: Partial<StepDef>) => useEditor.getState().updateStep(step.id, patch);
  const configs = catalog.configs[step.connector_id ?? ''] ?? [];
  const pinned = step.config && step.config !== TENANT_DEFAULT ? step.config : null;
  const actionTitle = detail.data?.actions.items.find((a) => a.name === step.action)?.title ?? humanise(step.action ?? '');
  const actionItems = (detail.data?.actions.items ?? []).map((a) => ({ value: a.name, label: a.title, hint: <code>{a.name}</code>, keywords: [a.summary] }));
  return (
    <>
      <Field label="Action">
        <Combobox label="Search actions" placeholder="Search actions" items={actionItems} search={q} onSearchChange={setQ}
          emptyText={detail.isFetching ? 'Searching…' : 'No actions match'} onSelect={(a) => update({ action: a, inputs: {} })}
          trigger={<Button variant="select" full iconRight="chevron-down">
            {step.action ? <><span>{actionTitle}</span><Text role="code" tone="muted" as="span">{step.action}</Text></> : <span>Choose an action</span>}
          </Button>} />
      </Field>
      <Stack gap={2}>
        <Inline justify="between"><Text role="small" strong>Config</Text>
          <LinkButton to="/connectors/$id" params={{ id: step.connector_id ?? '' }} variant="text" size="sm">Edit config</LinkButton></Inline>
        <Inline gap={2} wrap>
          {[TENANT_DEFAULT, ...configs].map((c) => (
            <Chip key={c} tone={(step.config ?? TENANT_DEFAULT) === c ? 'inverse' : 'neutral'} onClick={() => update({ config: c })}>
              {c === TENANT_DEFAULT ? 'Tenant default' : c}
            </Chip>
          ))}
          {pinned && !configs.includes(pinned) && <Chip tone="status" status="fail">{pinned} · missing</Chip>}
        </Inline>
        {!configs.length && <Text role="caption">{catalog.names[step.connector_id ?? ''] ?? step.connector_id} isn't set up for {tenant}. <LinkButton to="/connectors/$id" params={{ id: step.connector_id ?? '' }} variant="text" size="sm">Set up</LinkButton></Text>}
      </Stack>
      {step.action && (
        <Stack gap={3}>
          <Inline justify="between"><Text role="label" as="h3">Inputs</Text>
            <Text role="caption" as="span">{info ? (info.inputs.filter((i) => i.required).every((i) => step.inputs?.[i.key] !== undefined) ? 'all required set' : 'required missing') : 'loading…'}</Text></Inline>
          {(info?.inputs ?? []).map((inp) => (
            <Stack key={inp.key} gap={1}>
              <Inline justify="between"><Text role="code" as="span" strong>{inp.key} <Text role="caption" as="span">{inp.type}</Text></Text><Text role="caption" as="span">{inp.required ? 'required' : 'optional'}</Text></Inline>
              <ValueInput stepId={step.id} label={inp.key} value={step.inputs?.[inp.key]} type={inp.type} lookup={catalog.lookup}
                onChange={(v) => useEditor.getState().setInput(step.id, inp.key, v)} />
            </Stack>
          ))}
          <Text role="label" as="h3">Outputs</Text>
          <Text role="caption">Written to <code>ctx.steps.{step.id}.output</code></Text>
          <Inline gap={2} wrap>{(info?.outputs ?? []).map((o) => <Chip key={o.key} tone="type">{o.key} {o.type}</Chip>)}</Inline>
        </Stack>
      )}
      <OnError step={step} />
    </>
  );
}

function OnError({ step }: { step: StepDef }) {
  return (
    <Stack gap={2}>
      <Text role="label" as="h3">On error</Text>
      <Segmented label="On error" value={step.on_error ?? 'stop'} onChange={(v) => useEditor.getState().updateStep(step.id, { on_error: v as 'stop' | 'error_output' })}
        options={[{ value: 'stop', label: 'Stop circuit' }, { value: 'error_output', label: 'Use error output' }]} />
      <Text role="caption">{step.kind === 'transform'
        ? (step.on_error === 'error_output'
          ? 'When an expression fails, follows the error output with the error in ctx.'
          : 'When an expression fails, stops the run and reports the error.')
        : step.on_error === 'error_output'
          ? 'Retries up to 3 times when the error is temporary, then follows the error output with the error in ctx.'
          : 'Retries up to 3 times when the error is temporary, then stops the run and reports the error.'}</Text>
    </Stack>
  );
}

function LlmFields({ step }: { step: StepDef }) {
  const update = (patch: Partial<StepDef>) => useEditor.getState().updateStep(step.id, patch);
  const info = LLM_ACTIONS[step.action ?? 'summarize'];
  const lookup: ActionLookup = () => undefined;
  return (
    <>
      <Stack gap={2}>
        <Text role="label" as="span">Model</Text>
        <ModelPicker kinds="all" label="Model for this LLM step" value={normalizeModelId(step.model) || DEFAULT_LLM_MODEL} onChange={(m) => update({ model: m })} />
      </Stack>
      <Segmented label="Action" value={step.action ?? 'summarize'} onChange={(a) => update({ action: a, inputs: { text: step.inputs?.text ?? '' } })}
        options={[{ value: 'summarize', label: 'Summarize' }, { value: 'extract', label: 'Extract fields' }]} />
      {info.inputs.map((inp) => (
        <Stack key={inp.key} gap={1}>
          <Text role="code" as="span" strong>{inp.key} <Text role="caption" as="span">{inp.type}{inp.required ? ' · required' : ''}</Text></Text>
          {inp.key === 'schema'
            ? <TextArea mono rows={4} aria-label="JSON schema" value={typeof step.inputs?.schema === 'object' ? JSON.stringify(step.inputs.schema, null, 2) : String(step.inputs?.schema ?? '')}
                placeholder='{"type":"object","properties":{…}}' onChange={(e) => useEditor.getState().setInput(step.id, 'schema', parseLiteral(e.target.value, 'object'))} />
            : <ValueInput stepId={step.id} label={inp.key} value={step.inputs?.[inp.key]} type={inp.type} lookup={lookup} onChange={(v) => useEditor.getState().setInput(step.id, inp.key, v)} />}
        </Stack>
      ))}
      <Callout kind="info">{splitLocal(step.model)
        ? `The step's text is sent to ${splitLocal(step.model)?.provider}, a provider from AI models (no tools, nothing else).`
        : 'The step\'s text is sent to Anthropic through the server\'s Claude Code login (no tools, nothing else).'}</Callout>
      <OnError step={step} />
    </>
  );
}

function ConditionFields({ step, lookup }: { step: StepDef; lookup: ActionLookup }) {
  const rules = step.rules ?? [];
  const nodes = useEditor((s) => s.nodes);
  const edges = useEditor((s) => s.edges);
  const options = useMemo(() => ctxOptions(nodes, edges, step.id, lookup), [nodes, edges, step.id, lookup]);
  const set = (next: typeof rules) => useEditor.getState().updateStep(step.id, { rules: next });
  return (
    <>
      <Segmented label="Match" value={step.match ?? 'all'} onChange={(m) => useEditor.getState().updateStep(step.id, { match: m as 'all' | 'any' })}
        options={[{ value: 'all', label: 'All rules' }, { value: 'any', label: 'Any rule' }]} />
      {rules.map((r, i) => (
        <Stack key={i} gap={2}>
          <Inline justify="between"><Text role="label" as="span">Rule {i + 1}</Text><IconButton icon="trash" size="sm" label={`Remove rule ${i + 1}`} onClick={() => set(rules.filter((_, j) => j !== i))} /></Inline>
          <Combobox label={`Value for rule ${i + 1}`} placeholder="Search ctx paths" items={options.map((o) => ({ value: o.path, label: <code>{o.path}</code>, group: o.group, hint: o.type }))}
            onSelect={(p) => set(rules.map((x, j) => (j === i ? { ...x, left: p } : x)))}
            trigger={<Button variant="outline" size="sm" full iconRight="braces">{r.left || 'Pick a value from context'}</Button>} />
          <Select label="Operator" hideLabel size="sm" value={r.op} onValueChange={(op) => set(rules.map((x, j) => (j === i ? { ...x, op: op as CondOp } : x)))}
            items={COND_OPS.map((o) => ({ value: o, label: o }))} />
          {r.op !== 'is empty' && r.op !== 'is not empty' && (
            <TextInput aria-label={`Compare with (rule ${i + 1})`} mono size="sm" value={r.right ?? ''} placeholder="value" onChange={(e) => set(rules.map((x, j) => (j === i ? { ...x, right: e.target.value } : x)))} />
          )}
        </Stack>
      ))}
      <div><Button variant="outline" size="sm" icon="plus" onClick={() => set([...rules, { left: '', op: 'equals', right: '' }])}>Add rule</Button></div>
      <Text role="caption">The true and false outputs lead to different steps. <code>ctx.steps.{step.id}.result</code> holds the outcome.</Text>
    </>
  );
}

const JSONATA_DOCS = 'https://docs.jsonata.org/overview';
const EXPR_STARTER = 'ctx.trigger';

/** A JSONata expression over the run context, with a syntax check and a ctx path picker. */
function ExpressionInput({ stepId, label, value, onChange, lookup }: {
  stepId: string; label: string; value: string; onChange: (v: string) => void; lookup: ActionLookup;
}) {
  const nodes = useEditor((s) => s.nodes);
  const edges = useEditor((s) => s.edges);
  const options = useMemo(() => ctxOptions(nodes, edges, stepId, lookup), [nodes, edges, stepId, lookup]);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => { void jsonataError(value).then((p) => { if (live) setProblem(p); }); }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [value]);
  return (
    <Stack gap={1}>
      <div className={css.valueRow}>
        <TextArea aria-label={`${label} expression`} mono rows={3} autoGrow value={value} invalid={!!problem} spellCheck={false}
          placeholder={'ctx.trigger.severity = "high" ? "#oncall" : "#alerts"'} onChange={(e) => onChange(e.target.value)} />
        <Combobox label={`Insert a ctx path into ${label}`} placeholder="Search ctx paths" emptyText="Nothing upstream yet"
          items={options.map((o) => ({ value: o.path, label: <code>{o.path}</code>, group: o.group, hint: o.type, keywords: [o.group] }))}
          onSelect={(p) => onChange(value.trim() ? `${value} ${p}` : p)}
          trigger={<IconButton icon="braces" glyph="{ }" size="sm" variant="outline" label={`Insert a ctx path into ${label}`} />} />
      </div>
      {problem
        ? <InlineStatus kind="error">{problem}</InlineStatus>
        : <Text role="caption">JSONata, evaluated against the run context. <a href={JSONATA_DOCS} target="_blank" rel="noreferrer">Syntax</a></Text>}
    </Stack>
  );
}

function TransformFields({ step, lookup }: { step: StepDef; lookup: ActionLookup }) {
  const fields = Object.entries(step.fields ?? {});
  const set = (entries: [string, Value][]) => useEditor.getState().updateStep(step.id, { fields: Object.fromEntries(entries) });
  return (
    <>
      <Text role="small" tone="fg2">Each field is a value, a ctx path (keeps its type), a text template with <code>{'{{ ctx… }}'}</code>, or a JSONata expression that can branch, fall back, filter and build objects.</Text>
      {fields.map(([name, value], i) => {
        const mode = isExpr(value) ? 'expr' : isRef(value) ? 'path' : isTemplate(value) ? 'template' : 'value';
        return (
          <Stack key={i} gap={2}>
            <Inline gap={2} align="center">
              <TextInput aria-label={`Field ${i + 1} name`} mono size="sm" value={name} onChange={(e) => set(fields.map((f, j) => (j === i ? [e.target.value.replace(/[^A-Za-z0-9_]/g, ''), f[1]] : f)))} />
              <IconButton icon="trash" size="sm" label={`Remove field ${name}`} onClick={() => set(fields.filter((_, j) => j !== i))} />
            </Inline>
            <Segmented label={`${name} kind`} size="sm" value={mode}
              onChange={(m) => set(fields.map((f, j) => (j === i ? [f[0], m === 'template' ? { $template: '' } : m === 'path' ? { $ref: 'ctx.tenant' } : m === 'expr' ? { $expr: isRef(f[1]) ? f[1].$ref : EXPR_STARTER } : ''] : f)))}
              options={[{ value: 'value', label: 'Value' }, { value: 'path', label: 'ctx path' }, { value: 'template', label: 'Template' }, { value: 'expr', label: 'Expression' }]} />
            {isExpr(value)
              ? <ExpressionInput stepId={step.id} label={name} value={value.$expr} lookup={lookup} onChange={(v) => set(fields.map((f, j) => (j === i ? [f[0], { $expr: v }] : f)))} />
              : <ValueInput stepId={step.id} label={name} value={value} type="any" lookup={lookup} allowTemplate onChange={(v) => set(fields.map((f, j) => (j === i ? [f[0], v] : f)))} />}
          </Stack>
        );
      })}
      <div><Button variant="outline" size="sm" icon="plus" onClick={() => set([...fields, [`field_${fields.length + 1}`, '']])}>Add field</Button></div>
      <OnError step={step} />
    </>
  );
}
