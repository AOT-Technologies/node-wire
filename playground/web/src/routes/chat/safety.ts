// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Render-side safety for chat content, checked before anything is parsed or previewed:
// size and depth limits, a scan of HTML/SVG for active code, a sanitiser for HTML previews, and the
// image policy for Markdown. The server scans tool outputs and attachments for prompt injection
// (playground/engine/content_safety.py); its findings arrive as `safety` on tool calls and files.
import type { SafetyFinding } from '../../lib/types';

/** Larger content is shown as plain, collapsed text: never parsed into a tree or table, never previewed. */
export const RICH_MAX_CHARS = 500_000;
/** JSON nested deeper than this stops expanding in the tree (see Raw). */
export const JSON_MAX_DEPTH = 40;

export const tooLarge = (text: string) => text.length > RICH_MAX_CHARS;

const MARKUP_RULES: [RegExp, SafetyFinding['severity'], string][] = [
  [/<script\b/i, 'high', 'Contains a script'],
  [/<[a-z][^>]*\son[a-z]+\s*=/i, 'high', 'Contains event handlers (onload, onclick…)'],
  [/\b(javascript|vbscript)\s*:/i, 'high', 'Contains a javascript: URL'],
  [/<(iframe|frame|object|embed|applet)\b/i, 'high', 'Embeds frames or objects'],
  [/<form\b|\sformaction\s*=/i, 'medium', 'Contains a form'],
  [/<meta[^>]+http-equiv\s*=\s*["']?refresh/i, 'high', 'Redirects with meta refresh'],
  [/<base\b/i, 'medium', 'Rewrites link targets with <base>'],
  [/<foreignObject\b/i, 'medium', 'Embeds HTML inside SVG'],
  [/\s(src|href|xlink:href|action|poster|background)\s*=\s*["']?\s*(https?:)?\/\//i, 'medium', 'Loads remote resources (blocked in the preview)'],
  [/url\(\s*["']?\s*(https?:)?\/\//i, 'medium', 'Loads remote resources from CSS (blocked in the preview)'],
  [/@import\b/i, 'medium', 'Imports remote CSS (blocked in the preview)'],
];

/** Active code or remote loads in HTML/SVG. The preview blocks all of it either way (sandbox +
 * CSP + sanitiser); the findings tell the user why parts don't show and start on Raw. */
export function scanMarkup(src: string): SafetyFinding[] {
  const out: SafetyFinding[] = [];
  for (const [rx, severity, label] of MARKUP_RULES) {
    const m = rx.exec(src);
    if (m) out.push({ kind: 'active_code', severity, label, excerpt: excerpt(src, m.index, m.index + m[0].length) });
  }
  return out.sort((a, b) => Number(a.severity !== 'high') - Number(b.severity !== 'high'));
}

function excerpt(text: string, start: number, end: number): string {
  const s = text.slice(Math.max(0, start - 20), Math.min(text.length, end + 40)).replace(/\s+/g, ' ').trim();
  return s.length > 80 ? `${s.slice(0, 79)}…` : s;
}

export const hasHigh = (findings: SafetyFinding[] | undefined) => (findings ?? []).some((f) => f.severity === 'high');

const DROP_ELEMENTS = 'script,iframe,frame,frameset,object,embed,applet,form,base,link,meta,noscript,template,portal';
const URL_ATTRS = ['href', 'src', 'srcset', 'action', 'formaction', 'xlink:href', 'poster', 'background', 'ping', 'data'];

/** HTML for the preview with active parts removed: scripts, frames, forms, <base>/<meta>/<link>,
 * every on* handler, and every URL that isn't a data: image or an in-page #anchor. The preview is
 * still sandboxed with a no-network CSP; this is the second layer, not the only one. */
export function sanitizeHtml(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html');
  doc.querySelectorAll(DROP_ELEMENTS).forEach((el) => el.remove());
  doc.querySelectorAll('*').forEach((el) => {
    for (const attr of Array.from(el.attributes)) {
      const name = attr.name.toLowerCase();
      if (name.startsWith('on')) el.removeAttribute(attr.name);
      else if (URL_ATTRS.includes(name) && !safeUrl(attr.value)) el.removeAttribute(attr.name);
      else if (name === 'style' && /url\(|expression\(|@import/i.test(attr.value)) el.removeAttribute(attr.name);
    }
  });
  doc.querySelectorAll('style').forEach((el) => {
    el.textContent = (el.textContent ?? '').replace(/@import[^;]*;?/gi, '').replace(/url\(\s*["']?\s*(?!data:image\/)[^)]*\)/gi, 'none');
  });
  const styles = Array.from(doc.head.querySelectorAll('style')).map((s) => s.outerHTML).join('');
  return styles + doc.body.innerHTML;
}

function safeUrl(value: string): boolean {
  const v = value.trim().toLowerCase();
  return v.startsWith('#') || /^data:image\/(png|jpe?g|gif|webp|avif|bmp)[;,]/.test(v);
}

export type ImageDecision =
  | { allow: true }
  | { allow: false; host: string; carriesData: boolean };

/** Markdown images: inline data: images (not SVG) only. A remote image would be fetched the
 * moment it renders, so a prompt-injected reply could leak data in its URL. */
export function imagePolicy(src: string | undefined): ImageDecision {
  const s = (src ?? '').trim();
  if (/^data:image\/(png|jpe?g|gif|webp|avif|bmp)[;,]/i.test(s)) return { allow: true };
  let host = 'an unknown source';
  let carriesData = false;
  try {
    const u = new URL(s);
    host = u.host || u.protocol.replace(':', '');
    carriesData = u.search.length > 1 || u.hash.length > 1 || /[A-Za-z0-9+/=_-]{32,}/.test(u.pathname);
  } catch { /* relative or malformed: still blocked */ }
  return { allow: false, host, carriesData };
}
