// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Rich chat content: a JSON tree (and a table for lists of records), a sandboxed HTML preview, an
// SVG preview, CSV/TSV tables, nested Markdown; each with a Raw tab to read or copy the source.
// Used for fenced code blocks in replies and for tool outputs.
import { lazy, Suspense, useState, type ReactNode } from 'react';
import { CodeBlock, CopyButton, DataTable, Stack, TabPanel, Tabs, Text } from '../../ui';
import {
  delimitedTable, detectKind, jsonTable, outputKind, parseJson, previewDocument, svgDataUrl, TABLE_ROW_LIMIT,
  type RichKind, type TableData,
} from './richContent';
import { hasHigh, JSON_MAX_DEPTH, RICH_MAX_CHARS, sanitizeHtml, scanMarkup, tooLarge } from './safety';
import { SafetyNotice } from './SafetyNotice';
import css from './RichBlock.module.css';

const Markdown = lazy(() => import('./Markdown'));

const KIND_LABEL: Record<RichKind, string> = {
  json: 'JSON', html: 'HTML', svg: 'SVG', csv: 'CSV', tsv: 'TSV', markdown: 'Markdown', code: '',
};

interface View { value: string; label: string; body: ReactNode }

/** Tabs over a block's views (the first is the default), with the kind and Copy in the bar. */
function Views({ kind, title, raw, views, start, notice }: {
  kind: RichKind; title?: ReactNode; raw: string; views: View[]; start?: string; notice?: ReactNode;
}) {
  const [tab, setTab] = useState(start ?? views[0].value);
  const head = [title, KIND_LABEL[kind]].filter(Boolean);
  return (
    <figure className={css.block}>
      {notice}
      <Tabs value={tab} onValueChange={setTab} label={`${KIND_LABEL[kind]} view`}
        items={views.map((v) => ({ value: v.value, label: v.label }))}
        end={
          <span className={css.end}>
            {head.length > 0 && <Text role="label" as="span">{head.map((h, i) => <span key={i}>{i ? ' · ' : ''}{h}</span>)}</Text>}
            <CopyButton text={raw} />
          </span>
        }>
        {views.map((v) => <TabPanel key={v.value} value={v.value}>{v.body}</TabPanel>)}
      </Tabs>
    </figure>
  );
}

const rawView = (code: string): View => ({ value: 'raw', label: 'Raw', body: <CodeBlock code={code} bare maxLines={40} /> });

/* ---------------------------------- JSON tree ---------------------------------- */

const CHILD_LIMIT = 200;

function Leaf({ value }: { value: unknown }) {
  const type = value === null ? 'null' : typeof value;
  return <span className={css.jValue} data-type={type}>{type === 'string' ? JSON.stringify(value) : String(value)}</span>;
}

function JsonNode({ name, value, depth }: { name?: string; value: unknown; depth: number }) {
  const key = name != null && <span className={css.jKey}>{name}</span>;
  if (value === null || typeof value !== 'object') {
    return <div className={css.jRow}>{key}{key && <span className={css.jPunct}>: </span>}<Leaf value={value} /></div>;
  }
  const array = Array.isArray(value);
  const entries: [string, unknown][] = array ? value.map((v, i) => [String(i), v]) : Object.entries(value);
  const meta = array ? `[${entries.length} ${entries.length === 1 ? 'item' : 'items'}]` : `{${entries.length} ${entries.length === 1 ? 'key' : 'keys'}}`;
  if (depth >= JSON_MAX_DEPTH) {
    return <div className={css.jRow}>{key}{key && <span className={css.jPunct}>: </span>}<span className={css.jMeta}>{`${meta} nested too deep to show here (see Raw)`}</span></div>;
  }
  if (entries.length === 0) {
    return <div className={css.jRow}>{key}{key && <span className={css.jPunct}>: </span>}<span className={css.jMeta}>{array ? '[]' : '{}'}</span></div>;
  }
  return (
    <details className={css.jNode} open={depth < 2}>
      <summary className={css.jRow}>{key}{key && <span className={css.jPunct}>: </span>}<span className={css.jMeta}>{meta}</span></summary>
      <div className={css.jChildren}>
        {entries.slice(0, CHILD_LIMIT).map(([k, v]) => <JsonNode key={k} name={k} value={v} depth={depth + 1} />)}
        {entries.length > CHILD_LIMIT && <Text role="caption">{`${entries.length - CHILD_LIMIT} more (see Raw)`}</Text>}
      </div>
    </details>
  );
}

export function JsonTree({ value }: { value: unknown }) {
  return <div className={css.tree} tabIndex={0} aria-label="JSON tree"><JsonNode value={value} depth={0} /></div>;
}

/* ------------------------------------ tables ----------------------------------- */

export function TableView({ data, label }: { data: TableData; label: string }) {
  const shown = data.rows.slice(0, TABLE_ROW_LIMIT).map((cells, i) => ({ i, cells }));
  return (
    <div className={css.table}>
      <DataTable label={label} density="sm" rowKey={(r) => String(r.i)} rows={shown}
        columns={data.columns.map((c, j) => ({ key: `${j}:${c}`, header: c, render: (r: { cells: string[] }) => <span className={css.cell}>{r.cells[j]}</span> }))} />
      <Text role="caption">
        {data.rows.length > TABLE_ROW_LIMIT
          ? `Showing ${TABLE_ROW_LIMIT} of ${data.rows.length} rows (all of them in Raw)`
          : `${data.rows.length} ${data.rows.length === 1 ? 'row' : 'rows'} · ${data.columns.length} columns`}
      </Text>
    </div>
  );
}

/* ----------------------------------- previews ---------------------------------- */

function HtmlPreview({ html }: { html: string }) {
  // Three layers: the sanitiser strips scripts, handlers, frames, forms and remote URLs; the CSP in
  // the document blocks every network load; sandbox="" blocks scripts, forms, popups, navigation
  // and same-origin access even if something got past the first two.
  return <iframe className={css.frame} title="HTML preview" sandbox="" srcDoc={previewDocument(sanitizeHtml(html))} referrerPolicy="no-referrer" />;
}

function SvgPreview({ svg }: { svg: string }) {
  return <div className={css.svg}><img src={svgDataUrl(svg)} alt="SVG preview" /></div>;
}

/* ------------------------------------ blocks ----------------------------------- */

function jsonViews(value: unknown, text: string): View[] {
  const table = jsonTable(value);
  return [
    { value: 'tree', label: 'Tree', body: <JsonTree value={value} /> },
    ...(table ? [{ value: 'table', label: 'Table', body: <TableView data={table} label="JSON as a table" /> }] : []),
    rawView(text),
  ];
}

/** One fenced code block from a reply: rendered by its language tag (or its content). */
export function RichBlock({ lang, code, title }: { lang: string; code: string; title?: ReactNode }) {
  if (tooLarge(code)) return <TooLarge code={code} title={title} />;
  const kind = detectKind(lang, code);
  switch (kind) {
    case 'json': {
      const parsed = parseJson(code.trim());
      const value = parsed.ok ? parsed.value : null;
      return <Views kind={kind} title={title} raw={code} views={jsonViews(value, JSON.stringify(value, null, 2))} />;
    }
    case 'html':
    case 'svg': {
      // Scanned before the preview is built: risky markup opens on Raw, with what was found.
      const findings = scanMarkup(code);
      const preview = kind === 'html' ? <HtmlPreview html={code} /> : <SvgPreview svg={code} />;
      return (
        <Views kind={kind} title={title} raw={code} start={hasHigh(findings) ? 'raw' : undefined}
          notice={<SafetyNotice findings={findings} title={`This ${KIND_LABEL[kind]} contains active code`}
            note="The preview removes it and runs nothing: no scripts, forms or network. Raw shows the original." />}
          views={[{ value: 'preview', label: 'Preview', body: preview }, rawView(code)]} />
      );
    }
    case 'csv':
    case 'tsv': {
      const table = delimitedTable(code, kind === 'csv' ? ',' : '\t');
      if (!table) break;
      return <Views kind={kind} title={title} raw={code} views={[{ value: 'table', label: 'Table', body: <TableView data={table} label={`${KIND_LABEL[kind]} table`} /> }, rawView(code)]} />;
    }
    case 'markdown':
      return (
        <Views kind={kind} title={title} raw={code} views={[
          { value: 'preview', label: 'Preview', body: <Suspense fallback={<CodeBlock code={code} bare />}><Markdown text={code} /></Suspense> },
          rawView(code),
        ]} />
      );
    default:
      break;
  }
  return <CodeBlock code={code} title={title ?? (lang || undefined)} maxLines={20} />;
}

/** A tool call's output: JSON as a tree/table, an HTML/SVG/CSV string previewed, else plain. */
export function RichOutput({ output, title }: { output: unknown; title: string }) {
  if (typeof output === 'string' && tooLarge(output)) return <TooLarge code={output} title={title} />;
  const out = outputKind(output);
  if (tooLarge(out.text)) return <TooLarge code={out.text} title={title} />;
  if (out.kind === 'json') return <Views kind="json" title={title} raw={out.text} views={jsonViews(out.value, out.text)} />;
  return <RichBlock lang="" code={out.text} title={title} />;
}

/** Content past RICH_MAX_CHARS: shown as collapsed text, never parsed or previewed. */
function TooLarge({ code, title }: { code: string; title?: ReactNode }) {
  return (
    <Stack gap={2}>
      <CodeBlock code={code} title={title} maxLines={40} />
      <Text role="caption">{`Too large to format safely (${Math.round(code.length / 1000)}k characters; the limit is ${RICH_MAX_CHARS / 1000}k), so it's shown as plain text.`}</Text>
    </Stack>
  );
}
