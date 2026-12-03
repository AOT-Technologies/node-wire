// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import type { CircuitDef } from '../lib/types';
import { computeWarnings, ctxOptions, expressionRefs, fromFlow, ref, renameStep, stepNumbers, titleId, titleProblem, toFlow, typeMismatch, uniqueTitle, wouldCycle, type ActionLookup } from './circuit';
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
