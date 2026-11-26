// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// JSON-schema helpers for schema-driven inputs (Try it, Run dialog, step inspector).
import type { JsonSchema } from '../../lib/types';

export type FieldKind = 'string' | 'number' | 'integer' | 'boolean' | 'enum' | 'json';
export interface SchemaField {
  key: string; label: string; kind: FieldKind; type: string; required: boolean;
  description?: string; options?: string[]; default?: unknown;
}

function deref(node: JsonSchema, root: JsonSchema, depth = 0): JsonSchema {
  if (!node || depth > 8) return node ?? {};
  if (typeof node.$ref === 'string' && node.$ref.startsWith('#/')) {
    const target = node.$ref.slice(2).split('/').reduce<any>((o, k) => o?.[k], root);
    return deref({ ...target, ...node, $ref: undefined }, root, depth + 1);
  }
  for (const key of ['anyOf', 'oneOf'] as const) {
    const opts = node[key] as JsonSchema[] | undefined;
    if (Array.isArray(opts)) {
      const nonNull = opts.filter((o) => o?.type !== 'null');
      if (nonNull.length === 1) return deref({ ...nonNull[0], description: node.description ?? nonNull[0].description, title: node.title ?? nonNull[0].title, default: node.default }, root, depth + 1);
    }
  }
  return node;
}

/** A short type label for warnings and chips (`string`, `number`, `Patient[]`, `object`, `any`). */
export function typeLabel(node: JsonSchema, root: JsonSchema = node): string {
  const n = deref(node, root);
  if (Array.isArray(n.enum)) return 'string';
  if (n.type === 'array') return `${typeLabel(n.items ?? {}, root)}[]`;
  if (n.type === 'integer') return 'number';
  if (typeof n.type === 'string') return n.type;
  if (n.properties) return 'object';
  return 'any';
}

export function humanLabel(key: string, title?: string): string {
  if (title && title.toLowerCase().replace(/\s+/g, '_') !== key.toLowerCase()) return title;
  const s = key.replace(/[_-]+/g, ' ').trim();
  return s ? s[0].toUpperCase() + s.slice(1) : key;
}

export function schemaFields(schema: JsonSchema | undefined): SchemaField[] {
  if (!schema) return [];
  const root = schema;
  const top = deref(schema, root);
  const required = new Set<string>(top.required ?? []);
  return Object.entries<JsonSchema>(top.properties ?? {}).map(([key, raw]) => {
    const n = deref(raw, root);
    let kind: FieldKind = 'json';
    if (Array.isArray(n.enum) && n.enum.every((v: unknown) => typeof v === 'string')) kind = 'enum';
    else if (n.type === 'string') kind = 'string';
    else if (n.type === 'integer') kind = 'integer';
    else if (n.type === 'number') kind = 'number';
    else if (n.type === 'boolean') kind = 'boolean';
    return {
      key, label: humanLabel(key, n.title), kind, type: typeLabel(raw, root), required: required.has(key),
      description: n.description, options: kind === 'enum' ? n.enum : undefined, default: n.default,
    };
  });
}

export type FormValues = Record<string, string | boolean>;

/** Form values → a payload: numbers parsed, JSON fields parsed, empty values omitted. */
export function toPayload(fields: SchemaField[], values: FormValues): { payload: Record<string, unknown>; errors: Record<string, string> } {
  const payload: Record<string, unknown> = {};
  const errors: Record<string, string> = {};
  for (const f of fields) {
    const v = values[f.key];
    if (v === undefined || v === '') {
      if (f.required && f.kind !== 'boolean') errors[f.key] = 'Required';
      continue;
    }
    if (f.kind === 'boolean') { payload[f.key] = Boolean(v); continue; }
    const s = String(v);
    if (f.kind === 'integer' || f.kind === 'number') {
      const n = Number(s);
      if (Number.isNaN(n) || (f.kind === 'integer' && !Number.isInteger(n))) errors[f.key] = `Expects ${f.kind === 'integer' ? 'a whole number' : 'a number'}`;
      else payload[f.key] = n;
    } else if (f.kind === 'json') {
      try { payload[f.key] = JSON.parse(s); } catch { errors[f.key] = 'Expects JSON'; }
    } else payload[f.key] = s;
  }
  return { payload, errors };
}
