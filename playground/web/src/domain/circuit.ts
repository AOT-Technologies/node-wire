// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Circuit logic for the editor: React Flow ↔ definition, graph helpers, numbering, ctx options,
// type warnings and config warnings. Mirrors playground/engine/model.py where they overlap.
import type { Edge, Node } from '@xyflow/react';
import type { CircuitDef, Port, StepDef, TriggerInput, Value } from '../lib/types';

export const TRIGGER = 'trigger';
export const TENANT_DEFAULT = 'tenant_default';
export const NODE_W = 200;
export const NODE_H = 76;
export const COND_OPS = ['equals', 'not equals', 'is empty', 'is not empty', 'greater than', 'contains'] as const;

export type StepData = { step: StepDef | null; inputs?: TriggerInput[] }; // step null = the trigger
export type StepNode = Node<StepData, 'step'>;
export type StepEdge = Edge<Record<string, never>, 'step'>;

// ---- values -----------------------------------------------------------------------------
export const isRef = (v: Value): v is { $ref: string } => !!v && typeof v === 'object' && !Array.isArray(v) && typeof (v as any).$ref === 'string' && Object.keys(v as object).length === 1;
export const isTemplate = (v: Value): v is { $template: string } => !!v && typeof v === 'object' && !Array.isArray(v) && typeof (v as any).$template === 'string' && Object.keys(v as object).length === 1;
/** A transform field written in JSONata; it sees the run context as `ctx`. */
export const isExpr = (v: Value): v is { $expr: string } => !!v && typeof v === 'object' && !Array.isArray(v) && typeof (v as any).$expr === 'string' && Object.keys(v as object).length === 1;
export const ref = (path: string) => ({ $ref: path });
export function refStep(path: string): string | null {
  const m = /^ctx\.steps\.([A-Za-z0-9_]+)/.exec(path);
  return m ? m[1] : null;
}
export function templatePaths(t: string): string[] {
  return [...t.matchAll(/\{\{\s*(ctx(?:\.[A-Za-z0-9_-]+|\[\d+\])*)\s*\}\}/g)].map((m) => m[1]);
}
/** The ctx paths an expression reads, cut to the step or trigger input (mirrors expression_refs). */
export function expressionRefs(expr: string): string[] {
  return [...expr.matchAll(/\bctx\.(steps\.[A-Za-z0-9_]+|trigger\.[A-Za-z0-9_]+|tenant|error)\b/g)].map((m) => `ctx.${m[1]}`);
}
/** `ctx.error` (the run's latest failure) or a path inside it. */
export const isErrorPath = (path: string) => path === 'ctx.error' || path.startsWith('ctx.error.') || path.startsWith('ctx.error[');
export function valueRefs(v: Value): string[] {
  if (isRef(v)) return [v.$ref];
  if (isTemplate(v)) return templatePaths(v.$template);
  if (isExpr(v)) return expressionRefs(v.$expr);
  return [];
}
export function stepRefs(s: StepDef): { field: string; path: string }[] {
  const out: { field: string; path: string }[] = [];
  for (const [k, v] of Object.entries(s.inputs ?? {})) for (const p of valueRefs(v)) out.push({ field: k, path: p });
  for (const [k, v] of Object.entries(s.fields ?? {})) for (const p of valueRefs(v)) out.push({ field: k, path: p });
  (s.rules ?? []).forEach((r, i) => { if (r.left) out.push({ field: `rule ${i + 1}`, path: r.left }); });
  if (s.prompt) for (const p of templatePaths(s.prompt)) out.push({ field: 'prompt', path: p });
  return out;
}

// ---- definition ↔ React Flow ------------------------------------------------------------
export function edgeId(source: string, port: string, target: string) { return `${source}:${port}->${target}`; }

export function toFlow(def: CircuitDef): { nodes: StepNode[]; edges: StepEdge[] } {
  const pos = (id: string, i: number) => def.layout?.[id] ?? { x: 240, y: 40 + i * 120 };
  const nodes: StepNode[] = [
    { id: TRIGGER, type: 'step', position: pos(TRIGGER, 0), data: { step: null, inputs: def.trigger.inputs }, deletable: false },
    ...def.steps.map((s, i) => ({ id: s.id, type: 'step' as const, position: pos(s.id, i + 1), data: { step: s } })),
  ];
  const edges: StepEdge[] = def.edges.map((e) => ({ id: edgeId(e.from, e.port, e.to), source: e.from, target: e.to, sourceHandle: e.port, targetHandle: 'in', type: 'step' }));
  return { nodes, edges };
}

export function fromFlow(nodes: StepNode[], edges: StepEdge[]): CircuitDef {
  const trigger = nodes.find((n) => n.id === TRIGGER);
  return {
    trigger: { kind: 'manual', inputs: trigger?.data.inputs ?? [] },
    steps: nodes.filter((n) => n.data.step).map((n) => n.data.step!),
    edges: edges.map((e) => ({ from: e.source, port: (e.sourceHandle ?? 'ok') as Port, to: e.target })),
    layout: Object.fromEntries(nodes.map((n) => [n.id, { x: Math.round(n.position.x), y: Math.round(n.position.y) }])),
  };
}

/** JSON with sorted object keys, so two equal values always give the same string. */
function stableJson(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(stableJson).join(',')}]`;
  if (v && typeof v === 'object') {
    const entries = Object.entries(v).filter(([, x]) => x !== undefined).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    return `{${entries.map(([k, x]) => `${JSON.stringify(k)}:${stableJson(x)}`).join(',')}}`;
  }
  return JSON.stringify(v ?? null);
}

/**
 * What a run depends on: trigger, steps and edges, ignoring layout and the order steps and edges
 * were added in. Two definitions with the same key run the same way.
 */
export function logicKey(def: CircuitDef): string {
  const byId = <T,>(xs: T[], id: (x: T) => string) => [...xs].sort((a, b) => (id(a) < id(b) ? -1 : id(a) > id(b) ? 1 : 0));
  return stableJson({
    trigger: def.trigger,
    steps: byId(def.steps, (s) => s.id),
    edges: byId(def.edges, (e) => `${e.from}\u0000${e.port}\u0000${e.to}`),
  });
}

// ---- graph ------------------------------------------------------------------------------
type E = { source: string; target: string; sourceHandle?: string | null };
export const incoming = <T extends E>(edges: T[], id: string) => edges.filter((e) => e.target === id);
export const outgoing = <T extends E>(edges: T[], id: string) => edges.filter((e) => e.source === id);

export function ancestors(edges: E[], id: string): Set<string> {
  const out = new Set<string>(); const stack = [id];
  while (stack.length) { const cur = stack.pop()!; for (const e of edges) if (e.target === cur && !out.has(e.source)) { out.add(e.source); stack.push(e.source); } }
  return out;
}
export function descendants(edges: E[], id: string): Set<string> {
  const out = new Set<string>(); const stack = [id];
  while (stack.length) { const cur = stack.pop()!; for (const e of edges) if (e.source === cur && !out.has(e.target)) { out.add(e.target); stack.push(e.target); } }
  return out;
}
/** Steps a failure can lead to: each error edge's target and everything after it (mirrors engine Graph.after_error). */
export function afterError(edges: E[]): Set<string> {
  const out = new Set<string>();
  for (const e of edges) {
    if (e.sourceHandle !== 'error' || out.has(e.target)) continue;
    out.add(e.target);
    for (const d of descendants(edges, e.target)) out.add(d);
  }
  return out;
}
/** What `ctx.error` holds: the failed step's id plus its node-wire error. */
export const ERROR_FIELDS = ['step', 'code', 'category', 'message', 'vendor_code'] as const;
/** The editor refuses an edge that would create a cycle (or a self-loop). */
export const wouldCycle = (edges: E[], source: string, target: string) => source === target || descendants(edges, target).has(source);

const PORT_RANK: Record<string, number> = { ok: 0, true: 0, false: 1, error: 2 };
/** Topological order that follows a branch to its end before the next (true first), 1..N. */
export function topoOrder(nodes: { id: string; position: { x: number; y: number } }[], edges: E[]): string[] {
  const indeg = new Map(nodes.map((n) => [n.id, 0]));
  for (const e of edges) indeg.set(e.target, (indeg.get(e.target) ?? 0) + 1);
  const pos = new Map(nodes.map((n) => [n.id, n.position]));
  const roots = nodes.filter((n) => (indeg.get(n.id) ?? 0) === 0 && n.id !== TRIGGER).map((n) => n.id)
    .sort((a, b) => (pos.get(b)!.y - pos.get(a)!.y) || (pos.get(b)!.x - pos.get(a)!.x));
  const stack = nodes.some((n) => n.id === TRIGGER) ? [...roots, TRIGGER] : roots;
  const order: string[] = [];
  while (stack.length) {
    const cur = stack.pop()!;
    order.push(cur);
    const outs = edges.filter((e) => e.source === cur)
      .sort((a, b) => (PORT_RANK[a.sourceHandle ?? 'ok'] - PORT_RANK[b.sourceHandle ?? 'ok']) || ((pos.get(a.target)?.x ?? 0) - (pos.get(b.target)?.x ?? 0)));
    const ready: string[] = [];
    for (const e of outs) { const d = (indeg.get(e.target) ?? 0) - 1; indeg.set(e.target, d); if (d === 0) ready.push(e.target); }
    for (let i = ready.length - 1; i >= 0; i--) stack.push(ready[i]);
  }
  return order;
}
/** Step numbers as shown in the run panel ("Step 5"): trigger is 0. */
export function stepNumbers(nodes: StepNode[], edges: StepEdge[]): Record<string, number> {
  return Object.fromEntries(topoOrder(nodes, edges).map((id, i) => [id, i]));
}

// ---- titles and step ids ----------------------------------------------------------------
// A step's id is its title in snake_case ("Fetch users" → ctx.steps.fetch_users). Titles are
// required and unique (by id). Mirrors engine.model.title_id / rename_steps.

/** The step id a title gives ('' when it has no letters or digits). */
export function titleId(title: string): string {
  return title.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').replace(/^(\d)/, 's_$1').slice(0, 48).replace(/_+$/, '');
}

/** `base`, or `base 2`, `base 3`… : the first title whose id no other step has. */
export function uniqueTitle(base: string, existing: Set<string>): string {
  let title = base; let n = 2;
  while (!titleId(title) || existing.has(titleId(title)) || titleId(title) === TRIGGER) title = `${base} ${n++}`;
  return title;
}

/** Why a step can't have this title (null when it can). */
export function titleProblem(nodes: StepNode[], stepId: string, title: string | undefined): string | null {
  const t = (title ?? '').trim();
  if (!t) return 'A title is required: it names the step in ctx paths.';
  const id = titleId(t);
  if (!id) return 'Use at least one letter or digit.';
  if (id === TRIGGER) return '"Trigger" is reserved.';
  if (nodes.some((n) => n.id !== stepId && n.id === id)) return `Another step already has this title (ctx.steps.${id}).`;
  return null;
}

/** Rewrite every ctx path that reads a renamed step. */
function renamePath(path: string, from: string, to: string): string {
  return path.replace(/(ctx\.steps\.)([A-Za-z0-9_]+)/g, (m, head: string, id: string) => (id === from ? head + to : m));
}
function renameValue(v: Value, from: string, to: string): Value {
  if (isRef(v)) return { $ref: renamePath(v.$ref, from, to) };
  if (isTemplate(v)) return { $template: renamePath(v.$template, from, to) };
  if (isExpr(v)) return { $expr: renamePath(v.$expr, from, to) };
  return v;
}
function renameInStep(s: StepDef, from: string, to: string): StepDef {
  const map = (o?: Record<string, Value>) => o && Object.fromEntries(Object.entries(o).map(([k, v]) => [k, renameValue(v, from, to)]));
  return {
    ...s,
    id: s.id === from ? to : s.id,
    ...(s.inputs ? { inputs: map(s.inputs) } : {}),
    ...(s.fields ? { fields: map(s.fields) } : {}),
    ...(s.rules ? { rules: s.rules.map((r) => ({ ...r, left: renamePath(r.left ?? '', from, to) })) } : {}),
    ...(s.prompt ? { prompt: renamePath(s.prompt, from, to) } : {}),
  };
}

/** Rename a step's id on the canvas: the node, its edges and every ctx path that reads it. */
export function renameStep(nodes: StepNode[], edges: StepEdge[], from: string, to: string): { nodes: StepNode[]; edges: StepEdge[] } {
  return {
    nodes: nodes.map((n) => {
      const step = n.data.step ? renameInStep(n.data.step, from, to) : null;
      return { ...n, id: n.id === from ? to : n.id, data: { ...n.data, step } };
    }),
    edges: edges.map((e) => {
      if (e.source !== from && e.target !== from) return e;
      const source = e.source === from ? to : e.source;
      const target = e.target === from ? to : e.target;
      return { ...e, id: edgeId(source, e.sourceHandle ?? 'ok', target), source, target };
    }),
  };
}

// ---- types + ctx options ----------------------------------------------------------------
export interface FieldInfo { key: string; type: string; required?: boolean }
export interface ActionInfo { inputs: FieldInfo[]; outputs: FieldInfo[] }
export type ActionLookup = (connectorId: string, action: string) => ActionInfo | undefined;
export interface CtxOption { path: string; type: string; group: string }

/** What one circuit may hold (mirrors engine.model.LIMITS): the server refuses saves over these. */
export const LIMITS = { title: 120, prompt: 8_000, string: 20_000, expression: 10_000 } as const;

/** An LLM step's output: the reply as text, or parsed from JSON. */
export const LLM_REPLIES: Record<'text' | 'json', ActionInfo> = {
  text: { inputs: [], outputs: [{ key: 'text', type: 'string' }] },
  json: { inputs: [], outputs: [{ key: 'data', type: 'any' }] },
};

export function actionInfo(s: StepDef | null, lookup: ActionLookup): ActionInfo | undefined {
  if (!s) return undefined;
  if (s.kind === 'llm') return LLM_REPLIES[s.reply === 'json' ? 'json' : 'text'];
  if (s.kind === 'connector' && s.connector_id && s.action) return lookup(s.connector_id, s.action);
  return undefined;
}

const STRINGISH = new Set(['string', 'date', 'email', 'url']);
export function typeMismatch(inputType: string, sourceType: string): boolean {
  if (inputType === 'any' || sourceType === 'any') return false;
  if (inputType === sourceType) return false;
  if (STRINGISH.has(inputType) && STRINGISH.has(sourceType)) return false;
  if (STRINGISH.has(inputType) && (sourceType.endsWith('[]') || sourceType === 'object' || sourceType === 'boolean' || sourceType === 'number')) return true;
  if (inputType === 'number' && sourceType !== 'number') return true;
  if (inputType === 'boolean' && sourceType !== 'boolean') return true;
  if (inputType === 'object' && sourceType.endsWith('[]')) return true;
  if (inputType.endsWith('[]') && !sourceType.endsWith('[]')) return true;
  return false;
}

export function ctxOptions(nodes: StepNode[], edges: StepEdge[], id: string, lookup: ActionLookup): CtxOption[] {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const out: CtxOption[] = [{ path: 'ctx.tenant', type: 'string', group: 'Run' }];
  if (afterError(edges).has(id)) for (const k of ERROR_FIELDS) out.push({ path: `ctx.error.${k}`, type: 'string', group: 'Error' });
  const ups = ancestors(edges, id);
  for (const uid of topoOrder(nodes, edges).filter((x) => ups.has(x))) {
    const n = byId.get(uid);
    if (!n) continue;
    if (uid === TRIGGER) {
      for (const i of n.data.inputs ?? []) out.push({ path: `ctx.trigger.${i.key}`, type: i.type || 'string', group: 'Trigger' });
      continue;
    }
    const s = n.data.step!;
    out.push({ path: `ctx.steps.${uid}.status`, type: 'string', group: uid });
    if (s.kind === 'condition') { out.push({ path: `ctx.steps.${uid}.result`, type: 'boolean', group: uid }); continue; }
    out.push({ path: `ctx.steps.${uid}.output`, type: 'object', group: uid });
    if (s.kind === 'transform') {
      for (const f of Object.keys(s.fields ?? {})) out.push({ path: `ctx.steps.${uid}.output.${f}`, type: 'any', group: uid });
    } else {
      for (const o of actionInfo(s, lookup)?.outputs ?? []) out.push({ path: `ctx.steps.${uid}.output.${o.key}`, type: o.type, group: uid });
    }
    if (s.on_error === 'error_output') {
      for (const k of ['code', 'category', 'message']) out.push({ path: `ctx.steps.${uid}.error.${k}`, type: 'string', group: uid });
    }
  }
  return out;
}

export function resolveType(nodes: StepNode[], path: string, lookup: ActionLookup): string | null {
  if (path === 'ctx.tenant') return 'string';
  if (isErrorPath(path)) return path === 'ctx.error' ? 'object' : 'string';
  const trig = /^ctx\.trigger\.([^.[]+)$/.exec(path);
  if (trig) return nodes.find((n) => n.id === TRIGGER)?.data.inputs?.find((i) => i.key === trig[1])?.type ?? 'string';
  const m = /^ctx\.steps\.([^.]+)\.(output|result|status|error)(?:\.([^.[]+))?$/.exec(path);
  if (!m) return null;
  const n = nodes.find((x) => x.id === m[1]);
  if (!n?.data.step) return null;
  if (m[2] === 'result') return 'boolean';
  if (m[2] === 'status' || m[2] === 'error') return m[3] ? 'string' : 'object';
  if (!m[3]) return 'object';
  if (n.data.step.kind === 'transform') return 'any';
  return actionInfo(n.data.step, lookup)?.outputs.find((o) => o.key === m[3])?.type ?? null;
}

// ---- warnings ---------------------------------------------------------------------------
export type WarnKind = 'title' | 'config' | 'setup' | 'inputs' | 'type' | 'action' | 'errout' | 'ref' | 'edge';
export interface Warning { kind: WarnKind; text: string; field?: string }
export interface WarnContext {
  lookup: ActionLookup;
  tenant: string;
  /** connector id → the tenant's config names (absent = not set up). */
  configs: Record<string, string[]>;
  names: Record<string, string>;
}
export const HARD: WarnKind[] = ['title', 'config', 'setup', 'inputs', 'action', 'errout'];

export function computeWarnings(nodes: StepNode[], edges: StepEdge[], ctx: WarnContext): Record<string, Warning[]> {
  const out: Record<string, Warning[]> = {};
  const handlers = afterError(edges);
  for (const n of nodes) {
    const s = n.data.step;
    if (!s) continue;
    const w: Warning[] = [];
    const titleIssue = titleProblem(nodes, n.id, s.title);
    if (titleIssue) w.push({ kind: 'title', text: titleIssue });
    if (!incoming(edges, n.id).length) w.push({ kind: 'edge', text: 'not connected: never runs' });
    if (s.kind === 'connector') {
      const have = ctx.configs[s.connector_id ?? ''] ?? [];
      const name = ctx.names[s.connector_id ?? ''] ?? s.connector_id;
      if (!have.length) w.push({ kind: 'setup', text: `${name} isn't set up for ${ctx.tenant}` });
      else if (s.config && s.config !== TENANT_DEFAULT && !have.includes(s.config)) w.push({ kind: 'config', text: `config missing: ${s.config}` });
      if (!s.action) w.push({ kind: 'action', text: 'choose an action' });
    }
    if (s.kind === 'llm' && !s.prompt?.trim()) w.push({ kind: 'action', text: 'write a prompt' });
    const info = actionInfo(s, ctx.lookup);
    const ups = ancestors(edges, n.id);
    if (info) {
      const missing = info.inputs.filter((i) => i.required && (s.inputs?.[i.key] === undefined || s.inputs?.[i.key] === '' || s.inputs?.[i.key] === null)).length;
      if (missing) w.push({ kind: 'inputs', text: `${missing} input${missing === 1 ? '' : 's'} missing` });
    }
    for (const { field, path } of stepRefs(s)) {
      const target = refStep(path);
      if (target && !ups.has(target)) { w.push({ kind: 'ref', field, text: `${field}: ${target} is not upstream` }); continue; }
      if (isErrorPath(path) && !handlers.has(n.id)) { w.push({ kind: 'ref', field, text: `${field}: no error output leads here` }); continue; }
      const input = info?.inputs.find((i) => i.key === field);
      const t = resolveType(nodes, path, ctx.lookup);
      if (input && t && typeMismatch(input.type, t)) w.push({ kind: 'type', field, text: `${field} expects ${input.type}, gets ${t}` });
    }
    if ((s.kind === 'connector' || s.kind === 'llm' || s.kind === 'transform') && s.on_error === 'error_output' && !outgoing(edges, n.id).some((e) => e.sourceHandle === 'error')) {
      w.push({ kind: 'errout', text: 'error output not connected (acts like Stop)' });
    }
    if (w.length) out[n.id] = w;
  }
  return out;
}

export const configWarnCount = (w: Record<string, Warning[]>) => Object.values(w).filter((ws) => ws.some((x) => x.kind === 'config' || x.kind === 'setup')).length;

/** What makes a step "unchanged" for retry reuse (mirrors engine.model.signature). */
export function signature(s: StepDef): string {
  const { kind, connector_id, action, config, inputs, model, rules, match, fields, prompt, reply, schema } = s;
  return JSON.stringify([kind, connector_id, action, config, inputs, model, rules, match, fields, prompt, reply, schema]);
}
