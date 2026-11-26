// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import { schemaFields, toPayload, typeLabel } from './schema';

const schema = {
  type: 'object',
  required: ['channel', 'count'],
  $defs: { Name: { type: 'object', properties: { family: { type: 'string' } } } },
  properties: {
    channel: { type: 'string', description: 'Where to post' },
    count: { type: 'integer' },
    loud: { type: 'boolean' },
    kind: { enum: ['a', 'b'] },
    names: { anyOf: [{ type: 'array', items: { $ref: '#/$defs/Name' } }, { type: 'null' }], title: 'Names' },
  },
};

describe('schema-driven inputs', () => {
  it('derives fields with kinds, types and required flags', () => {
    const f = schemaFields(schema);
    expect(f.map((x) => [x.key, x.kind, x.required])).toEqual([
      ['channel', 'string', true], ['count', 'integer', true], ['loud', 'boolean', false], ['kind', 'enum', false], ['names', 'json', false],
    ]);
    expect(f[4].type).toBe('object[]');
    expect(typeLabel({ type: 'integer' })).toBe('number');
  });
  it('builds a payload without coercing past the schema and reports errors', () => {
    const f = schemaFields(schema);
    expect(toPayload(f, { channel: '#c', count: '3', names: '[{"family":"X"}]', loud: true })).toEqual({
      payload: { channel: '#c', count: 3, names: [{ family: 'X' }], loud: true }, errors: {},
    });
    expect(toPayload(f, { count: '1.5', names: '{' }).errors).toEqual({ channel: 'Required', count: 'Expects a whole number', names: 'Expects JSON' });
  });
});
