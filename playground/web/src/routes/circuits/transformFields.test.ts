// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import { exprToText, fieldKind, fieldSource, insertPath, switchKind, textToExpr, textValue } from './transformFields';

describe('transform field kinds', () => {
  it('shows every stored form as Text or Expression', () => {
    expect([fieldKind('hi'), fieldSource('hi')]).toEqual(['text', 'hi']);
    expect([fieldKind({ $template: 'Hi {{ ctx.a }}' }), fieldSource({ $template: 'Hi {{ ctx.a }}' })]).toEqual(['text', 'Hi {{ ctx.a }}']);
    expect([fieldKind({ $ref: 'ctx.steps.x.output' }), fieldSource({ $ref: 'ctx.steps.x.output' })]).toEqual(['expr', 'ctx.steps.x.output']);
    expect([fieldKind({ $expr: '$count(ctx.a)' }), fieldSource({ $expr: '$count(ctx.a)' })]).toEqual(['expr', '$count(ctx.a)']);
    expect([fieldKind(3), fieldSource(3)]).toEqual(['expr', '3']);
    expect([fieldKind({ a: 1 }), fieldSource({ a: 1 })]).toEqual(['expr', '{"a":1}']);
    expect(fieldKind('')).toBe('text');
  });
  it('stores text as a plain string unless it has placeholders', () => {
    expect(textValue('plain')).toBe('plain');
    expect(textValue('Hi {{ ctx.a }}')).toEqual({ $template: 'Hi {{ ctx.a }}' });
  });
  it('converts between kinds without changing the result where it can', () => {
    expect(textToExpr('Hi {{ ctx.a }}!')).toBe('"Hi " & ctx.a & "!"');
    expect(textToExpr('{{ ctx.a }}')).toBe('ctx.a');
    expect(textToExpr('')).toBe('""');
    expect(exprToText('ctx.steps.x.output')).toBe('{{ ctx.steps.x.output }}');
    expect(exprToText('"done"')).toBe('done');
    expect(exprToText('$count(ctx.a)')).toBe('');
    expect(switchKind({ $ref: 'ctx.a' }, 'text')).toEqual({ $template: '{{ ctx.a }}' });
    expect(switchKind('hello', 'expr')).toEqual({ $expr: '"hello"' });
    expect(switchKind('hello', 'text')).toBe('hello');
  });
  it('inserts a picked path in the kind\'s own syntax', () => {
    expect(insertPath('text', 'Hi ', 'ctx.a')).toBe('Hi {{ ctx.a }}');
    expect(insertPath('expr', '', 'ctx.a')).toBe('ctx.a');
    expect(insertPath('expr', '"x" &', 'ctx.a')).toBe('"x" & ctx.a');
  });
});
