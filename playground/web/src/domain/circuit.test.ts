// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import type { CircuitDef } from '../lib/types';
import { computeWarnings, ctxOptions, expressionRefs, fromFlow, logicKey, ref, resolveType, renameStep, stepNumbers, titleId, titleProblem, toFlow, typeMismatch, uniqueTitle, wouldCycle, type ActionLookup } from './circuit';
import { useEditor } from '../routes/circuits/editorStore';

const def: CircuitDef = {
  trigger: { kind: 'manual', inputs: [{ key: 'patient_id', type: 'string', required: true }] },
  steps: [
    { id: 'read', kind: 'connector', title: 'Read', connector_id: 'epic', action: 'read_patient', config: 'tenant_default', inputs: { resource_id: ref('ctx.trigger.patient_id') }, on_error: 'stop' },
    { id: 'check', kind: 'condition', title: 'Check', match: 'all', rules: [{ left: 'ctx.steps.read.output.active', op: 'equals', right: 'true' }] },
    { id: 'post', kind: 'connector', title: 'Post', connector_id: 'slack', action: 'post_message', config: 'sandbox', inputs: { channel: '#c', message: ref('ctx.steps.read.output.names') }, on_error: 'error_output' },
    { id: 'mail', kind: 'connector', title: 'Mail', connector_id: 'smtp', action: 'send_email', config: 'tenant_default', inputs: {}, on_error: 'stop' },
  ],
  edges: [
    { from: 'trigger', port: 'ok', to: 'read' }, { from: 'read', port: 'ok', to: 'check' },
    { from: 'check', port: 'false', to: 'mail' }, { from: 'check', port: 'true', to: 'post' },
  ],
  layout: { trigger: { x: 200, y: 0 }, read: { x: 200, y: 100 }, check: { x: 200, y: 200 }, post: { x: 100, y: 300 }, mail: { x: 300, y: 300 } },
};
const lookup: ActionLookup = (c, a) => ({
  'epic.read_patient': { inputs: [{ key: 'resource_id', type: 'string', required: true }], outputs: [{ key: 'active', type: 'boolean' }, { key: 'names', type: 'HumanName[]' }] },
  'slack.post_message': { inputs: [{ key: 'channel', type: 'string', required: true }, { key: 'message', type: 'string', required: true }], outputs: [{ key: 'ts', type: 'string' }] },
  'smtp.send_email': { inputs: [{ key: 'to', type: 'email', required: true }], outputs: [] },
} as Record<string, any>)[`${c}.${a}`];

describe('circuit domain', () => {
  const { nodes, edges } = toFlow(def);
  it('round-trips the definition', () => {
    expect(fromFlow(nodes, edges)).toEqual(def);
  });
  it('numbers steps branch by branch, true first', () => {
    expect(stepNumbers(nodes, edges)).toEqual({ trigger: 0, read: 1, check: 2, post: 3, mail: 4 });
  });
  it('refuses edges that create cycles', () => {
    expect(wouldCycle(edges, 'post', 'read')).toBe(true);
    expect(wouldCycle(edges, 'read', 'read')).toBe(true);
    expect(wouldCycle(edges, 'read', 'mail')).toBe(false);
  });
  it('offers only upstream ctx paths in the picker', () => {
    const paths = ctxOptions(nodes, edges, 'post', lookup).map((o) => o.path);
    expect(paths).toContain('ctx.trigger.patient_id');
    expect(paths).toContain('ctx.steps.read.output.names');
    expect(paths).toContain('ctx.steps.check.result');
    expect(paths.some((p) => p.includes('mail'))).toBe(false);
  });
  it('warns on type mismatches, missing inputs, configs and unconnected error outputs', () => {
    const w = computeWarnings(nodes, edges, { lookup, tenant: 'acme', configs: { epic: ['default'], slack: ['default'] }, names: { smtp: 'SMTP' } });
    expect(w.post.map((x) => x.text)).toEqual(expect.arrayContaining(['config missing: sandbox', 'message expects string, gets HumanName[]', 'error output not connected (acts like Stop)']));
    expect(w.mail.map((x) => x.text)).toEqual(expect.arrayContaining(["SMTP isn't set up for acme", '1 input missing']));
    expect(w.read).toBeUndefined();
    expect(typeMismatch('string', 'email')).toBe(false);
    expect(typeMismatch('any', 'object')).toBe(false);
  });
});

describe('step titles name the ctx path', () => {
  it('turns a title into a step id', () => {
    expect(titleId('Fetch  users!')).toBe('fetch_users');
    expect(titleId('2nd call')).toBe('s_2nd_call');
    expect(titleId('???')).toBe('');
  });
  it('numbers a title another step already has', () => {
    expect(uniqueTitle('Read patient', new Set(['read_patient', 'read_patient_2']))).toBe('Read patient 3');
    expect(uniqueTitle('Trigger', new Set())).toBe('Trigger 2');
  });
  it('requires a title, unique by id', () => {
    const { nodes } = toFlow(def);
    expect(titleProblem(nodes, 'post', '  ')).toMatch(/required/);
    expect(titleProblem(nodes, 'post', 'READ')).toMatch(/already has this title/);
    expect(titleProblem(nodes, 'post', 'Post to Slack')).toBeNull();
    const warned = computeWarnings(toFlow({ ...def, steps: def.steps.map((s) => (s.id === 'mail' ? { ...s, title: '' } : s)) }).nodes, toFlow(def).edges,
      { lookup, tenant: 'acme', configs: { epic: ['default'], slack: ['sandbox'], smtp: ['default'] }, names: {} });
    expect(warned.mail.some((w) => w.kind === 'title')).toBe(true);
  });
  it('renaming a step rewrites its edges and every ctx path that reads it', () => {
    const withTemplate: CircuitDef = { ...def, steps: [...def.steps, { id: 'note', kind: 'transform', title: 'Note', fields: { text: { $template: 'Hi {{ ctx.steps.read.output.names }} / {{ctx.steps.reader.x}}' } } }] };
    const { nodes, edges } = toFlow(withTemplate);
    const out = fromFlow(...Object.values(renameStep(nodes, edges, 'read', 'read_patient')) as [any, any]);
    expect(out.steps.map((s) => s.id)).toEqual(['read_patient', 'check', 'post', 'mail', 'note']);
    expect(out.steps[1].rules?.[0].left).toBe('ctx.steps.read_patient.output.active');
    expect(out.steps[2].inputs?.message).toEqual(ref('ctx.steps.read_patient.output.names'));
    // Only whole ids: ctx.steps.reader is another step.
    expect(out.steps[4].fields?.text).toEqual({ $template: 'Hi {{ ctx.steps.read_patient.output.names }} / {{ctx.steps.reader.x}}' });
    expect(out.edges).toContainEqual({ from: 'trigger', port: 'ok', to: 'read_patient' });
    expect(out.edges).toContainEqual({ from: 'read_patient', port: 'ok', to: 'check' });
    expect(out.layout.read_patient).toEqual({ x: 200, y: 100 });
  });
  it('the editor renames the id as the title changes, and keeps it while the title is invalid', () => {
    useEditor.getState().load({ id: 'c', name: 'C', version: 1, created_at: '', updated_at: '', step_count: 4, connectors: [], definition: def });
    useEditor.getState().select('read');
    useEditor.getState().setTitle('read', 'Read patient');
    let s = useEditor.getState();
    expect(s.selectedId).toBe('read_patient');
    expect(s.nodes.find((n) => n.id === 'post')?.data.step?.inputs?.message).toEqual(ref('ctx.steps.read_patient.output.names'));
    s.setTitle('read_patient', 'Check'); // taken by another step
    s = useEditor.getState();
    expect(s.nodes.some((n) => n.id === 'read_patient' && n.data.step?.title === 'Check')).toBe(true);
    s.setTitle('read_patient', '');
    expect(useEditor.getState().nodes.some((n) => n.id === 'read_patient')).toBe(true);
  });
  it('new steps get a unique title and the id it implies', () => {
    useEditor.getState().load({ id: 'c', name: 'C', version: 1, created_at: '', updated_at: '', step_count: 4, connectors: [], definition: def });
    const a = useEditor.getState().addStep({ kind: 'connector', connector_id: 'http_generic', action: 'request' });
    const b = useEditor.getState().addStep({ kind: 'connector', connector_id: 'http_generic', action: 'request' });
    const titles = useEditor.getState().nodes.filter((n) => [a, b].includes(n.id)).map((n) => [n.id, n.data.step?.title]);
    expect(titles).toEqual([['request', 'Request'], ['request_2', 'Request 2']]);
  });
});

describe('JSONata transform fields', () => {
  it('reads the steps and trigger inputs an expression uses', () => {
    expect(expressionRefs('ctx.trigger.sev = "high" ? ctx.steps.read.output.items[on].email : ctx.tenant'))
      .toEqual(['ctx.trigger.sev', 'ctx.steps.read', 'ctx.tenant']);
  });
  it('warns when an expression reads a step that is not upstream, and renames follow into it', () => {
    const steps = [...def.steps, { id: 'shape', kind: 'transform' as const, title: 'Shape', fields: { a: { $expr: 'ctx.steps.mail.x & ctx.steps.read.output.active' } } }];
    const withShape: CircuitDef = { ...def, steps, edges: [...def.edges, { from: 'read', port: 'ok', to: 'shape' }] };
    const { nodes, edges } = toFlow(withShape);
    const w = computeWarnings(nodes, edges, { lookup, tenant: 'acme', configs: { epic: ['default'], slack: ['sandbox'], smtp: ['default'] }, names: {} });
    expect(w.shape.map((x) => x.text)).toContain('a: mail is not upstream');
    const out = fromFlow(...Object.values(renameStep(nodes, edges, 'read', 'read_patient')) as [any, any]);
    expect(out.steps.find((s) => s.id === 'shape')?.fields?.a).toEqual({ $expr: 'ctx.steps.mail.x & ctx.steps.read_patient.output.active' });
  });
});

describe('logicKey: does a run still describe the canvas?', () => {
  const key = logicKey(def);
  it('ignores layout, key order, and the order steps and edges were added in', () => {
    const shuffled: CircuitDef = {
      layout: { read: { x: 9, y: 9 } },
      edges: [...def.edges].reverse(),
      steps: [...def.steps].reverse().map((s) => Object.fromEntries(Object.entries(s).reverse()) as typeof s),
      trigger: def.trigger,
    };
    expect(logicKey(shuffled)).toBe(key);
    expect(logicKey(fromFlow(...Object.values(toFlow(def)) as [any, any]))).toBe(key);
  });
  it('changes when a step, an edge or a run input changes', () => {
    expect(logicKey({ ...def, steps: def.steps.map((s) => (s.id === 'mail' ? { ...s, config: 'other' } : s)) })).not.toBe(key);
    expect(logicKey({ ...def, edges: def.edges.slice(1) })).not.toBe(key);
    expect(logicKey({ ...def, trigger: { kind: 'manual', inputs: [] } })).not.toBe(key);
  });
});

describe('ctx.error: the latest failure, for steps an error output leads to', () => {
  const d: CircuitDef = {
    trigger: { kind: 'manual', inputs: [] },
    steps: [
      { id: 'a', kind: 'connector', title: 'A', connector_id: 'slack', action: 'post_message', inputs: {}, on_error: 'error_output' },
      { id: 'b', kind: 'connector', title: 'B', connector_id: 'slack', action: 'post_message', inputs: {}, on_error: 'error_output' },
      { id: 'handle', kind: 'transform', title: 'Handle', fields: { line: { $template: '{{ ctx.error.step }}: {{ ctx.error.message }}' } } },
      { id: 'after', kind: 'transform', title: 'After', fields: { code: { $expr: 'ctx.error.code' } } },
      { id: 'happy', kind: 'transform', title: 'Happy', fields: { code: ref('ctx.error.code') } },
    ],
    edges: [
      { from: 'trigger', port: 'ok', to: 'a' }, { from: 'a', port: 'ok', to: 'b' },
      { from: 'a', port: 'error', to: 'handle' }, { from: 'b', port: 'error', to: 'handle' },
      { from: 'handle', port: 'ok', to: 'after' }, { from: 'b', port: 'ok', to: 'happy' },
    ],
    layout: {},
  };
  const { nodes, edges } = toFlow(d);
  const paths = (id: string) => ctxOptions(nodes, edges, id, lookup).map((o) => o.path);
  it('is offered in the picker only after an error output', () => {
    expect(paths('handle')).toEqual(expect.arrayContaining(['ctx.error.step', 'ctx.error.code', 'ctx.error.message']));
    expect(paths('after')).toContain('ctx.error.code');
    expect(paths('happy').some((p) => p.startsWith('ctx.error'))).toBe(false);
  });
  it('is read by expressions and typed as text', () => {
    expect(expressionRefs('ctx.error.code & "!"')).toEqual(['ctx.error']);
    expect(resolveType(nodes, 'ctx.error.message', lookup)).toBe('string');
  });
  it('is flagged where no error output leads', () => {
    const w = computeWarnings(nodes, edges, { lookup, tenant: 'acme', configs: { slack: ['default'] }, names: {} });
    const refs = (id: string) => (w[id] ?? []).filter((x) => x.kind === 'ref').map((x) => x.text);
    expect(refs('handle')).toEqual([]);
    expect(refs('after')).toEqual([]);
    expect(refs('happy')).toEqual(['code: no error output leads here']);
  });
});

describe('LLM steps: a prompt over ctx', () => {
  const d: CircuitDef = {
    trigger: { kind: 'manual', inputs: [{ key: 'note', type: 'string', required: false }] },
    steps: [
      { id: 'read', kind: 'transform', title: 'Read', fields: { name: 'Ada' } },
      { id: 'ask', kind: 'llm', title: 'Ask', model: 'claude/sonnet', prompt: 'Greet {{ ctx.steps.read.output.name }} about {{ ctx.trigger.note }}.', reply: 'json' },
      { id: 'blank', kind: 'llm', title: 'Blank', prompt: ' ', reply: 'text' },
      { id: 'use', kind: 'transform', title: 'Use', fields: { a: ref('ctx.steps.ask.output.data') } },
    ],
    edges: [{ from: 'trigger', port: 'ok', to: 'read' }, { from: 'read', port: 'ok', to: 'ask' }, { from: 'ask', port: 'ok', to: 'use' }, { from: 'trigger', port: 'ok', to: 'blank' }],
    layout: {},
  };
  const { nodes, edges } = toFlow(d);
  it('offers output.text or output.data, by reply', () => {
    const paths = ctxOptions(nodes, edges, 'use', lookup).map((o) => o.path);
    expect(paths).toContain('ctx.steps.ask.output.data');
    expect(paths).not.toContain('ctx.steps.ask.output.text');
  });
  it('flags an empty prompt and checks the prompt\'s placeholders', () => {
    const w = computeWarnings(nodes, edges, { lookup, tenant: 'acme', configs: {}, names: {} });
    expect(w.blank?.map((x) => x.text)).toContain('write a prompt');
    expect(w.ask).toBeUndefined();
    const moved = computeWarnings(nodes, edges.filter((e) => e.target !== 'ask').concat({ ...edges[0], id: 'x', target: 'ask' }), { lookup, tenant: 'acme', configs: {}, names: {} });
    expect(moved.ask?.map((x) => x.text)).toContain('prompt: read is not upstream');
  });
  it('rewrites the prompt when a step is renamed', () => {
    const out = fromFlow(...Object.values(renameStep(nodes, edges, 'read', 'fetch')) as [any, any]);
    expect(out.steps.find((s) => s.id === 'ask')?.prompt).toBe('Greet {{ ctx.steps.fetch.output.name }} about {{ ctx.trigger.note }}.');
  });
});
