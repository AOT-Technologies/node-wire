// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// A transform field is edited as one of two kinds: Text (a string with {{ ctx… }} placeholders) or
// Expression (JSONata). The engine still accepts every stored form (a literal, {$ref}, {$template},
// {$expr}); older forms are shown as the kind that covers them and only converted when edited.
import type { Value } from '../../lib/types';
import { isExpr, isRef, isTemplate } from '../../domain/circuit';

export type FieldKind = 'text' | 'expr';

/** Text covers plain strings and templates; Expression covers paths, JSONata and non-string values. */
export function fieldKind(v: Value): FieldKind {
  if (isTemplate(v) || typeof v === 'string' || v === undefined || v === null) return 'text';
  return 'expr';
}

/** What the editor shows for a field, in its kind. */
export function fieldSource(v: Value): string {
  if (isTemplate(v)) return v.$template;
  if (isExpr(v)) return v.$expr;
  if (isRef(v)) return v.$ref;
  if (typeof v === 'string') return v;
  if (v === undefined || v === null) return '';
  return JSON.stringify(v); // a number, boolean, list or object is also a JSONata literal
}

/** Store edited text: plain text stays a string; text with placeholders is a template. */
export const textValue = (text: string): Value => (/\{\{[^}]*\}\}/.test(text) ? { $template: text } : text);

const PLACEHOLDER = /\{\{\s*(ctx(?:\.[A-Za-z0-9_-]+|\[\d+\])*)\s*\}\}/g;

/** Text → the JSONata that builds the same string ("Hi {{ ctx.a }}" → "Hi " & ctx.a). */
export function textToExpr(text: string): string {
  const parts: string[] = [];
  let last = 0;
  for (const m of text.matchAll(PLACEHOLDER)) {
    if (m.index! > last) parts.push(JSON.stringify(text.slice(last, m.index)));
    parts.push(m[1]);
    last = m.index! + m[0].length;
  }
  if (last < text.length) parts.push(JSON.stringify(text.slice(last)));
  return parts.join(' & ') || '""';
}

/** Expression → text where that is exact (a string literal or one ctx path); else empty. */
export function exprToText(expr: string): string {
  const e = expr.trim();
  if (/^ctx(?:\.[A-Za-z0-9_-]+|\[\d+\])*$/.test(e)) return `{{ ${e} }}`;
  try {
    const parsed = JSON.parse(e);
    if (typeof parsed === 'string') return parsed;
  } catch { /* not a plain literal */ }
  return '';
}

/** A field switched to the other kind, keeping what it means where it can. */
export function switchKind(v: Value, to: FieldKind): Value {
  if (to === fieldKind(v)) return v;
  return to === 'expr' ? { $expr: textToExpr(fieldSource(v)) } : textValue(exprToText(fieldSource(v)));
}

/** What the { } picker inserts: a placeholder in text, the bare path in an expression. */
export const insertPath = (kind: FieldKind, source: string, path: string): string => {
  const piece = kind === 'text' ? `{{ ${path} }}` : path;
  return source.trim() ? `${source}${kind === 'text' ? '' : ' '}${piece}` : piece;
};
