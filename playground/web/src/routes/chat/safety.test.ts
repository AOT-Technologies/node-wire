// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import { hasHigh, imagePolicy, RICH_MAX_CHARS, sanitizeHtml, scanMarkup, tooLarge } from './safety';

describe('scanMarkup', () => {
  it('finds active code and remote loads', () => {
    const labels = (s: string) => scanMarkup(s).map((f) => f.label);
    expect(labels('<script>alert(1)</script>')).toContain('Contains a script');
    expect(labels('<img src=x onerror="alert(1)">')).toContain('Contains event handlers (onload, onclick…)');
    expect(labels('<a href="javascript:alert(1)">x</a>')).toContain('Contains a javascript: URL');
    expect(labels('<iframe src="/x"></iframe>')).toContain('Embeds frames or objects');
    expect(labels('<meta http-equiv="refresh" content="0;url=//evil">')).toContain('Redirects with meta refresh');
    expect(labels('<svg><foreignObject></foreignObject></svg>')).toContain('Embeds HTML inside SVG');
    expect(labels('<img src="https://t.test/p.gif">')).toContain('Loads remote resources (blocked in the preview)');
    expect(labels('<div style="background:url(//t.test/x)">')).toContain('Loads remote resources from CSS (blocked in the preview)');
  });
  it('passes plain, styled markup and ranks high first', () => {
    expect(scanMarkup('<style>.a{color:red}</style><p class="a">Hi</p>')).toEqual([]);
    const found = scanMarkup('<form></form><script></script>');
    expect(found[0].severity).toBe('high');
    expect(hasHigh(found)).toBe(true);
    expect(hasHigh([])).toBe(false);
  });
});

describe('sanitizeHtml', () => {
  it('removes scripts, handlers, frames, forms and remote or script URLs; keeps content and styles', () => {
    const out = sanitizeHtml(
      '<html><head><style>p{color:red} .b{background:url(https://t.test/x)}</style><meta http-equiv="refresh" content="0"><base href="//evil/"></head>'
      + '<body><p onclick="x()">Hi</p><script>bad()</script><iframe src="//e"></iframe><form action="//e"><input></form>'
      + '<a href="javascript:alert(1)">j</a><a href="#top">ok</a><img src="https://t.test/p.gif"><img src="data:image/png;base64,AAAA">'
      + '<svg><a xlink:href="javascript:x()">s</a></svg><div style="background:url(//t)">d</div></body></html>',
    );
    expect(out).toContain('<p>Hi</p>');
    expect(out).toContain('p{color:red}');
    expect(out).not.toMatch(/script|onclick|iframe|<form|<meta|<base|javascript:|https:\/\/t\.test|url\(\/\/t\)/i);
    expect(out).toContain('href="#top"');
    expect(out).toContain('src="data:image/png;base64,AAAA"');
  });
});

describe('imagePolicy', () => {
  it('allows inline raster images only', () => {
    expect(imagePolicy('data:image/png;base64,AAAA')).toEqual({ allow: true });
    expect(imagePolicy('data:image/svg+xml,<svg/>')).toMatchObject({ allow: false });
  });
  it('blocks remote images and spots addresses that carry data', () => {
    expect(imagePolicy('https://cdn.test/logo.png')).toEqual({ allow: false, host: 'cdn.test', carriesData: false });
    expect(imagePolicy('https://evil.test/p.png?d=c2VjcmV0')).toMatchObject({ allow: false, carriesData: true });
    expect(imagePolicy(`https://evil.test/${'A'.repeat(40)}.png`)).toMatchObject({ carriesData: true });
    expect(imagePolicy('/relative.png')).toMatchObject({ allow: false });
    expect(imagePolicy(undefined)).toMatchObject({ allow: false });
  });
});

it('marks content past the size limit', () => {
  expect(tooLarge('x'.repeat(RICH_MAX_CHARS))).toBe(false);
  expect(tooLarge('x'.repeat(RICH_MAX_CHARS + 1))).toBe(true);
});
