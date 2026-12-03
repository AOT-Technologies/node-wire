// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Pure logic for rich chat content: what a code block or tool output is (JSON, HTML, SVG, CSV…),
// parsing it, and the sandboxed document an HTML preview renders. Views live in RichBlock.tsx.

export type RichKind = 'json' | 'html' | 'svg' | 'csv' | 'tsv' | 'markdown' | 'code';

/** Language tag → kind. Unknown tags stay plain code (still copyable). */
const LANGS: Record<string, RichKind> = {
  json: 'json', jsonc: 'json', json5: 'json', geojson: 'json',
  html: 'html', htm: 'html', xhtml: 'html',
  svg: 'svg',
  csv: 'csv', tsv: 'tsv',
  md: 'markdown', markdown: 'markdown',
};

export function langOf(className: string | undefined): string {
  return /language-([\w+-]+)/.exec(className ?? '')?.[1]?.toLowerCase() ?? '';
}

export function parseJson(text: string): { ok: true; value: unknown } | { ok: false } {
  try {
    return { ok: true, value: JSON.parse(text) };
  } catch {
    return { ok: false };
  }
}

/** What to render a block as. A tag wins when its content fits; untagged content is sniffed. */
export function detectKind(lang: string, text: string): RichKind {
  const t = text.trim();
  const tagged = LANGS[lang];
  if (tagged === 'json') return parseJson(t).ok ? 'json' : 'code';
  if (tagged === 'svg' || (lang === 'xml' && /^(<\?xml[^>]*>\s*)?<svg[\s>]/i.test(t))) return 'svg';
  if (tagged) return tagged;
  if (lang) return 'code';
  if (/^[[{]/.test(t) && parseJson(t).ok) return 'json';
  if (/^<svg[\s>]/i.test(t)) return 'svg';
  if (/^(<!doctype html|<html[\s>])/i.test(t)) return 'html';
  return 'code';
}

/** CSV/TSV rows, with quoted fields ("a, b", doubled "" quotes, newlines inside quotes). */
export function parseDelimited(text: string, sep: ',' | '\t'): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let quoted = false;
  const src = text.replace(/\r\n?/g, '\n').replace(/\n+$/, '');
  for (let i = 0; i < src.length; i++) {
    const c = src[i];
    if (quoted) {
      if (c === '"' && src[i + 1] === '"') { field += '"'; i++; } else if (c === '"') quoted = false; else field += c;
    } else if (c === '"' && field === '') quoted = true;
    else if (c === sep) { row.push(field); field = ''; } else if (c === '\n') { row.push(field); rows.push(row); row = []; field = ''; } else field += c;
  }
  row.push(field);
  rows.push(row);
  return rows.filter((r) => r.length > 1 || r[0] !== '');
}

export interface TableData { columns: string[]; rows: string[][] }

/** A header row plus data rows, padded to the header's width. */
export function delimitedTable(text: string, sep: ',' | '\t'): TableData | null {
  const [head, ...body] = parseDelimited(text, sep);
  if (!head || head.length < 2) return null;
  return { columns: head, rows: body.map((r) => head.map((_, i) => r[i] ?? '')) };
}

const isRecord = (v: unknown): v is Record<string, unknown> => v !== null && typeof v === 'object' && !Array.isArray(v);

export function cellText(v: unknown): string {
  if (v === null || v === undefined) return '';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

/** A list of records (directly, or the one array inside a `{ items: [...] }`-style wrapper) as a
 * table, or null when the value isn't tabular. Columns: every key, in first-seen order. */
export function jsonTable(value: unknown): TableData | null {
  let list: unknown = value;
  if (isRecord(value)) {
    const arrays = Object.values(value).filter(Array.isArray);
    if (arrays.length !== 1) return null;
    list = arrays[0];
  }
  if (!Array.isArray(list) || list.length === 0 || !list.every(isRecord)) return null;
  const columns: string[] = [];
  for (const r of list) for (const k of Object.keys(r)) if (!columns.includes(k)) columns.push(k);
  if (columns.length === 0) return null;
  return { columns, rows: list.map((r) => columns.map((c) => cellText(r[c]))) };
}

/** Rows a table view shows before "N more". */
export const TABLE_ROW_LIMIT = 200;

/** CSP for previews: no scripts, no network (inline styles and data: images only). */
export const PREVIEW_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src data:";

/** The document an HTML preview iframe renders: the CSP first, then the model's HTML as is.
 * The iframe is also `sandbox=""` (no scripts, forms, popups or same-origin access). */
export function previewDocument(html: string): string {
  const head = `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${PREVIEW_CSP}">`
    + '<style>html{color-scheme:light}body{margin:12px;font:14px/1.5 system-ui,sans-serif}</style>';
  return `<!doctype html><html><head>${head}</head><body>${html}</body></html>`;
}

/** `data:` URL for an SVG shown through <img> (scripts inside an SVG never run there). */
export const svgDataUrl = (svg: string) => `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg.trim())}`;

/** A tool's output: structured values are JSON; strings are sniffed like an untagged block. */
export function outputKind(output: unknown): { kind: RichKind; text: string; value?: unknown } {
  if (typeof output !== 'string') {
    return { kind: 'json', text: JSON.stringify(output ?? null, null, 2), value: output ?? null };
  }
  const kind = detectKind('', output);
  return kind === 'json'
    ? { kind, text: JSON.stringify(JSON.parse(output.trim()), null, 2), value: JSON.parse(output.trim()) }
    : { kind, text: output };
}
