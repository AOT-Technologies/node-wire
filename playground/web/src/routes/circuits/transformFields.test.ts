// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import { exprToText, fieldKind, fieldPlaceholder, fieldSource, insertPath, promptPlaceholder, switchKind, textToExpr, textValue } from './transformFields';
import { jsonataError } from '../../lib/jsonataCheck';
import type { CtxOption } from '../../domain/circuit';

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

describe('the empty field placeholder is an example built from paths the step can read', () => {
  const o = (path: string, type = 'string', group = 'x'): CtxOption => ({ path, type, group });
  const run = o('ctx.tenant', 'string', 'Run');
  const cases: [string, CtxOption[], string, string][] = [
    ['after an error output', [run, o('ctx.error.step', 'string', 'Error'), o('ctx.error.message', 'string', 'Error')],
      'ctx.error.step & " failed: " & ctx.error.message', 'Step {{ ctx.error.step }} failed: {{ ctx.error.message }}'],
    ['a list upstream', [run, o('ctx.steps.read.output.items', 'object[]', 'read')], '$count(ctx.steps.read.output.items) > 0 ? "found" : "none"', 'Hello {{ ctx.tenant }}'],
    ['a run input', [run, o('ctx.trigger.sev', 'string', 'Trigger')], '$exists(ctx.trigger.sev) ? ctx.trigger.sev : "default"', 'Hello {{ ctx.trigger.sev }}'],
    ['a step value', [run, o('ctx.steps.read.output.name', 'string', 'read')], '$string(ctx.steps.read.output.name)', 'Hello {{ ctx.steps.read.output.name }}'],
    ['nothing upstream', [run], '$uppercase(ctx.tenant)', 'Hello {{ ctx.tenant }}'],
  ];
  it.each(cases)('%s', async (_, options, expr, text) => {
    expect(fieldPlaceholder('expr', options)).toBe(expr);
    expect(fieldPlaceholder('text', options)).toBe(text);
    expect(await jsonataError(expr)).toBeNull();
  });
});

describe('switching an empty field', () => {
  it('keeps it empty, so it shows its example instead of ""', () => {
    expect(switchKind('', 'expr')).toEqual({ $expr: '' });
    expect(fieldKind(switchKind('', 'expr'))).toBe('expr');
    expect(switchKind({ $expr: '  ' }, 'text')).toBe('');
    expect(switchKind('hi', 'expr')).toEqual({ $expr: '"hi"' });
  });
});

describe('the empty prompt placeholder reads a path the step can see', () => {
  const o = (path: string, group = 'x'): CtxOption => ({ path, type: 'string', group });
  it('picks the most useful path', () => {
    expect(promptPlaceholder([o('ctx.tenant', 'Run'), o('ctx.error.message', 'Error')])).toContain('{{ ctx.error.message }}');
    expect(promptPlaceholder([o('ctx.tenant', 'Run'), o('ctx.steps.read.output', 'read')])).toBe('Summarize {{ ctx.steps.read.output }} in at most 3 lines.');
    expect(promptPlaceholder([o('ctx.tenant', 'Run'), o('ctx.trigger.msg', 'Trigger')])).toBe('Write a short, friendly reply to {{ ctx.trigger.msg }}.');
    expect(promptPlaceholder([o('ctx.tenant', 'Run')])).toContain('{{ ctx.tenant }}');
  });
});
