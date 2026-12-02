// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import type { CircuitDef } from '../lib/types';
import { computeWarnings, ctxOptions, fromFlow, newStepId, ref, stepNumbers, toFlow, typeMismatch, wouldCycle, type ActionLookup } from './circuit';

const def: CircuitDef = {
  trigger: { kind: 'manual', inputs: [{ key: 'patient_id', type: 'string', required: true }] },
  steps: [
    { id: 'read', kind: 'connector', connector_id: 'epic', action: 'read_patient', config: 'tenant_default', inputs: { resource_id: ref('ctx.trigger.patient_id') }, on_error: 'stop' },
    { id: 'check', kind: 'condition', match: 'all', rules: [{ left: 'ctx.steps.read.output.active', op: 'equals', right: 'true' }] },
    { id: 'post', kind: 'connector', connector_id: 'slack', action: 'post_message', config: 'sandbox', inputs: { channel: '#c', message: ref('ctx.steps.read.output.names') }, on_error: 'error_output' },
    { id: 'mail', kind: 'connector', connector_id: 'smtp', action: 'send_email', config: 'tenant_default', inputs: {}, on_error: 'stop' },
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
  it('makes snake_case step ids', () => {
    expect(newStepId('Post message!', new Set(['post_message']))).toBe('post_message_2');
  });
});
