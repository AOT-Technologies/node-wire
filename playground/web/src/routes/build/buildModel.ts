// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Pure logic for the two build screens: commands, rules, SSE reduction, stages, checklist.
import type { RunStatus } from '../../ui';
import type { Build, BuildCheck } from '../../lib/types';

export const CONNECTOR_ID_RE = /^[a-z][a-z0-9_]*$/;
export const PROFILE_RE = /^[a-z0-9][a-z0-9_-]{0,63}$/;
export const SPEC_MAX = 10 * 1024 * 1024;
export const RESOURCE_MAX = 20 * 1024 * 1024;
export const BUILD_MAX = 50 * 1024 * 1024;
export const MAX_LINKS = 10;
export const DOCS_BASE = 'https://github.com/AOT-Technologies/node-wire/blob/main/';

/** What the server's review.json carries beyond the shared Build type. */
export type BuildView = Build & {
  checklist_done?: boolean;
  review?: (NonNullable<Build['review']> & { resources?: { name: string; findings?: string[] }[] }) | null;
};

export type BuildOptions = Build['options'];

export function connectorIdError(id: string): string | undefined {
  if (!id) return undefined;
  return CONNECTOR_ID_RE.test(id) ? undefined : 'Lowercase letters, digits and _; starts with a letter.';
}

/** The MCP host bundles the connector's wheels, so ticking it builds them too (as the server does). */
/** Config wiring is always on; the MCP host needs the wheels. */
export function effectiveOptions(o: BuildOptions): BuildOptions {
  return { ...o, wiring: true, wheels: o.wheels || o.mcp };
}

const SAFE = /^[\w@%+=:,./-]+$/;
export const shellArg = (a: string) => (SAFE.test(a) ? a : `"${a.replace(/(["\\$`])/g, '\\$1')}"`);

/** `uv run nw gen-all …` as the server will run it, before it runs. */
export function previewGenAll(id: string, file: string | null | undefined, opts: BuildOptions): string {
  const o = effectiveOptions(opts);
  const parts = ['uv run nw gen-all', '--connector-id', shellArg(id || '<id>'), '--path', shellArg(file || '<spec file or URL>')];
  if (!o.wheels) parts.push('--no-wheel');
  if (!o.mcp) parts.push('--no-mcp');
  if (!o.wiring) parts.push('--no-wire');
  if (o.replace) parts.push('--force');
  return parts.join(' ');
}

/**
 * A command for display: the first line keeps the command and its id/path arguments, every other
 * flag goes on its own continuation line (as on the boards). Copying it still runs.
 */
export function commandLines(cmd: string, keep: string[] = ['--connector-id', '--path']): string {
  const segs = cmd.split(/ (?=--)/);
  const head = [segs[0]];
  const rest: string[] = [];
  for (const s of segs.slice(1)) (keep.some((k) => s.startsWith(`${k} `)) && !rest.length ? head : rest).push(s);
  return [head.join(' '), ...rest].join(' \\\n  ');
}

/** Normalise one exposure rule: `method:`/`path:`/`name:`/`tag:`; a bare word matches names. */
export function normaliseRule(text: string): string | null {
  const t = text.trim();
  if (!t) return null;
  const m = t.match(/^(method|path|name|tag):\s*(.+)$/i);
  if (!m) return `name:${t}`;
  const kind = m[1].toLowerCase();
  const value = m[2].trim();
  return `${kind}:${kind === 'method' ? value.toUpperCase() : value}`;
}

export function exposeCommand(id: string, profile: string, select: string[], exclude: string[], excludeDelete: boolean): string {
  const ex = excludeDelete && !exclude.includes('method:DELETE') ? [...exclude, 'method:DELETE'] : exclude;
  const parts = ['uv run nw expose new', shellArg(id || '<id>'), shellArg(profile || '<profile>')];
  (select.length ? select : ['name:*']).forEach((s) => parts.push('--select', shellArg(s)));
  ex.forEach((x) => parts.push('--exclude', shellArg(x)));
  return parts.join(' ');
}

/** Reduce one SSE event into the cached job view. `progress` without an id carries checklist marks only. */
export function applyBuildEvent(job: BuildView | undefined, event: string, data: any): BuildView | undefined {
  switch (event) {
    case 'snapshot':
    case 'stage_changed':
    case 'build_finished':
      return data as BuildView;
    case 'progress':
      return data && typeof data === 'object' && 'id' in data ? (data as BuildView) : job;
    case 'log_cleared':
      return job ? { ...job, log: [] } : job;
    case 'log_line':
      if (!job || typeof data?.line !== 'string') return job;
      return { ...job, log: [...job.log, data.line].slice(-1000) };
    case 'check_result': {
      if (!job || !data?.id) return job;
      const check = data as BuildCheck;
      const has = job.checks.some((c) => c.id === check.id);
      return { ...job, checks: has ? job.checks.map((c) => (c.id === check.id ? check : c)) : [...job.checks, check] };
    }
    default:
      return job;
  }
}

/** Checklist marks from a `progress` event that isn't a full view. */
export function marksFromEvent(event: string, data: any): string[] | null {
  if (event !== 'progress' || !data || 'id' in data || !Array.isArray(data.marks)) return null;
  return data.marks as string[];
}

export const CLI_STEPS = ['Generate', 'Expose actions', 'Test', 'Publish'] as const;
export const AI_STEPS = ['Resources', 'Build', 'Test', 'Publish'] as const;

export function cliStageIndex(stage: string | undefined): number {
  return ({ generate: 0, expose: 1, test: 2, publish: 3, done: 3 } as Record<string, number>)[stage ?? 'generate'] ?? 0;
}

export function aiStageIndex(stage: string | undefined): number {
  return ({ resources: 0, review: 0, build: 1, test: 2, publish: 3, done: 3 } as Record<string, number>)[stage ?? 'resources'] ?? 0;
}

export const CHECKLIST = [
  { id: 'read', label: 'Read your resources' },
  { id: 'auth', label: 'Set up authentication' },
  { id: 'draft', label: 'Draft an OpenAPI 3 spec' },
  { id: 'generate', label: 'Generate the connector (check-only)' },
  { id: 'done', label: 'Done' },
] as const;

export function costText(cost: number | null | undefined): string {
  if (cost == null) return '';
  return `≈ $${cost < 0.01 && cost > 0 ? cost.toFixed(3) : cost.toFixed(2)}`;
}

export function secondsText(ms: number | null | undefined): string {
  if (ms == null) return '';
  return `${Math.max(1, Math.round(ms / 1000))} s`;
}

/** The AI Build checklist: marks from the live stream; a finished build ticks everything. */
export function checklistState(job: Pick<Build, 'stage' | 'status' | 'duration_ms' | 'cost_usd'>, marks: string[]): { id: string; label: string; status: RunStatus }[] {
  const past = ['test', 'publish', 'done'].includes(job.stage);
  const finished = past || (job.stage === 'build' && (job.status === 'succeeded' || job.status === 'published'));
  if (finished) {
    const tail = [secondsText(job.duration_ms) && `in ${secondsText(job.duration_ms)}`, costText(job.cost_usd)].filter(Boolean).join(' · ');
    return CHECKLIST.map((c) => ({ id: c.id, label: c.id === 'done' && tail ? `Done ${tail}` : c.label, status: 'ok' as RunStatus }));
  }
  if (job.stage !== 'build') return CHECKLIST.map((c) => ({ ...c, status: 'waiting' as RunStatus }));
  const done = new Set(marks);
  // A later mark implies the earlier steps happened.
  const lastMarked = CHECKLIST.reduce((acc, c, i) => (done.has(c.id) ? i : acc), -1);
  const current = lastMarked + 1;
  const live: RunStatus = job.status === 'running' ? 'running' : job.status === 'failed' ? 'failed' : job.status === 'cancelled' ? 'cancelled' : 'waiting';
  return CHECKLIST.map((c, i) => ({
    ...c,
    status: (i <= lastMarked ? 'ok' : i === current ? live : job.status === 'running' ? 'waiting' : 'not_run') as RunStatus,
  }));
}

/** `data:…;base64,XXXX` → `XXXX`. */
export const dataUrlToBase64 = (url: string) => url.slice(url.indexOf(',') + 1);

export function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(dataUrlToBase64(String(r.result)));
    r.onerror = () => reject(r.error ?? new Error(`Couldn't read ${file.name}`));
    r.readAsDataURL(file);
  });
}

/** The paths a 400 from Generate says would be overwritten. */
export function existingFromDetails(details: unknown): string[] {
  const ex = (details as { existing?: unknown } | null | undefined)?.existing;
  return Array.isArray(ex) ? ex.map(String) : [];
}

/** Errors worth a Retry of the same stage (time limit, crash) rather than a different action. */
export const isRetryable = (error: string | null | undefined) => !!error && /took too long|exited with code|Timed out|didn't write|Error:|Interrupted|stopped/i.test(error);

/** Whether the server's flow allows `step` now (older views without `can` allow everything). */
export const allows = (job: Pick<Build, 'can'> | null | undefined, step: string) => !job?.can || job.can.includes(step);

/** The AI step a Retry re-runs for the stage that stopped. */
export const AI_RETRY_STEP: Record<string, string> = { review: 'review', build: 'answers', test: 'test' };

/** "Actions served" on Publish: `4 of 24 · readonly` or `All 24 · no profile`. */
export function servedText(job: Pick<Build, 'expose' | 'actions'>): string {
  return job.expose ? `${job.expose.count} of ${job.expose.total} · ${job.expose.profile}` : `All ${job.actions.length} · no profile`;
}

/** Counts by HTTP method, `DELETE 1 · GET 5 · POST 2`. */
export function methodCounts(actions: { method: string | null }[]): string {
  const c: Record<string, number> = {};
  for (const a of actions) c[a.method ?? '—'] = (c[a.method ?? '—'] ?? 0) + 1;
  return Object.keys(c).sort().map((k) => `${k} ${c[k]}`).join(' · ');
}

/** Which list a check sits in on the Test step, and how it was tested (the detail panel). */
export const CHECK_INFO: Record<string, { group: string; how: (profile: string | null) => string }> = {
  import: { group: 'Generator gate', how: () => 'Imported the generated package in a separate process and listed the actions it registers.' },
  tenant_refused: { group: 'Security and tenancy', how: () => 'Asked for the connector as a tenant that has no config for it. It must be refused (CONFIG_NOT_FOUND) before anything runs.' },
  hidden_refused: { group: 'Security and tenancy', how: (p) => `Served with NW_EXPOSE_PROFILE=${p ?? '<profile>'} and called an action the profile hides. It must be refused with ACTION_NOT_EXPOSED.` },
  https_ssrf: { group: 'Security and tenancy', how: () => 'Pointed a config at http://127.0.0.1:9 (plain HTTP, loopback) and ran a read action. The runtime must refuse it before connecting.' },
};
export const CHECK_GROUPS = ['Generator gate', 'Security and tenancy'] as const;
export const checkGroup = (id: string) => CHECK_INFO[id]?.group ?? 'Security and tenancy';

export function checksSummary(checks: BuildCheck[]): string {
  const ran = checks.filter((c) => c.status !== 'running');
  const passed = ran.filter((c) => c.status === 'passed').length;
  if (!checks.length) return 'Not run';
  if (ran.length < checks.length) return `Running · ${passed} passed so far`;
  return passed === ran.length ? `All ${ran.length} passed` : `${passed} of ${ran.length} passed`;
}

/** Elapsed run time: "0:07", "1:04", "1:02:03". */
export function elapsedText(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), sec = total % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return h ? `${h}:${pad(m)}:${pad(sec)}` : `${m}:${pad(sec)}`;
}
