// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Build a connector · CLI (board 10): Generate → Expose actions → Test → Publish, plus a static Docs tab.
import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Breadcrumb, Button, Callout, Card, CheckboxRow, CodeBlock, Disclosure, DropZone, Field, IconButton, Inline, LinkButton, LiveLog,
  RadioGroup, SearchInput, Segmented, Stack, StatusDot, StatusIcon, StatusLine, Stepper, TabPanel, Tabs, Text, TextInput, TextLink,
} from '../../ui';
import { ApiError, post, put } from '../../lib/api';
import { plural } from '../../lib/format';
import { useEffectiveTenant } from '../../lib/queries';
import {
  CLI_STEPS, DOCS_BASE, PROFILE_RE, SPEC_MAX, cliStageIndex, commandLines, connectorIdError, effectiveOptions, elapsedText, existingFromDetails,
  exposeCommand, methodCounts, normaliseRule, previewGenAll, type BuildOptions, type BuildView,
} from './buildModel';
import { ChecksPanel, DiscardButton, DiscardedPanel, ErrorNote, JobStatus, PublishPanel, SpecRepairs, discardJob } from './BuildShared';
import { useAct, useBuildJob } from './useBuildJob';
import css from './Build.module.css';

/**
 * New builds skip the wheels and the standalone MCP server (the server defaults to the same): the
 * playground calls connectors through its own in-process MCP server, so it needs neither.
 */
export const DEFAULT_OPTS: BuildOptions = { wiring: true, mcp: false, wheels: false, replace: false };

export default function BuildCliPage() {
  const [tab, setTab] = useState('run');
  const { jobId, job: jobQ, running, attach, ensure, setView } = useBuildJob('cli');
  const job = jobQ.data;
  const act = useAct();
  const [viewing, setViewing] = useState<number | null>(null);
  const [cid, setCid] = useState('');
  const [opts, setOpts] = useState<BuildOptions>(DEFAULT_OPTS);
  const [existing, setExisting] = useState<string[]>([]);
  const seeded = useRef<string | null>(null);

  // Seed the form from the job once per job (refresh / reattach).
  useEffect(() => {
    if (job && seeded.current !== job.id) {
      seeded.current = job.id;
      if (job.connector_id) setCid(job.connector_id);
      // Options are saved when gen-all runs. Before that the build only holds the server's
      // defaults from when it was created, so keep the form's own (current defaults, or what
      // the user already ticked) instead of switching to stale ones.
      if (job.command) setOpts({ ...DEFAULT_OPTS, ...job.options, replace: false });
      setViewing(null);
      setExisting([]);
    }
  }, [job]);

  const stageIdx = cliStageIndex(job?.stage);
  const shown = viewing ?? stageIdx;
  const published = job?.status === 'published';
  const steps = CLI_STEPS.map((label, i) => ({ label, done: i < stageIdx || published }));

  const startNew = () => { seeded.current = null; setCid(''); setOpts(DEFAULT_OPTS); setViewing(null); setExisting([]); act.setError(null); attach(null); };
  const discard = () => job && act.run('discard', async () => setView(await discardJob(job.id)));
  const cancel = () => job && act.run('cancel', async () => setView(await post<BuildView>(`builds/${job.id}/cancel`)));

  return (
    <Stack gap={8}>
      <Stack gap={4}>
        <Breadcrumb items={[{ label: 'Connectors', to: '/connectors' }, { label: 'Build a connector' }]} />
        <div className={css.head}>
          <Stack gap={3}>
            <Text role="h1">Build a connector</Text>
            <Text role="body" tone="fg2">
              Turn an OpenAPI 3 or Swagger 2 spec into a typed connector with the node-wire CLI, right here. Each operation becomes an
              action with validated inputs and outputs.
            </Text>
          </Stack>
          <LinkButton to="/connectors/build/ai" variant="outline">No spec? Build with AI</LinkButton>
        </div>
      </Stack>
      <Tabs value={tab} onValueChange={setTab} label="Build a connector" items={[{ value: 'run', label: 'Generate from a spec' }, { value: 'docs', label: 'Docs' }]}>
        <TabPanel value="run">
          <Stack gap={6}>
            {!jobId && running && (
              <Callout kind="info" title="A build is running" action={<Button size="sm" onClick={() => attach(running.id)}>Reattach</Button>}>
                {running.connector_id || 'A connector'} · {running.stage}. Only one build step runs at a time.
              </Callout>
            )}
            {jobId && jobQ.isError && (
              <Callout kind="warning" title="That build isn't available" action={<Button size="sm" onClick={startNew}>Start a new build</Button>}>
                {jobQ.error.message}
              </Callout>
            )}
            {job?.status === 'discarded' ? (
              <DiscardedPanel job={job} onNew={startNew} />
            ) : (
              <>
                <div className={css.stepRow}>
                  <Stepper steps={steps} current={shown} label="Build steps"
                    onStepClick={(i) => { if (i <= stageIdx) setViewing(i === stageIdx ? null : i); }} />
                  {job && <JobStatus job={job} />}
                </div>
                <ErrorNote error={act.error && !(act.error instanceof ApiError && existingFromDetails(act.error.details).length) ? act.error : null} />
                {shown === 0 && (
                  <GeneratePanel job={job} cid={cid} setCid={setCid} opts={opts} setOpts={setOpts} existing={existing} act={act}
                    onSpec={async (body) => {
                      await act.run('spec', async () => {
                        const id = await ensure(CONNECTOR_ID_OK(cid) ? cid : '');
                        setView(await put<BuildView>(`builds/${id}/spec`, body));
                        setViewing(0);
                      });
                    }}
                    onAllow={() => job && act.run('allow', async () => setView(await post<BuildView>(`builds/${job.id}/allow-host`)))}
                    onAiFix={() => job && act.run('aifix', async () => setView(await post<BuildView>(`builds/${job.id}/ai-fix`)))}
                    onApplyFix={() => job && act.run('applyfix', async () => setView(await post<BuildView>(`builds/${job.id}/apply-spec-fix`)))}
                    onRun={async () => {
                      if (!job) return;
                      setViewing(0);
                      await act.run('generate', async () => {
                        try {
                          setView(await post<BuildView>(`builds/${job.id}/generate`, { connector_id: cid, options: effectiveOptions(opts) }));
                          setExisting([]);
                        } catch (e) {
                          const ex = e instanceof ApiError ? existingFromDetails(e.details) : [];
                          if (ex.length) setExisting(ex);
                          throw e;
                        }
                      });
                    }}
                    onCancel={cancel}
                    onNext={() => setViewing(null)}
                  />
                )}
                {job && shown === 1 && (
                  <ExposePanel job={job} act={act}
                    onSave={(body) => act.run('expose', async () => { setView(await post<BuildView>(`builds/${job.id}/expose`, body)); setViewing(null); })}
                    onSkip={() => act.run('skip', async () => { setView(await post<BuildView>(`builds/${job.id}/expose`, { skip: true })); setViewing(null); })}
                  />
                )}
                {job && shown === 2 && (
                  <ChecksPanel job={job} busy={act.busy} onCancel={cancel}
                    onRun={() => act.run('test', async () => { setView(await post<BuildView>(`builds/${job.id}/test`)); setViewing(2); })}
                    onContinue={() => setViewing(null)} />
                )}
                {job && shown === 3 && (
                  <PublishPanel job={job} busy={act.busy} title={job.connector_id} onDiscard={discard}
                    onPublish={(tenants) => act.run('publish', async () => setView(await post<BuildView>(`builds/${job.id}/publish`, { tenants })))} />
                )}
                {job && shown < 3 && job.touched.length > 0 && <DiscardButton job={job} busy={act.busy} onDiscard={discard} />}
              </>
            )}
          </Stack>
        </TabPanel>
        <TabPanel value="docs">
          <DocsTab cid={cid} file={job?.spec?.filename ?? null} opts={opts} profile={job?.expose?.profile ?? null} select={job?.expose?.select ?? []} exclude={job?.expose?.exclude ?? []} />
        </TabPanel>
      </Tabs>
    </Stack>
  );
}

const CONNECTOR_ID_OK = (id: string) => !connectorIdError(id) && !!id;
type Act = ReturnType<typeof useAct>;

function GeneratePanel({ job, cid, setCid, opts, setOpts, existing, act, onSpec, onRun, onAllow, onAiFix, onApplyFix, onCancel, onNext }: {
  job: BuildView | undefined;
  cid: string; setCid: (v: string) => void;
  opts: BuildOptions; setOpts: (o: BuildOptions) => void;
  existing: string[];
  act: Act;
  onSpec: (body: { filename: string; content: string } | { url: string }) => Promise<void>;
  onRun: () => void;
  onAllow: () => void;
  onAiFix: () => void;
  onApplyFix: () => void;
  onCancel: () => void;
  onNext: () => void;
}) {
  const [picking, setPicking] = useState(false);
  const [declined, setDeclined] = useState<string | null>(null);
  const [keepOriginal, setKeepOriginal] = useState(false);
  const [url, setUrl] = useState('');
  const [specErr, setSpecErr] = useState<string | undefined>();
  const idErr = connectorIdError(cid);
  const running = job?.status === 'running' && job.stage === 'generate';
  // A new run asks again: "No" only applies to the run it was clicked on.
  useEffect(() => { if (running) { setDeclined(null); setKeepOriginal(false); } }, [running]);
  const spec = job?.spec ?? null;
  const command = running && job?.command ? job.command : previewGenAll(cid, spec?.url ?? spec?.filename ?? null, opts);
  const builtOk = job && job.stage !== 'generate' && !running;
  const canRun = !!job && !!spec && CONNECTOR_ID_OK(cid) && !running && !act.busy && (!existing.length || opts.replace);
  const blockText = !spec ? 'Add a spec first.' : !cid ? 'Enter a connector ID.' : idErr ? 'Fix the connector ID.' : existing.length && !opts.replace ? 'Tick Replace existing, or pick another ID.' : '';
  const showSpec = !!spec && !picking;

  const onFiles = async (files: File[]) => {
    const f = files[0];
    if (!f) return;
    if (!/\.(json|ya?ml)$/i.test(f.name)) { setSpecErr(`${f.name} isn't a .json or .yaml file.`); return; }
    if (f.size > SPEC_MAX) { setSpecErr('Specs are limited to 10 MB.'); return; }
    setSpecErr(undefined);
    await onSpec({ filename: f.name, content: await f.text() });
    setPicking(false);
  };
  const submitUrl = async () => {
    const u = url.trim();
    if (!/^https:\/\/\S+\.\S+/.test(u)) { setSpecErr('Enter a full https:// URL to a .json or .yaml spec.'); return; }
    setSpecErr(undefined);
    await onSpec({ url: u });
    setUrl('');
    setPicking(false);
  };
  const opt = (k: keyof BuildOptions, v: boolean) => setOpts({ ...opts, [k]: v });
  const eff = effectiveOptions(opts);

  return (
    <div className={css.split}>
      <Card padding="lg" as="section" aria-label="CLI options">
        <Stack gap={5}>
          <Stack gap={2}>
            {showSpec ? (
              <DropZone label="OpenAPI spec" accept=".json,.yaml,.yml,application/json,application/yaml" onFiles={onFiles}
                files={[{ name: spec.filename, size: spec.size, meta: spec.url ? 'URL · nw gen-all downloads it' : 'uploaded' }]}
                onReplace={() => { setSpecErr(undefined); setPicking(true); }} />
            ) : (
              <>
                <DropZone label="OpenAPI spec" accept=".json,.yaml,.yml,application/json,application/yaml" onFiles={onFiles} />
                <div className={css.or} aria-hidden="true"><Text role="caption" as="span">or</Text></div>
                <Inline gap={2} wrap={false}>
                  <TextInput mono aria-label="Spec URL" value={url} onChange={(e) => { setUrl(e.target.value); setSpecErr(undefined); }}
                    placeholder="https://example.com/openapi.json" onKeyDown={(e) => { if (e.key === 'Enter') submitUrl(); }} />
                  <Button size="sm" onClick={submitUrl} loading={act.busy === 'spec'}>Use URL</Button>
                </Inline>
                {spec && (
                  <Inline><Button variant="text" size="sm" onClick={() => { setPicking(false); setSpecErr(undefined); setUrl(''); }}>Cancel, keep {spec.filename}</Button></Inline>
                )}
              </>
            )}
            {act.busy === 'spec' && <StatusLine status="run">Saving the spec…</StatusLine>}
            {showSpec && spec.url && <Text role="code" tone="muted" truncate>{spec.url}</Text>}
            {specErr && <Callout kind="error">{specErr}</Callout>}
            <Text role="caption">A .json or .yaml file (up to 10 MB), or an https:// URL. For a URL, nw gen-all downloads the spec and any files it refers to (private addresses blocked). Replacing it clears the last run.</Text>
          </Stack>
          <Field label="Connector ID" hint="Lowercase with underscores. Used in config URLs and action names." error={idErr}>
            <TextInput mono value={cid} onChange={(e) => setCid(e.target.value.trim())} placeholder="lab_results" autoComplete="off" spellCheck={false} />
          </Field>
          {existing.length > 0 && (
            <Callout kind="warning" title={`${cid} already exists`}>
              <Stack gap={3}>
                <Text role="small">Replace existing overwrites these paths:</Text>
                <ul className={css.paths}>{existing.map((p) => <li key={p}><Text role="code">{p}</Text></li>)}</ul>
                <CheckboxRow title="Replace existing" description="Runs gen-all with --force" checked={opts.replace} onChange={(v) => opt('replace', v)} />
              </Stack>
            </Callout>
          )}
          <Disclosure summary="Advanced">
            <Stack gap={4}>
              <fieldset className={css.fieldset}>
                <legend className={css.legend}><Text role="small" strong as="span" tone="fg2">Also build</Text></legend>
                <CheckboxRow title="Python wheels" description={opts.mcp ? 'Built because Standalone MCP server is ticked' : 'Installable packages for the connector (slower)'} checked={eff.wheels} disabled={opts.mcp} onChange={(v) => opt('wheels', v)}
                  hint={opts.mcp ? 'The standalone MCP server bundles these wheels, so they are built whenever it is ticked. Untick Standalone MCP server to choose.' : undefined} />
                <CheckboxRow title="Standalone MCP server (for Docker/ToolHive)" description="Not needed to use the connector here: chat already reaches it over MCP (builds the wheels too)" checked={opts.mcp} onChange={(v) => opt('mcp', v)} />
              </fieldset>
              <CodeBlock title="Command" code={commandLines(command)} wrap />
            </Stack>
          </Disclosure>
          {running ? (
            <Button variant="outline" full icon="square" onClick={onCancel} loading={act.busy === 'cancel'}>Cancel</Button>
          ) : (
            <Stack gap={2}>
              <Button variant="primary" full icon="play" onClick={onRun} disabled={!canRun} loading={act.busy === 'generate'}>
                {job?.stage !== 'generate' && job?.command ? 'Run again' : 'Run nw gen-all'}
              </Button>
              {blockText && <Text role="caption">{blockText}</Text>}
            </Stack>
          )}
        </Stack>
      </Card>
      <Stack gap={4} as="section" aria-label="CLI output">
        <LiveLog label="Output · node-wire playground server" lines={job?.log ?? []} maxHeight="lg" minHeight="lg"
          status={<RunWord job={job} />} placeholder="Output appears here when you run the command." />
        {job?.error && job.stage === 'generate' && (job.blocked_host ? (
          <Callout kind="warning" title="Host not on the allowlist"
            action={declined !== job.blocked_host && (
              <Inline gap={2}>
                <Button size="sm" variant="primary" onClick={onAllow} loading={act.busy === 'allow'}>Yes, add and re-run</Button>
                <Button size="sm" variant="outline" onClick={() => setDeclined(job.blocked_host ?? null)}>No</Button>
              </Inline>
            )}>
            <Text role="code" as="span">{job.blocked_host}</Text> is not in NW_REST_ALLOWED_HOSTS, so the spec can't be downloaded. Add it to .env and run again? It will also be allowed for connector calls.
          </Callout>
        ) : (
          <Callout kind="error" title={job.status === 'cancelled' ? 'Cancelled' : 'gen-all failed'}
            action={job.status === 'failed' && (
              <Button size="sm" variant="outline" onClick={onAiFix} loading={act.busy === 'aifix'}>Fix the spec with AI</Button>
            )}>{job.error}</Callout>
        ))}
        {job?.spec_fix?.status === 'fixed' && (
          <Callout kind="warning" title="Spec repaired"
            action={!keepOriginal && (
              <Inline gap={2}>
                <Button size="sm" variant="primary" onClick={onApplyFix} loading={act.busy === 'applyfix'}>Yes, run again</Button>
                <Button size="sm" variant="outline" onClick={() => setKeepOriginal(true)}>No</Button>
              </Inline>
            )}>
            <Stack gap={1}>
              <Text role="small">The AI repaired {plural(job.spec_fix.changes?.length ?? 0, 'issue')} in a copy of the spec, and the copy passed the generator check. Run the build again on the repaired spec?{keepOriginal ? ' Your original spec is unchanged.' : ''}</Text>
              {job.spec_fix.changes?.map((c) => <Text key={c} role="small" tone="muted">{c}</Text>)}
            </Stack>
          </Callout>
        )}
        {job?.spec_fix?.status === 'cannot' && (
          <Callout kind="warning" title="The AI couldn't repair this spec">
            <Text role="small">{job.spec_fix.reason}</Text>
            {job.spec_fix.error && <Text role="small" tone="muted">Original error: {job.spec_fix.error}</Text>}
          </Callout>
        )}
        {builtOk && <SpecRepairs repairs={job.repairs} />}
        {builtOk ? (
          <Callout kind="ready" action={<Button variant="primary" size="sm" iconRight="arrow-right" onClick={onNext}>Choose actions</Button>}>
            <Text role="code" as="span">{job.connector_id}</Text> is built with {plural(job.actions.length, 'action')}.{' '}
            {job.gate && !job.gate.ok ? `The generator gate reported a problem: ${job.gate.message ?? 'see the log'}.` : 'Next, choose which of them to expose.'}
          </Callout>
        ) : job?.status === 'running' && job.stage === 'generate' ? (
          <Text role="small" tone="muted">
            <Text role="code" as="span">nw gen-all</Text> prints each stage when it finishes, so the output can stay quiet for a while. Large specs take a few minutes.
          </Text>
        ) : (
          <Text role="small" tone="muted">
            Runs <Text role="code" as="span">nw gen-all</Text> on the playground server. Generated code isn't meant to be edited by hand; run it again when the spec changes.
          </Text>
        )}
      </Stack>
    </div>
  );
}

function RunWord({ job }: { job: BuildView | undefined }) {
  if (!job || (job.status === 'idle' && !job.log.length)) return <StatusLine status="idle">Not run</StatusLine>;
  if (job.status === 'running') return <Running since={job.run_started_at} />;
  if (job.status === 'failed') return <StatusLine status="fail">Failed</StatusLine>;
  if (job.status === 'cancelled') return <StatusLine status="skip">Cancelled</StatusLine>;
  return <StatusLine status="ok">Finished</StatusLine>;
}

/** "Running · 1:04": ticks every second so a quiet run doesn't look stuck. */
function Running({ since }: { since: string | null | undefined }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => { const t = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(t); }, []);
  const start = since ? Date.parse(since) : NaN;
  return <StatusLine status="run">{Number.isNaN(start) ? 'Running' : `Running · ${elapsedText(now - start)}`}</StatusLine>;
}

interface Preview { ok: boolean; error: string | null; count: number; total: number; actions: BuildView['actions']; select?: string[]; exclude?: string[]; deletes?: number }

function RuleGroup({ title, hint, label, rules, counts, onAdd, onRemove, placeholder }: {
  title: string; hint: string; label: string; rules: string[]; counts: Record<string, number | undefined>;
  onAdd: (r: string) => void; onRemove: (r: string) => void; placeholder: string;
}) {
  const [draft, setDraft] = useState('');
  const add = () => { const r = normaliseRule(draft); if (r) { onAdd(r); setDraft(''); } };
  return (
    <Stack gap={2}>
      <Inline gap={2} align="baseline">
        <Text role="small" strong as="span">{title}</Text>
        <Text role="caption" as="span">{hint}</Text>
      </Inline>
      {rules.length > 0 && (
        <ul className={css.ruleList} aria-label={`${title} rule list`}>
          {rules.map((r) => {
            const n = counts[r];
            return (
              <li key={r} className={css.ruleRow}>
                <Text role="code" as="span">{r}</Text>
                {n === undefined ? <span /> : n > 0
                  ? <Text role="caption" as="span">{plural(n, 'match', 'matches')}</Text>
                  : <Inline gap={1} wrap={false}><StatusIcon status="failed" decorative /><Text role="caption" as="span" strong>matches nothing</Text></Inline>}
                <IconButton icon="x" size="sm" label={`Remove ${r}`} onClick={() => onRemove(r)} />
              </li>
            );
          })}
        </ul>
      )}
      <Inline gap={2} wrap={false}>
        <TextInput mono aria-label={label} value={draft} placeholder={placeholder} onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add(); } }} />
        <Button onClick={add} disabled={!draft.trim()} aria-label={`Add ${title.toLowerCase()} rule`}>Add</Button>
      </Inline>
    </Stack>
  );
}

function ExposePanel({ job, act, onSave, onSkip }: {
  job: BuildView;
  act: Act;
  onSave: (body: { profile: string; select: string[]; exclude: string[]; exclude_delete: boolean }) => void;
  onSkip: () => void;
}) {
  const allDeletes = job.actions.filter((a) => a.method === 'DELETE');
  const [mode, setMode] = useState('profile');
  const [profile, setProfile] = useState(job.expose?.profile ?? 'default');
  const [select, setSelect] = useState<string[]>(job.expose?.select.filter((s) => s !== 'name:*') ?? []);
  const [exclude, setExclude] = useState<string[]>(job.expose?.exclude ?? (allDeletes.length ? ['method:DELETE'] : []));
  const [q, setQ] = useState('');
  const [show, setShow] = useState('all');
  const [preview, setPreview] = useState<Preview | null>(null);
  const [previewErr, setPreviewErr] = useState<string | null>(null);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const seq = useRef(0);
  const running = job.status === 'running';

  // The runtime's resolver, live: the profile as a whole, then each rule on its own (match counts).
  useEffect(() => {
    const n = ++seq.current;
    const t = setTimeout(() => {
      post<Preview>(`builds/${job.id}/expose/preview`, { select, exclude, exclude_delete: false })
        .then((p) => { if (n === seq.current) { setPreview(p); setPreviewErr(null); } })
        .catch((e: Error) => { if (n === seq.current) setPreviewErr(e.message); });
      const rules = [...new Set([...select, ...exclude])];
      Promise.all(rules.map((r) => post<Preview>(`builds/${job.id}/expose/preview`, { select: [r], exclude: [] }).then((p) => [r, p.ok ? p.count : 0] as const).catch(() => [r, 0] as const)))
        .then((pairs) => { if (n === seq.current) setCounts(Object.fromEntries(pairs)); });
    }, 250);
    return () => clearTimeout(t);
  }, [job.id, select, exclude]);

  const total = preview?.total ?? job.actions.length;
  const complete = !!preview?.ok && preview.actions.length === preview.count;
  const exposed = new Set((preview?.ok ? preview.actions : []).map((a) => a.name));
  const exposedList = job.actions.filter((a) => exposed.has(a.name));
  const exposedDeletes = exposedList.filter((a) => a.method === 'DELETE');
  const qq = q.trim().toLowerCase();
  const rows = job.actions.filter((a) => (show === 'all' || (show === 'exposed') === exposed.has(a.name))
    && (!qq || `${a.name} ${a.path ?? ''} ${a.method ?? ''} ${a.tags.join(' ')}`.toLowerCase().includes(qq)));
  const profileErr = profile && !PROFILE_RE.test(profile) ? 'Lowercase letters, digits, - and _.' : undefined;
  const command = exposeCommand(job.connector_id, profile, select, exclude, false);
  const dead = [...select, ...exclude].find((r) => counts[r] === 0);
  const blocked = !profile ? 'Give the profile a name: lowercase letters, numbers, - or _.' : profileErr ? 'Fix the profile name.'
    : preview && !preview.ok ? preview.error ?? 'A rule is invalid.'
    : dead ? `${dead} matches nothing. Fix or remove it${exclude.includes(dead) ? ': a mistyped exclude would expose what it was meant to hide.' : '.'}`
    : preview && preview.count === 0 ? 'This profile would expose no actions.' : '';
  const yaml = [
    `connector: ${job.connector_id}`, `profile: ${profile || '<profile>'}`,
    'select:', ...(preview?.select ?? (select.length ? select : ['name:*'])).map((r) => `- ${r}`),
    ...(exclude.length ? ['exclude:', ...exclude.map((r) => `- ${r}`)] : []),
    'actions:', ...exposedList.map((a) => a.name).sort().map((n) => `- ${n}`),
  ].join('\n');

  return (
    <Stack gap={5}>
      <Text role="body" tone="fg2">
        An exposure profile serves only the actions this deployment needs, on REST, MCP, gRPC and ToolHive. Hidden actions are left out
        of every listing and refused if called. It limits what's served; who may call it is still up to scopes and tenancy.
      </Text>
      <div className={css.modes}>
        <RadioGroup label="Actions to serve" hideLabel value={mode} onChange={setMode} options={[
          { value: 'profile', label: 'Only the actions in a profile', description: 'Recommended. Keeps agent tool lists short and leaves out destructive calls.' },
          { value: 'all', label: `All ${total} actions`, description: 'No profile. Every operation in the spec is served.' },
        ]} />
      </div>
      {mode === 'all' ? (
        <Card padding="lg">
          <Stack gap={4} align="start">
            <Text role="body" tone="fg2">
              All {total} actions will be served{allDeletes.length ? `, including ${plural(allDeletes.length, 'DELETE action')}` : ''}. That's fine for a small API. For
              anything an agent uses, a profile keeps its tool list short and leaves out destructive calls.
            </Text>
            <Button variant="primary" iconRight="arrow-right" onClick={onSkip} loading={act.busy === 'skip'} disabled={running}>Continue to Test</Button>
          </Stack>
        </Card>
      ) : (
        <div className={css.split}>
          <Card padding="lg" as="section" aria-label="Profile rules">
            <Stack gap={5}>
              <Field label="Profile name" error={profileErr} hint={<>Chosen at run time with <Text role="code" as="span">NW_EXPOSE_PROFILE</Text>.</>}>
                <TextInput mono value={profile} onChange={(e) => setProfile(e.target.value.trim())} placeholder="read-only" />
              </Field>
              <RuleGroup title="Include" hint="Actions matching any rule" label="Include rules" rules={select} counts={counts} placeholder="path:/orders/** or method:GET"
                onAdd={(r) => setSelect((s) => (s.includes(r) ? s : [...s, r]))} onRemove={(r) => setSelect((s) => s.filter((x) => x !== r))} />
              {!select.length && <Text role="caption">No include rules: every action is included, minus the excludes.</Text>}
              <RuleGroup title="Exclude" hint="Removed from the included set" label="Exclude rules" rules={exclude} counts={counts} placeholder="method:DELETE"
                onAdd={(r) => setExclude((s) => (s.includes(r) ? s : [...s, r]))} onRemove={(r) => setExclude((s) => s.filter((x) => x !== r))} />
              <Text role="caption">
                Use <Text role="code" as="span">method:</Text>, <Text role="code" as="span">path:</Text>, <Text role="code" as="span">name:</Text> or <Text role="code" as="span">tag:</Text>.
                A bare word matches names. In globs, <Text role="code" as="span">*</Text> stays within one path segment and <Text role="code" as="span">**</Text> crosses them.
              </Text>
              <CodeBlock title="Command" code={commandLines(command, [])} wrap />
              {blocked && <Text role="small" tone="fg2"><span role="alert">{blocked}</span></Text>}
              <Inline>
                <Button variant="primary" onClick={() => onSave({ profile, select, exclude, exclude_delete: false })}
                  disabled={!!blocked || running} loading={act.busy === 'expose' || running}>Save profile and test</Button>
              </Inline>
              {job.error && job.status === 'failed' && <Callout kind="error">{job.error}</Callout>}
            </Stack>
          </Card>
          <Card padding="lg" as="section" aria-label="Resulting actions">
            <Stack gap={4}>
              <Inline gap={3} align="baseline" justify="between">
                <Text role="h3" as="h2"><span aria-live="polite">{preview ? (preview.ok ? `${preview.count} of ${preview.total} actions exposed` : 'Rule error') : 'Resolving…'}</span></Text>
                {complete && <Text role="code" as="span">{methodCounts(exposedList)}</Text>}
              </Inline>
              {exposedDeletes.length > 0 && (
                <Callout kind="warning" action={<Button size="sm" onClick={() => setExclude((s) => (s.includes('method:DELETE') ? s : [...s, 'method:DELETE']))}>Exclude DELETE</Button>}>
                  Exposes {plural(exposedDeletes.length, 'DELETE action')}: {exposedDeletes.map((a) => a.name).join(', ')}. Exclude {exposedDeletes.length === 1 ? 'it' : 'them'} unless callers really need to delete.
                </Callout>
              )}
              {preview && !preview.ok && <Callout kind="error">{preview.error}</Callout>}
              {previewErr && <Callout kind="error">{previewErr}</Callout>}
              <div className={css.findRow}>
                <SearchInput label="Find actions" placeholder="Find actions by keyword" size="sm" value={q} onChange={setQ} />
                <Segmented label="Show" size="sm" value={show} onChange={setShow} options={[
                  { value: 'all', label: `All ${total}` },
                  { value: 'exposed', label: `Exposed ${preview?.ok ? preview.count : '…'}` },
                  { value: 'hidden', label: `Hidden ${preview?.ok ? preview.total - preview.count : '…'}` },
                ]} />
              </div>
              <Text role="caption">Search only helps you find names to put in a rule. It isn't saved in the profile.</Text>
              <ul className={css.actionList} aria-label="Actions">
                {rows.map((a) => {
                  const on = exposed.has(a.name);
                  return (
                    <li key={a.name} className={css.actionRow} data-hidden={complete && !on ? 'true' : undefined}>
                      <StatusDot status={on ? 'ok' : 'idle'} mono />
                      <Text role="code" as="span" strong>{a.method ?? '—'}</Text>
                      <Text role="code" as="span">{a.name}</Text>
                      <Text role="caption" as="span" truncate>{a.path}</Text>
                      <Text role="caption" as="span">{complete ? (on ? 'Exposed' : 'Hidden') : ''}</Text>
                    </li>
                  );
                })}
                {rows.length === 0 && <li className={css.actionEmpty}><Text role="small" tone="muted">{q ? `No actions match “${q}”.` : 'No actions here.'}</Text></li>}
              </ul>
              <Disclosure summary={<>Preview <Text role="code" as="span">{`expose/${job.connector_id}/${profile || '<profile>'}.yaml`}</Text></>}>
                <CodeBlock code={yaml} bare maxLines={20} />
              </Disclosure>
            </Stack>
          </Card>
        </div>
      )}
    </Stack>
  );
}

const GH = (path: string) => `${DOCS_BASE}${path}`;

function DocsTab({ cid, file, opts, profile, select, exclude }: { cid: string; file: string | null; opts: BuildOptions; profile: string | null; select: string[]; exclude: string[] }) {
  const tenant = useEffectiveTenant() ?? '<tenant>';
  const id = cid || '<connector_id>';
  const prof = profile || 'read-only';
  const gen = commandLines(previewGenAll(id, file ?? '<spec.yaml>', opts));
  const expose = commandLines(profile ? exposeCommand(id, prof, select.filter((s) => s !== 'name:*'), exclude, false) : exposeCommand(id, prof, ['method:GET'], [], true), []);
  const steps = useMemo(() => [
    { title: 'Install node-wire', text: 'Needs Python 3.11, 3.12 or 3.13 and uv.', code: 'git clone https://github.com/AOT-Technologies/node-wire.git\ncd node-wire && uv sync --frozen --extra agents --dev' },
    { title: 'Generate the connector', text: 'One command runs code generation, the generator gate and, if you ask for them, the wheels and the MCP host, and wires up the config.', code: gen,
      note: 'Leave out --no-wheel or --no-mcp to build those too (the MCP host needs the wheels); --no-wire skips the config wiring; --force replaces an existing connector.' },
    { title: 'Choose the actions to expose', text: 'Optional. A profile serves only the actions it lists; the rest are left out of listings and refused if called. With no profile, every action is served.',
      code: `uv run nw expose search ${id} "<words>"\n${expose}\n\n# serve only that profile\nNW_EXPOSE_PROFILE=${prof} uv run node-wire`,
      note: `Profiles are saved to expose/${id}/<profile>.yaml.` },
    { title: 'Build a ToolHive server (optional)', text: 'Scope the same spec with AI and build a stacklok MCP server on the node-wire runtime.', code: `uv run nw gen-stacklok --path ${file ?? '<spec.yaml>'} --connector-id ${id}` },
    { title: 'Add a config for a tenant', text: 'A tenant can only use a connector once it has a named config for it. Calls without one get a 403. In the playground, open the connector on Connectors and add one there.',
      code: `curl -X POST localhost:8000/v1/connectors/${id}/configs \\\n  -H 'X-Tenant-ID: ${tenant}' \\\n  -H 'Content-Type: application/json' \\\n  -d '<config JSON>'` },
    { title: 'Use it', text: 'The connector appears on the Connectors page for that tenant, ready to test, use in Chat or add to a circuit.', code: '' },
  ], [gen, expose, id, prof, file, tenant]);
  return (
    <div className={css.docs}>
      <Text role="body" tone="fg2">Prefer your own machine? These are the same steps with the CLI installed locally.</Text>
      <ol className={css.docSteps}>
        {steps.map((s, i) => (
          <li key={s.title} className={css.docStep}>
            <span className={css.docNum} aria-hidden="true">{i + 1}</span>
            <Stack gap={3}>
              <Text role="h3">{s.title}</Text>
              <Text role="small" tone="fg2">{s.text}</Text>
              {s.code && <CodeBlock title="Command" code={s.code} wrap />}
              {s.note && <Text role="small" tone="muted">{s.note}</Text>}
            </Stack>
          </li>
        ))}
      </ol>
      <Card padding="md" variant="sunken">
        <div className={css.docNotes}>
          <Text role="small" tone="fg2"><strong>Don't hand-edit generated code.</strong> When the spec changes, run the generator again.</Text>
          <Text role="small" tone="fg2">
            <strong>Other commands:</strong> <Text role="code" as="span">nw gen-whl</Text> (wheels only), <Text role="code" as="span">nw gen-mcp</Text> (MCP host),{' '}
            <Text role="code" as="span">nw docker-build</Text>, <Text role="code" as="span">nw gen-stacklok</Text> (ToolHive),{' '}
            <Text role="code" as="span">nw expose resolve --check</Text> (fails CI when a profile is stale).
          </Text>
        </div>
      </Card>
      <Inline gap={4}>
        <TextLink external href={GH('docs/cli/nw-cli.md')}>Full CLI reference on GitHub</TextLink>
        <TextLink external href={GH('docs/cli/nw-connector-builder.md')}>Connector builder</TextLink>
        <TextLink external href={GH('docs/exposure.md')}>Exposure profiles</TextLink>
        <TextLink to="/connectors/build/ai">Build with AI instead</TextLink>
      </Inline>
    </div>
  );
}
