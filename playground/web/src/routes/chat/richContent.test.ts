// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import {
  delimitedTable, detectKind, jsonTable, langOf, outputKind, parseDelimited, previewDocument, PREVIEW_CSP, svgDataUrl,
} from './richContent';

describe('detectKind', () => {
  it('follows the language tag when the content fits', () => {
    expect(detectKind('json', '{"a": 1}')).toBe('json');
    expect(detectKind('json', '{not json')).toBe('code');
    expect(detectKind('html', '<p>hi</p>')).toBe('html');
    expect(detectKind('svg', '<svg></svg>')).toBe('svg');
    expect(detectKind('xml', '<?xml version="1.0"?><svg viewBox="0 0 1 1"></svg>')).toBe('svg');
    expect(detectKind('xml', '<root/>')).toBe('code');
    expect(detectKind('csv', 'a,b\n1,2')).toBe('csv');
    expect(detectKind('markdown', '# hi')).toBe('markdown');
    expect(detectKind('python', '{"a": 1}')).toBe('code');
  });
  it('sniffs untagged content', () => {
    expect(detectKind('', ' [1, 2] ')).toBe('json');
    expect(detectKind('', '<!DOCTYPE html><html></html>')).toBe('html');
    expect(detectKind('', '<svg xmlns="http://www.w3.org/2000/svg"/>')).toBe('svg');
    expect(detectKind('', '<p>a fragment stays code</p>')).toBe('code');
    expect(detectKind('', 'plain text')).toBe('code');
  });
  it('reads the tag from react-markdown class names', () => {
    expect(langOf('language-JSON')).toBe('json');
    expect(langOf(undefined)).toBe('');
  });
});

describe('delimited', () => {
  it('handles quotes, doubled quotes, newlines in quotes and CRLF', () => {
    expect(parseDelimited('a,"b, c","say ""hi"""\r\n1,"two\nlines",3\n', ',')).toEqual([
      ['a', 'b, c', 'say "hi"'],
      ['1', 'two\nlines', '3'],
    ]);
  });
  it('pads short rows to the header and rejects one-column text', () => {
    expect(delimitedTable('x\ty\n1', '\t')).toEqual({ columns: ['x', 'y'], rows: [['1', '']] });
    expect(delimitedTable('just a line', ',')).toBeNull();
  });
});

describe('jsonTable', () => {
  it('tables a list of records, or the one list inside a wrapper', () => {
    expect(jsonTable([{ id: 1, name: 'a' }, { id: 2, tags: ['x'] }])).toEqual({
      columns: ['id', 'name', 'tags'],
      rows: [['1', 'a', ''], ['2', '', '["x"]']],
    });
    expect(jsonTable({ items: [{ id: 1 }], next: null })?.columns).toEqual(['id']);
  });
  it('leaves non-tabular values alone', () => {
    expect(jsonTable({ a: 1 })).toBeNull();
    expect(jsonTable([1, 2])).toBeNull();
    expect(jsonTable([])).toBeNull();
    expect(jsonTable({ a: [{ x: 1 }], b: [{ y: 1 }] })).toBeNull();
  });
});

describe('previews', () => {
  it('puts the no-network CSP before the model HTML', () => {
    const doc = previewDocument('<img src="https://tracker.example/p.gif">');
    expect(doc.indexOf(PREVIEW_CSP)).toBeGreaterThan(-1);
    expect(doc.indexOf(PREVIEW_CSP)).toBeLessThan(doc.indexOf('tracker.example'));
    expect(PREVIEW_CSP).toContain("default-src 'none'");
    expect(PREVIEW_CSP).not.toContain('script-src');
  });
  it('encodes SVG as a data URL', () => {
    expect(svgDataUrl(' <svg/> ')).toBe('data:image/svg+xml;charset=utf-8,%3Csvg%2F%3E');
  });
});

describe('outputKind', () => {
  it('treats structured output and JSON strings as JSON', () => {
    expect(outputKind({ a: 1 })).toMatchObject({ kind: 'json', value: { a: 1 } });
    expect(outputKind(null)).toMatchObject({ kind: 'json', value: null });
    expect(outputKind('{"a":1}')).toMatchObject({ kind: 'json', value: { a: 1 }, text: '{\n  "a": 1\n}' });
    expect(outputKind('<html><body>x</body></html>').kind).toBe('html');
    expect(outputKind('ok').kind).toBe('code');
  });
});
