// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Build with AI (board 11): Resources (+ Review) → Build → Test → Publish, run by Claude Code headless.
import { useEffect, useRef, useState } from 'react';
import {
  Breadcrumb, Button, Callout, Card, Chip, DropZone, Field, IconButton, Inline, KeyValue, LinkButton, LiveLog,
  Stack, StatusDot, StatusIcon, StatusLine, Stepper, Text, TextArea, TextInput, TextLink, type RunStatus,
} from '../../ui';
import { API, del, patch, post } from '../../lib/api';
import { useStatus } from '../../lib/queries';
import { DEFAULT_LLM_MODEL, normalizeModelId, openAiModels, splitLocal } from '../../lib/aiModels';
import { ModelPicker } from '../models/ModelPicker';
import { plural } from '../../lib/format';
import {
  AI_RETRY_STEP, AI_STEPS, BUILD_MAX, MAX_LINKS, RESOURCE_MAX, aiStageIndex, allows, checklistState, connectorIdError, costText, fileToBase64, isRetryable, secondsText,
  type BuildView,
} from './buildModel';
import { ChecksPanel, DiscardedPanel, ErrorNote, JobStatus, PublishPanel, SpecRepairs, discardJob } from './BuildShared';
import { useAct, useBuildJob } from './useBuildJob';
import css from './Build.module.css';

/** The agent stopped on its login or API key: the fix is in AI models (or `claude login`). */
const authProblem = (error: string) => /log ?in|api key|x-api-key|401|authentication/i.test(error);

const RES_ACCEPT = '.json,.txt,.http,.har,.pdf,.yaml,.yml,.md';
const RES_STATUS: Record<string, RunStatus> = { waiting: 'waiting', reading: 'running', done: 'ok' };
const RES_WORD: Record<string, string> = { waiting: 'Waiting', reading: 'Reading', done: 'Done' };

export default function BuildAiPage() {
  const status = useStatus().data;
  const { jobId, job: jobQ, running, marks, attach, ensure, setView } = useBuildJob('ai');
  const job = jobQ.data;
  const act = useAct();
  const [viewing, setViewing] = useState<number | null>(null);
  const [editResources, setEditResources] = useState(false);
  const [cid, setCid] = useState('');
  const seeded = useRef<string | null>(null);

  useEffect(() => {
    if (job && seeded.current !== job.id) {
      seeded.current = job.id;
      if (job.connector_id) setCid(job.connector_id);
      setViewing(null);
      setEditResources(false);
    }
  }, [job]);

  const stageIdx = aiStageIndex(job?.stage);
  const shown = viewing ?? stageIdx;
  const published = job?.status === 'published';
  const steps = AI_STEPS.map((label, i) => ({ label, done: i < stageIdx || published }));
  const available = status?.claude_available ?? true;

  const startNew = () => { seeded.current = null; setCid(''); setViewing(null); setEditResources(false); act.setError(null); attach(null); };
  const call = (key: string, path: string, body?: unknown) => act.run(key, async () => setView(await post<BuildView>(path, body)));
  const discard = () => job && act.run('discard', async () => setView(await discardJob(job.id)));
  const cancel = () => job && call('cancel', `builds/${job.id}/cancel`);
  const startBuild = (answers: Record<string, string>, letAgentDecide: boolean) => job && act.run('answers', async () => {
    setView(await post<BuildView>(`builds/${job.id}/answers`, { answers, let_agent_decide: letAgentDecide }));
    setViewing(null);
  });
  const retry = () => {
    if (!job) return;
    if (job.stage === 'review') return call('retry', `builds/${job.id}/review`);
    if (job.stage === 'build') return startBuild(job.answers ?? {}, !!job.let_agent_decide);
    if (job.stage === 'test') return call('retry', `builds/${job.id}/test`);
  };

  return (
    <Stack gap={8}>
      <Stack gap={4}>
        <Breadcrumb items={[{ label: 'Connectors', to: '/connectors' }, { label: 'Build a connector', to: '/connectors/build' }, { label: 'Build with AI' }]} />
        <div className={css.headAi}>
          <Text role="h1">Build with AI</Text>
          {available && job?.status !== 'discarded' && (
            <Stepper steps={steps} current={shown} label="Build steps" onStepClick={(i) => { if (i <= stageIdx) setViewing(i === stageIdx ? null : i); }} />
          )}
        </div>
      </Stack>
      {!available ? (
        <Callout kind="warning" title="Build with AI needs Claude Code" action={<LinkButton to="/connectors/build" size="sm">Build from a spec instead</LinkButton>}>
          The playground runs Claude Code headless on this machine, with your own login. Install it (or set NW_CLAUDE_BIN to its path), log in,
          then restart the playground. If you already have an OpenAPI spec, the CLI flow doesn't need it.
        </Callout>
      ) : (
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
          {job && <Inline gap={3}><JobStatus job={job} />{job.cost_usd != null && <Text role="caption" as="span">Agent cost so far ≈ ${job.cost_usd.toFixed(2)}</Text>}</Inline>}
          <ErrorNote error={act.error} />
          {job?.error && job.status !== 'running' && job.status !== 'discarded' && (
            <Callout kind="error" title={job.status === 'cancelled' ? 'Cancelled' : 'The agent stopped'}
              action={(isRetryable(job.error) || job.status === 'cancelled') && job.stage in AI_RETRY_STEP && allows(job, AI_RETRY_STEP[job.stage])
                ? <Button size="sm" icon="rotate-ccw" onClick={retry} loading={act.busy === 'retry' || act.busy === 'answers'}>Retry</Button> : undefined}>
              <Stack gap={2}>
                <Text role="small">{job.error}</Text>
                {authProblem(job.error) && (
                  <Inline gap={3}>
                    <Text role="caption" as="span">{splitLocal(job.model) ? 'Update the API key in AI models, or pick another model.' : 'Run claude login on the server, or pick a model from an Anthropic provider.'}</Text>
                    <Button size="sm" variant="text" icon="sparkles" onClick={() => openAiModels(splitLocal(job.model) ? '' : 'claude-method')}>
                      {splitLocal(job.model) ? 'Open AI models' : 'Connect Claude with an API key'}
                    </Button>
                  </Inline>
                )}
              </Stack>
            </Callout>
          )}
          {job?.status === 'discarded' ? (
            <DiscardedPanel job={job} onNew={startNew} />
          ) : shown === 0 && (!job || job.stage === 'resources' || editResources) ? (
            <ResourcesPanel job={job} cid={cid} setCid={setCid} act={act} ensure={ensure} setView={setView}
              onReview={async () => {
                const ok = await act.run('review', async () => {
                  const id = await ensure(cid);
                  const v = await patch<BuildView>(`builds/${id}`, { connector_id: cid });
                  setView(v);
                  setView(await post<BuildView>(`builds/${id}/review`));
                  return true;
                });
                if (ok) { setEditResources(false); setViewing(null); }
              }} />
          ) : job && shown === 0 ? (
            <ReviewPanel job={job} busy={act.busy} onMore={() => setEditResources(true)} onStart={startBuild} onCancel={cancel} />
          ) : job && shown === 1 ? (
            <BuildPanel job={job} marks={marks} busy={act.busy} onCancel={cancel}
              onTest={() => act.run('test', async () => { setView(await post<BuildView>(`builds/${job.id}/test`)); setViewing(2); })}
              onActions={(body) => call('actions', `builds/${job.id}/actions`, body)} />
          ) : job && shown === 2 ? (
            <ChecksPanel job={job} busy={act.busy} onCancel={cancel}
              onRun={() => act.run('test', async () => { setView(await post<BuildView>(`builds/${job.id}/test`)); setViewing(2); })}
              onFix={() => act.run('fix', async () => { setView(await post<BuildView>(`builds/${job.id}/fix`)); setViewing(2); })}
              onContinue={() => setViewing(null)} />
          ) : job && shown === 3 ? (
            <Stack gap={5}>
              {(job.left_out?.length ?? 0) > 0 && (
                <Callout kind="info" title={`Left out: ${plural(job.left_out!.length, 'action')}`}>
                  {job.left_out!.map((l) => `${l.name} (${l.why})`).join(', ')}
                </Callout>
              )}
              <PublishPanel job={job} busy={act.busy} title={job.connector_id} onDiscard={discard}
                onPublish={(tenants) => call('publish', `builds/${job.id}/publish`, { tenants })} />
            </Stack>
          ) : null}
        </Stack>
      )}
    </Stack>
  );
}

type Act = ReturnType<typeof useAct>;

const NEXT = [
  { title: 'Review', text: 'The agent reads everything you added, shows what it found and asks about anything unclear (at most 4 questions).' },
  { title: 'Build', text: 'It drafts an OpenAPI spec and checks it with a check-only generator run. Nothing touches your checkout yet.' },
  { title: 'Test', text: 'Credential-free checks: the generator gate, tenant isolation, HTTPS-only and the SSRF guard.' },
  { title: 'Publish', text: 'Once every check that ran passes, nw gen-all writes the connector and you choose which tenants get it.' },
];

function ResourcesPanel({ job, cid, setCid, act, ensure, setView, onReview }: {
  job: BuildView | undefined;
  cid: string; setCid: (v: string) => void;
  act: Act;
  ensure: (cid?: string) => Promise<string>;
  setView: (v: BuildView) => void;
  onReview: () => void;
}) {
  const [notes, setNotes] = useState(job?.notes ?? '');
  // The job is created on the first file or link; a model picked before that waits here.
  const [pendingModel, setPendingModel] = useState<string | null>(null);
  const [linkOpen, setLinkOpen] = useState(false);
  const [link, setLink] = useState('');
  const [progress, setProgress] = useState<string | null>(null);
  const [localErr, setLocalErr] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const idErr = connectorIdError(cid);
  const resources = job?.resources ?? [];
  const links = job?.links ?? [];
  const used = resources.reduce((n, r) => n + r.size, 0);
  const running = job?.status === 'running';
  const idOk = !!cid && !idErr;

  const saveField = async (body: Record<string, unknown>) => {
    if (!job) return;
    await act.run('patch', async () => setView(await patch<BuildView>(`builds/${job.id}`, body)));
  };

  /** The job's id, creating it on first use; a model picked before then is saved onto it. */
  const ensureJob = async () => {
    const id = await ensure(idOk ? cid : '');
    if (!job && pendingModel) {
      setView(await patch<BuildView>(`builds/${id}`, { model: pendingModel }));
      setPendingModel(null);
    }
    return id;
  };

  const onFiles = async (files: File[]) => {
    setLocalErr(null);
    const bad = files.find((f) => f.size > RESOURCE_MAX);
    if (bad) { setLocalErr(`${bad.name}: files are limited to 20 MB.`); return; }
    if (used + files.reduce((n, f) => n + f.size, 0) > BUILD_MAX) { setLocalErr("A build's resources are limited to 50 MB in total."); return; }
    await act.run('upload', async () => {
      const id = await ensureJob();
      for (let i = 0; i < files.length; i++) {
        const f = files[i];
        setProgress(`Uploading ${i + 1} of ${files.length} · ${f.name}`);
        const content_b64 = await fileToBase64(f);
        setView(await post<BuildView>(`builds/${id}/resources`, { name: f.name, content_b64 }));
      }
    });
    setProgress(null);
  };

  const addLink = async () => {
    const u = link.trim();
    if (!/^https:\/\/\S+\.\S+/.test(u)) { setLocalErr('Enter a full https:// URL.'); return; }
    setLocalErr(null);
    setProgress(`Fetching ${u}`);
    const ok = await act.run('link', async () => {
      const id = await ensureJob();
      setView(await post<BuildView>(`builds/${id}/links`, { url: u }));
      return true;
    });
    setProgress(null);
    if (ok) { setLink(''); setLinkOpen(false); }
  };

  const blocked = !cid ? 'Name the connector first.' : idErr ? 'Fix the connector name.' : !resources.length ? 'Add at least one docs link or file first.' : '';

  return (
    <div className={css.main}>
      <Card padding="lg" as="section" aria-labelledby="res-title">
        <Stack gap={6}>
          <Stack gap={2}>
            <Text role="h2" id="res-title">What should the agent work from?</Text>
            <Text role="body" tone="fg2">
              Add the API docs and anything else you have. The agent reviews it all and asks about anything that's unclear before it builds.
            </Text>
          </Stack>
          <Field label="Connector name" hint="The connector ID: lowercase with underscores, for example lab_results." error={idErr}>
            <TextInput mono value={cid} placeholder="lab_results" autoComplete="off" spellCheck={false}
              onChange={(e) => setCid(e.target.value.trim())}
              onBlur={() => { if (job && idOk && cid !== job.connector_id) saveField({ connector_id: cid }); }} />
          </Field>
          <Stack gap={2}>
            {resources.length === 0 ? (
              <DropZone label="Docs and samples" size="lg" multiple accept={RES_ACCEPT} onFiles={onFiles}
                hint="Postman collections, sample requests and responses, HAR files, PDFs" />
            ) : (
              <Stack gap={2}>
                <Text role="small" strong as="span" tone="fg2">Docs and samples</Text>
                <ul className={css.sourceList} aria-label="Docs and samples">
                  {resources.map((r) => (
                    <li key={r.name} className={css.sourceRow}>
                      <Text role="label" as="span">{r.url ? 'Link' : 'File'}</Text>
                      <Text role="small" as="span" truncate>{r.url ?? r.name}</Text>
                      <Text role="caption" as="span">{formatSize(r.size)}</Text>
                      {job && !running ? (
                        <IconButton icon="x" size="sm" label={`Remove ${r.url ?? r.name}`}
                          onClick={() => act.run('remove', async () => setView(await del<BuildView>(`builds/${job.id}/resources/${encodeURIComponent(r.name)}`)))} />
                      ) : <span />}
                    </li>
                  ))}
                </ul>
              </Stack>
            )}
            <Inline gap={2}>
              {links.length < MAX_LINKS && !linkOpen && <Chip tone="dashed" icon="plus" onClick={() => setLinkOpen(true)}>Add a docs link</Chip>}
              <Chip tone="dashed" icon="plus" onClick={() => fileInput.current?.click()}>Upload files</Chip>
              <input ref={fileInput} type="file" hidden multiple accept={RES_ACCEPT} tabIndex={-1} aria-label="Upload files"
                onChange={(e) => { const f = e.target.files ? Array.from(e.target.files) : []; e.target.value = ''; if (f.length) onFiles(f); }} />
            </Inline>
            {linkOpen && (
              <Field label="Docs link" hint="The server fetches the page once (HTTPS only, private addresses blocked); the agent has no web access.">
                <Inline gap={2} wrap={false}>
                  <TextInput mono value={link} placeholder="https://docs.example.com/api" onChange={(e) => setLink(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') addLink(); }} />
                  <Button onClick={addLink} loading={act.busy === 'link'}>Add</Button>
                  <Button variant="text" onClick={() => { setLinkOpen(false); setLink(''); }}>Cancel</Button>
                </Inline>
              </Field>
            )}
            <Text role="caption">
              Postman v2.x, .json .txt .http samples, HAR files, PDFs up to 100 pages. 20 MB per file, 50 MB in total, up to {MAX_LINKS} docs links
              {links.length ? ` (${links.length} added)` : ''}.
            </Text>
            {progress && <StatusLine status="run">{progress}</StatusLine>}
            {localErr && <Callout kind="error">{localErr}</Callout>}
          </Stack>
          <Field label="Notes for the agent" optional>
            <TextArea rows={3} value={notes} placeholder="For example: only read endpoints, skip anything that deletes data"
              onChange={(e) => setNotes(e.target.value)} onBlur={() => { if (job && notes !== (job.notes ?? '')) saveField({ notes }); }} />
          </Field>
          <Stack gap={2}>
            <Text role="label" as="span">Agent model</Text>
            <ModelPicker kinds="claude" label="Agent model"
              value={normalizeModelId(job?.model ?? pendingModel) || DEFAULT_LLM_MODEL}
              onChange={(v) => (job ? saveField({ model: v }) : setPendingModel(v))} />
            <Text role="caption">Only Claude models can run this agent: the server's Claude Code login, or an Anthropic provider's API key from AI models.</Text>
          </Stack>
          <Inline gap={3}>
            <Button variant="primary" disabled={!!blocked || running} loading={act.busy === 'review'}
              onClick={async () => { if (job && notes !== (job.notes ?? '')) await saveField({ notes }); onReview(); }}>Review resources</Button>
            <Text role="caption" as="span">{blocked || `${plural(resources.length, 'resource')} ready to review`}</Text>
          </Inline>
        </Stack>
      </Card>
      <aside className={css.rail} aria-labelledby="next-title">
        <Text role="body" strong as="h2" id="next-title">What happens next</Text>
        <ol className={css.nextList}>
          {NEXT.map((n, i) => (
            <li key={n.title} className={css.nextStep}>
              <span className={css.nextNum} aria-hidden="true">{i + 1}</span>
              <Stack gap={1}>
                <Text role="small" strong as="span">{n.title}</Text>
                <Text role="small" tone="fg2">{n.text}</Text>
              </Stack>
            </li>
          ))}
        </ol>
        <Text role="caption">No credentials go into the build. Add a config on Connectors once it's published.</Text>
      </aside>
    </div>
  );
}

const formatSize = (n: number) => (n < 1024 ? `${n} B` : n < 1024 * 1024 ? `${Math.round(n / 1024)} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`);

const COVERAGE_DOT = { good: 'ok', partial: 'run', missing: 'idle' } as const;
const COVERAGE_WORD = { good: 'Covered', partial: 'Partly covered', missing: 'Not found' } as const;

function ReviewPanel({ job, busy, onMore, onStart, onCancel }: {
  job: BuildView;
  busy: string | null;
  onMore: () => void;
  onStart: (answers: Record<string, string>, letAgentDecide: boolean) => void;
  onCancel: () => void;
}) {
  const review = job.review;
  const running = job.status === 'running';
  const questions = review?.questions ?? [];
  const [answers, setAnswers] = useState<Record<string, string>>(job.answers ?? {});
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [agent, setAgent] = useState<Set<string>>(() => new Set(job.let_agent_decide ? questions.filter((q) => !job.answers?.[q.id]).map((q) => q.id) : []));
  const open = questions.filter((q) => !answers[q.id] && !agent.has(q.id));
  const answered = questions.length - open.length;
  const resources = job.resources ?? [];
  const done = resources.filter((r) => r.status === 'done').length;
  const answer = (id: string, v: string) => setAnswers({ ...answers, [id]: v });
  const change = (id: string) => {
    const next = { ...answers };
    delete next[id];
    setAnswers(next);
    setAgent((a) => { const n = new Set(a); n.delete(id); return n; });
  };
  const userAnswers = Object.fromEntries(Object.entries(answers).filter(([k]) => questions.some((q) => q.id === k)));

  return (
    <div className={css.half}>
      <Stack gap={4}>
        <Card padding="lg" as="section" aria-label="Resource review">
          <Stack gap={2}>
            <Inline justify="between" align="center">
              <Text role="h3" as="h2">What the agent found</Text>
              <Text role="code" as="span">{running ? `Reviewing ${Math.min(done + 1, resources.length)} of ${resources.length}` : `${resources.length} reviewed`}</Text>
            </Inline>
            <ul className={css.resourceList} aria-label="Resources">
              {resources.map((r) => (
                <li key={r.name} className={css.resourceRow}>
                  <StatusIcon status={RES_STATUS[r.status] ?? 'waiting'} label={RES_WORD[r.status] ?? r.status} />
                  <Stack gap={1}>
                    <Text role="small" strong truncate>{r.url ?? r.name}</Text>
                    {r.status === 'done'
                      ? <Text role="small" tone="fg2">{r.findings.length ? r.findings.join(' · ') : `${r.kind} · read, nothing new found`}</Text>
                      : <Text role="small" tone="fg2">{r.status === 'reading' ? 'Reading…' : 'Waiting'}</Text>}
                  </Stack>
                </li>
              ))}
            </ul>
            {review?.summary && <Text role="small" tone="fg2">{review.summary}</Text>}
          </Stack>
        </Card>
        {!running && review && (
          <Card padding="lg">
            <Stack gap={3}>
              <Text role="body" strong as="h3">Coverage</Text>
              {(review.coverage ?? []).map((c) => (
                <div key={c.area} className={css.coverageRow}>
                  <StatusDot status={COVERAGE_DOT[c.level] ?? 'idle'} />
                  <Text role="small" as="span">{c.area}</Text>
                  <Text role="caption" as="span">{c.note || COVERAGE_WORD[c.level] || c.level}</Text>
                </div>
              ))}
              {!review.coverage?.length && <Text role="small" tone="muted">The agent didn't report coverage.</Text>}
              <Inline><Button variant="text" size="sm" icon="plus" onClick={onMore}>Add more resources</Button></Inline>
            </Stack>
          </Card>
        )}
        {running && <Inline><Button variant="outline" size="sm" icon="square" onClick={onCancel} loading={busy === 'cancel'}>Cancel</Button></Inline>}
      </Stack>
      <Card padding="lg" as="section" aria-label="Clarifying questions">
        <Stack gap={4}>
          <Inline justify="between" align="baseline">
            <Text role="h3" as="h2">A few questions before building</Text>
            {!running && review && questions.length > 0 && <Text role="code" as="span">{answered} of {questions.length} answered</Text>}
          </Inline>
          {running || !review ? (
            <Text role="small" tone="fg2">Reading your resources. Questions show up here as soon as the agent has any.</Text>
          ) : (
            <>
              {questions.length === 0 && <Text role="small" tone="fg2">The agent has everything it needs.</Text>}
              {questions.map((q) => {
                const mine = answers[q.id];
                const isOpen = !mine && !agent.has(q.id);
                const shown = mine ? (q.options.find((o) => o.value === mine)?.label ?? mine) : '';
                return (
                  <Card key={q.id} padding="md" variant={isOpen ? 'default' : 'sunken'}>
                    <Stack gap={3}>
                      <div className={css.question}>
                        <Text role="label" as="span">Agent</Text>
                        <Text role="small" as="span">{q.question}</Text>
                      </div>
                      {q.reason && <Text role="caption">{q.reason}</Text>}
                      {isOpen ? (
                        <Stack gap={2}>
                          <Inline gap={2} role="group" aria-label="Answers">
                            {q.options.slice(0, 2).map((o) => <Button key={o.value} size="sm" onClick={() => answer(q.id, o.value)}>{o.label}</Button>)}
                          </Inline>
                          {q.allow_free !== false && (
                            <Inline gap={2} wrap={false}>
                              <TextInput size="sm" aria-label={`Your own answer: ${q.question}`} placeholder="Or type your own answer" value={typed[q.id] ?? ''}
                                onChange={(e) => setTyped({ ...typed, [q.id]: e.target.value })}
                                onKeyDown={(e) => { if (e.key === 'Enter' && typed[q.id]?.trim()) answer(q.id, typed[q.id].trim()); }} />
                              <Button size="sm" disabled={!typed[q.id]?.trim()} onClick={() => answer(q.id, typed[q.id].trim())}>Answer</Button>
                            </Inline>
                          )}
                        </Stack>
                      ) : (
                        <Inline gap={2} justify="between" wrap={false}>
                          <Inline gap={2} wrap={false}>
                            <StatusDot status="ok" />
                            <Text role="small" as="span">{mine ? <><Text role="small" tone="muted" as="span">You:</Text> {shown}</> : <Text role="small" tone="muted" as="span">The agent decides</Text>}</Text>
                          </Inline>
                          <Button variant="text" size="sm" onClick={() => change(q.id)}>Change</Button>
                        </Inline>
                      )}
                    </Stack>
                  </Card>
                );
              })}
              <div className={css.questionsFoot}>
                <Button variant="primary" onClick={() => onStart(userAnswers, agent.size > 0)} disabled={open.length > 0} loading={busy === 'answers'}>Start build</Button>
                {open.length > 0 && (
                  <Button variant="text" onClick={() => setAgent((a) => new Set([...a, ...open.map((q) => q.id)]))}>Let the agent decide the rest</Button>
                )}
              </div>
            </>
          )}
        </Stack>
      </Card>
    </div>
  );
}

function BuildPanel({ job, marks, busy, onCancel, onTest, onActions }: {
  job: BuildView;
  marks: string[];
  busy: string | null;
  onCancel: () => void;
  onTest: () => void;
  onActions: (body: { leave_out?: string[]; restore?: string[] }) => void;
}) {
  const items = checklistState(job, [...new Set([...(job.checklist ?? []), ...marks])]);
  const running = job.status === 'running';
  const built = !running && (job.status === 'succeeded' || job.stage !== 'build') && job.actions.length > 0;
  const pending = job.pending_actions ?? { leave_out: [], restore: [] };
  const leaving = new Set(pending.leave_out);
  const restoring = new Set(pending.restore);
  const leftNames = new Set((job.left_out ?? []).map((l) => l.name));
  const leftOut = (job.left_out ?? []).filter((l) => !job.actions.some((a) => a.name === l.name));
  const step = items.findIndex((it) => it.status === 'running');
  const included = job.actions.filter((a) => !leftNames.has(a.name) && !leaving.has(a.name)).length;
  const meta = running ? `Working… step ${(step < 0 ? 0 : step) + 1} of ${items.length}`
    : built ? [secondsText(job.duration_ms) && `Done in ${secondsText(job.duration_ms)}`, costText(job.cost_usd)].filter(Boolean).join(' · ') || 'Done'
    : job.status === 'failed' ? 'Stopped' : job.status === 'cancelled' ? 'Cancelled' : '';

  return (
    <div className={css.half}>
      <Card padding="lg" as="section" aria-label="Agent activity">
        <Stack gap={4}>
          <Inline justify="between" align="center">
            <Text role="h3" as="h2">Agent activity</Text>
            <Text role="code" as="span">{meta}</Text>
          </Inline>
          <ol className={css.resourceList} aria-label="Build checklist">
            {items.map((it) => (
              <li key={it.id} className={css.checklistRow}>
                <StatusIcon status={it.status} label={it.status.replace('_', ' ')} />
                <Text role="small" strong={it.status === 'running'} tone={it.status === 'waiting' || it.status === 'not_run' ? 'muted' : undefined}>{it.label}</Text>
              </li>
            ))}
          </ol>
          <LiveLog label="Agent log" lines={job.log} maxHeight="sm" placeholder="The agent's steps show up here." />
          <Inline gap={3}>
            {running ? (
              <Button variant="outline" onClick={onCancel} loading={busy === 'cancel'}>Cancel build</Button>
            ) : built ? (
              <Button variant="primary" onClick={onTest} loading={busy === 'test'}>Run the tests</Button>
            ) : null}
          </Inline>
        </Stack>
      </Card>
      <Stack gap={4}>
        <Card padding="lg" as="section" aria-label="Draft connector">
          <Stack gap={5}>
            <Stack gap={3}>
              <Text role="h3" as="h2">Draft connector</Text>
              <Card padding="md" variant="sunken">
                <KeyValue items={[
                  { key: 'Connector ID', value: job.connector_id, mono: true },
                  { key: 'Spec', value: job.actions.length ? 'OpenAPI 3 · draft' : 'Not drafted yet' },
                  { key: 'Actions', value: job.actions.length ? `${included} of ${job.actions.length} included` : '—' },
                ]} />
              </Card>
              {built && <TextLink href={`${API}/builds/${job.id}/spec`}>Download the draft OpenAPI spec</TextLink>}
            </Stack>
            <Stack gap={3}>
              <Inline justify="between" align="baseline">
                <Text role="body" strong as="h3">Actions</Text>
                <Text role="caption" as="span">Click to leave one out</Text>
              </Inline>
              {job.actions.length === 0 ? (
                <Text role="small" tone="muted">Appear here as the agent finds them.</Text>
              ) : (
                <Inline gap={2}>
                  {job.actions.map((a) => leftNames.has(a.name) && !leaving.has(a.name) ? (
                    <Chip key={a.name} tone="dashed" icon={restoring.has(a.name) ? 'rotate-ccw' : 'eye-off'}
                      label={restoring.has(a.name) ? `${a.name}: restoring after this step` : `${a.name} is left out. Click to restore it.`}
                      onClick={() => onActions({ restore: [a.name] })}>{a.name}</Chip>
                  ) : leaving.has(a.name) ? (
                    <Chip key={a.name} tone="dashed" icon="eye-off" label={`${a.name}: leaving out after this step. Click to keep it.`} onClick={() => onActions({ restore: [a.name] })}>{a.name}</Chip>
                  ) : (
                    <Chip key={a.name} tone="code" label={`Leave out ${a.name}`} onClick={() => onActions({ leave_out: [a.name] })}>{a.name}</Chip>
                  ))}
                </Inline>
              )}
              {leftOut.length > 0 && (
                <Stack gap={2}>
                  <Text role="small" tone="fg2">Left out: {leftOut.map((l) => `${l.name}${l.why ? ` (${l.why})` : ''}`).join(', ')}.</Text>
                  <Inline gap={2}>
                    {leftOut.map((l) => (
                      <Chip key={l.name} tone="dashed" icon={restoring.has(l.name) ? 'rotate-ccw' : 'plus'}
                        label={restoring.has(l.name) ? `${l.name}: restoring after this step` : `Restore ${l.name}`}
                        onClick={() => onActions({ restore: [l.name] })}>{l.name}</Chip>
                    ))}
                  </Inline>
                </Stack>
              )}
              {(leaving.size > 0 || restoring.size > 0) && (
                <Text role="caption">{running ? 'Changes apply after the current step.' : 'Applying your changes…'}</Text>
              )}
            </Stack>
          </Stack>
        </Card>
        <SpecRepairs repairs={job.repairs} />
        {job.summary && (
          <Card padding="lg">
            <Stack gap={3}>
              <Text role="body" strong as="h3">Build summary</Text>
              <pre className={css.summary} tabIndex={0} aria-label="Build summary">{job.summary}</pre>
            </Stack>
          </Card>
        )}
      </Stack>
    </div>
  );
}
