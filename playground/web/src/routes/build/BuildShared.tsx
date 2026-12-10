// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Pieces both build flows share: Test (checks), Publish, the done screen, Discard.
import { useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import {
  AlertDialog, Button, Callout, Card, CheckboxRow, Chip, CodeBlock, Disclosure, Icon, Inline, KeyValue, LinkButton, LiveLog, Stack, StatusIcon, Text, TextLink,
  type RunStatus,
} from '../../ui';
import { API, ApiError, post } from '../../lib/api';
import { useEffectiveTenant, useStatus, useTenants } from '../../lib/queries';
import { useTenant } from '../../lib/tenant';
import { plural } from '../../lib/format';
import { allows, CHECK_GROUPS, CHECK_INFO, checkGroup, checksSummary, servedText, type BuildView } from './buildModel';
import css from './Build.module.css';

export function ErrorNote({ error }: { error: Error | null }) {
  if (!error) return null;
  const trace = error instanceof ApiError && error.traceId ? ` (trace ${error.traceId})` : '';
  return <Callout kind="error" title="That didn't work">{error.message}{trace}</Callout>;
}

/** Spec defects the generator fixed so no operation was lost; the spec the user gave is unchanged. */
export function SpecRepairs({ repairs }: { repairs?: BuildView['repairs'] }) {
  const list = (repairs ?? []).filter((r) => r.rule !== 'more');
  if (!list.length) return null;
  const more = (repairs ?? []).find((r) => r.rule === 'more')?.more ?? 0;
  return (
    <Callout kind="info" title={`${plural(list.length + more, 'spec defect')} repaired`}>
      <Stack gap={2}>
        <Text role="small">The generator fixed these so no operation was lost. Your spec file is unchanged.</Text>
        <Disclosure summary="What changed">
          <Stack gap={1}>
            {list.slice(0, 50).map((r, i) => (
              <Text key={i} role="small"><Text role="code" as="span">{r.where || r.rule}</Text>{r.reason ? `: ${r.reason}` : ''}</Text>
            ))}
            {list.length > 50 && <Text role="caption" tone="muted">…and {list.length - 50 + more} more in report.json.</Text>}
          </Stack>
        </Disclosure>
      </Stack>
    </Callout>
  );
}

type CheckRow = {
  key: string;
  group: string;
  label: string;
  status: RunStatus;
  result: string;
  how?: string;
  detail?: string;
  fix?: string | null;
  reason?: string;
};

const NOT_CHECKED = 'Not checked';

function checkRows(job: BuildView): CheckRow[] {
  const profile = job.expose?.profile ?? null;
  const ran: CheckRow[] = (job.checks ?? []).map((c) => ({
    key: c.id,
    group: checkGroup(c.id),
    label: c.label,
    status: c.status === 'passed' ? 'ok' : c.status === 'failed' ? 'failed' : 'running',
    result: c.status === 'passed' ? 'pass' : c.status === 'failed' ? 'fail' : 'running',
    how: CHECK_INFO[c.id]?.how(profile),
    detail: c.detail,
    fix: c.fix,
  }));
  const order = (g: string) => { const i = (CHECK_GROUPS as readonly string[]).indexOf(g); return i < 0 ? CHECK_GROUPS.length : i; };
  ran.sort((a, b) => order(a.group) - order(b.group));
  const skipped: CheckRow[] = (job.not_checked?.length ? job.not_checked : DEFAULT_NOT_CHECKED).map((n) => ({
    key: `nc-${n.id}`, group: NOT_CHECKED, label: n.label, status: 'skipped', result: 'not checked', reason: n.reason,
  }));
  return [...ran, ...skipped];
}

/** Test stage (boards 10/11): grouped checks on the left, the picked one's detail on the right. */
export function ChecksPanel({ job, busy, onRun, onFix, onContinue, onCancel }: {
  job: BuildView;
  busy: string | null;
  onRun: () => void;
  /** AI only: the resumed session fixes the spec, regenerates and re-checks. */
  onFix?: () => void;
  onContinue: () => void;
  onCancel: () => void;
}) {
  const running = job.status === 'running';
  const checks = job.checks ?? [];
  const failed = checks.filter((c) => c.status === 'failed');
  const ranAll = checks.length > 0 && !running;
  const passed = ranAll && job.checks_passed === true;
  const rows = checkRows(job);
  const [picked, setPicked] = useState<string | null>(null);
  const sel = rows.find((r) => r.key === picked) ?? rows.find((r) => r.status === 'failed') ?? rows[0];
  const groups = [...new Set(rows.map((r) => r.group))];
  return (
    <div className={css.half}>
      <Card padding="lg">
        <Stack gap={4}>
          <Inline justify="between" align="baseline">
            <Text role="h3">Checks</Text>
            <Text role="small" tone="fg2" as="span">{running ? 'Running…' : checksSummary(checks)}</Text>
          </Inline>
          <Text role="small" tone="fg2">
            Only checks node-wire can really perform without credentials run here. Once published, add a config on
            Connectors and use Test connection to call the API for real.
          </Text>
          {checks.length === 0 && !running && <Text role="small" tone="muted">No checks run yet.</Text>}
          {groups.map((g) => (
            <div key={g} className={css.checkGroup} role="group" aria-label={g}>
              <Text role="label">{g}</Text>
              {rows.filter((r) => r.group === g).map((r) => (
                <button key={r.key} type="button" className={css.checkRow} data-control="" aria-pressed={r.key === sel?.key} onClick={() => setPicked(r.key)}>
                  <StatusIcon status={r.status} label={r.result} />
                  <Text role="small" as="span" strong={r.status === 'failed'}>{r.label}</Text>
                  <Text role="code" as="span">{r.result}</Text>
                </button>
              ))}
              {g === CHECK_GROUPS[CHECK_GROUPS.length - 1] && running && (
                <div className={css.checkRow}>
                  <StatusIcon status="running" label="running" />
                  <Text role="small" tone="muted" as="span">Running the next checks…</Text>
                </div>
              )}
            </div>
          ))}
          {running && !checks.some((c) => checkGroup(c.id) === CHECK_GROUPS[CHECK_GROUPS.length - 1]) && (
            <Inline gap={3}><StatusIcon status="running" label="running" /><Text role="small" tone="muted" as="span">Running the checks…</Text></Inline>
          )}
        </Stack>
      </Card>
      <Stack gap={4}>
        {sel && (
          <Card padding="lg" aria-label="Check detail" role="region">
            <Stack gap={3}>
              <Text role="label">{sel.group} · {sel.result}</Text>
              <Text role="h3">{sel.label}</Text>
              {sel.reason ? (
                <Stack gap={2}>
                  <Text role="label">Why it isn't checked</Text>
                  <Text role="small" tone="fg2">{sel.reason}</Text>
                </Stack>
              ) : (
                <>
                  {sel.how && (
                    <Stack gap={2}>
                      <Text role="label">How it was tested</Text>
                      <CodeBlock code={sel.how} bare wrap />
                    </Stack>
                  )}
                  {sel.detail && (
                    <Stack gap={2}>
                      <Text role="label">Result</Text>
                      <Text role="small" tone="fg2">{sel.detail}</Text>
                    </Stack>
                  )}
                  {sel.status === 'failed' && (sel.fix || onFix) && (
                    <Card padding="md" variant="sunken">
                      <Stack gap={3}>
                        {sel.fix && <Text role="small"><strong>Suggested fix:</strong> {sel.fix}</Text>}
                        {onFix && <Inline><Button variant="primary" size="sm" icon="wand" onClick={onFix} loading={busy === 'fix'}>Fix and retest</Button></Inline>}
                      </Stack>
                    </Card>
                  )}
                </>
              )}
            </Stack>
          </Card>
        )}
        <Inline gap={3}>
          {running ? (
            <Button variant="outline" icon="square" onClick={onCancel} loading={busy === 'cancel'}>Cancel</Button>
          ) : passed ? (
            <>
              <Button variant="primary" iconRight="arrow-right" onClick={onContinue}>Continue to publish</Button>
              <Button variant="text" icon="refresh" onClick={onRun} loading={busy === 'test'}>Run again</Button>
            </>
          ) : (
            <>
              {onFix && failed.length > 0 && !sel?.fix && sel?.status !== 'failed' && (
                <Button variant="primary" icon="wand" onClick={onFix} loading={busy === 'fix'}>Fix and retest</Button>
              )}
              <Button variant={onFix && failed.length ? 'outline' : 'primary'} icon="play" onClick={onRun} loading={busy === 'test'}>
                {checks.length ? 'Run the checks again' : 'Run the checks'}
              </Button>
            </>
          )}
        </Inline>
        {ranAll && !passed && <Text role="small" tone="muted">All checks must pass before you can publish.</Text>}
        {job.log.length > 0 && <LiveLog label="Output" lines={job.log} maxHeight="sm" />}
      </Stack>
    </div>
  );
}

const DEFAULT_NOT_CHECKED = [
  { id: 'live_calls', label: 'Live action calls and output-model match', reason: 'No credentials in the build flow. Add a config on Connectors, then Test connection.' },
  { id: 'secret_leak', label: 'Secrets absent from logs, traces and errors', reason: 'Needs real credentials to observe; there are none in the build flow.' },
  { id: 'oauth', label: 'OAuth token request and refresh', reason: "Generated connectors use a host-supplied bearer token; they don't run OAuth flows." },
  { id: 'rate_limit', label: '429 and Retry-After handling', reason: 'No fault injection yet, and Retry-After is not honoured by the runtime.' },
  { id: 'breaker', label: '503 and the circuit breaker', reason: 'No fault injection harness to force upstream failures.' },
];

/** Publish stage: tick tenants, publish; the done screen once published. */
export function PublishPanel({ job, busy, onPublish, onDiscard, title }: {
  job: BuildView;
  busy: string | null;
  onPublish: (tenants: string[]) => void;
  onDiscard: () => void;
  title: string;
}) {
  const status = useStatus().data;
  const multi = !!status?.multitenancy;
  const tenants = useTenants(multi);
  const current = useEffectiveTenant();
  const [picked, setPicked] = useState<Record<string, boolean> | null>(null);
  const on = picked ?? (current ? { [current]: true } : {});
  const chosen = Object.keys(on).filter((k) => on[k]);

  if (job.status === 'published' || job.stage === 'done') return <DonePanel job={job} busy={busy} onDiscard={onDiscard} />;
  const running = job.status === 'running';
  return (
    <div className={css.narrow}>
      <Card padding="lg" as="section" aria-labelledby="pub-title">
        <Stack gap={6}>
          <Stack gap={2}>
            <Text role="h2" id="pub-title">Publish {title}</Text>
            <Text role="body" tone="fg2">
              All {plural(job.checks.length, 'check')} passed. Publishing adds it to Connectors for the tenants you choose.
            </Text>
          </Stack>
          <Card padding="md" variant="sunken">
            <KeyValue layout="grid" items={[
              { key: 'Connector ID', value: job.connector_id, mono: true },
              { key: 'Actions served', value: servedText(job) },
              ...(job.spec ? [{ key: 'Spec', value: job.spec.filename, mono: true }] : []),
            ]} />
          </Card>
          {multi ? (
            <Stack gap={2}>
              <Text role="small" strong as="span">Make it available to</Text>
              {tenants.isLoading && <Text role="small" tone="muted">Loading tenants…</Text>}
              {(tenants.data ?? []).map((t) => (
                <CheckboxRow key={t} title={t} checked={!!on[t]} onChange={(v) => setPicked({ ...on, [t]: v })}
                  description="No config yet. Add one after publishing." />
              ))}
              {tenants.data && tenants.data.length === 0 && <Text role="small" tone="muted">No tenants yet. Add one on Tenants; you can enable it later.</Text>}
            </Stack>
          ) : (
            <Text role="small" tone="fg2">Single-tenant mode: it's available to the default tenant once published.</Text>
          )}
          <Inline gap={4}>
            <Button variant="primary" onClick={() => onPublish(chosen)} loading={busy === 'publish' || running} disabled={!allows(job, 'publish')}>Publish connector</Button>
            {job.spec?.url ? <TextLink href={job.spec.url}>Open the OpenAPI spec</TextLink> : <TextLink href={`${API}/builds/${job.id}/spec`}>Download the OpenAPI spec</TextLink>}
          </Inline>
          <Text role="caption">
            Nothing is committed: the generated package and the edits it makes stay in your checkout until you commit them or Discard.
            Public REST routes and /docs list it after the next restart.
          </Text>
          <DiscardButton job={job} busy={busy} onDiscard={onDiscard} />
        </Stack>
      </Card>
      {job.log.length > 0 && <LiveLog label="Output" lines={job.log} maxHeight="sm" />}
    </div>
  );
}

function DonePanel({ job, busy, onDiscard }: { job: BuildView; busy: string | null; onDiscard: () => void }) {
  const navigate = useNavigate();
  const setTenant = useTenant((s) => s.setTenant);
  const pub = job.publish;
  const tenants = pub?.tenants ?? [];
  const open = (t?: string) => { if (t) setTenant(t); navigate({ to: '/connectors/$id', params: { id: job.connector_id } }); };
  return (
    <div className={css.narrow}>
      <Card padding="lg" variant="feature" as="section" role="status">
        <Stack gap={4} align="start">
          <StatusIcon status="ok" size={20} decorative />
          <Text role="h2">{job.connector_id} is live</Text>
          <Text role="body" tone="fg2">
            {tenants.length
              ? `It's on the Connectors page for ${tenants.join(' and ')} as “not set up”: add a config there to use it.`
              : "It's loaded in this playground. Add a config on Connectors to use it."}
            {' '}{pub?.restart_note ?? 'Public REST routes and /docs list it after the next restart.'}
          </Text>
          <Inline gap={3}>
            {tenants.length > 1 ? tenants.map((t) => (
              <Button key={t} variant="primary" onClick={() => open(t)}>Set up for {t}</Button>
            )) : (
              <Button variant="primary" onClick={() => open(tenants[0])}>Open connector</Button>
            )}
            <LinkButton to="/chat" variant="outline">Try it in Chat</LinkButton>
            {job.spec?.url ? <TextLink href={job.spec.url}>Open the OpenAPI spec</TextLink> : <TextLink href={`${API}/builds/${job.id}/spec`}>Download the OpenAPI spec</TextLink>}
          </Inline>
        </Stack>
      </Card>
      {pub?.profile_hint && (
        <Stack gap={2}>
          <Text role="small" tone="fg2">To serve only the actions in your profile, start node-wire with:</Text>
          <CodeBlock title="Environment" code={pub.profile_hint} />
        </Stack>
      )}
      <TouchedFiles files={job.touched} />
      <DiscardButton job={job} busy={busy} onDiscard={onDiscard} />
    </div>
  );
}

export function TouchedFiles({ files }: { files: string[] }) {
  if (!files.length) return null;
  return (
    <Stack gap={2}>
      <Text role="label">Files this build touched ({files.length})</Text>
      <Text role="small" tone="fg2">Nothing is committed. Review them with git, or Discard to put them back.</Text>
      <CodeBlock title="Touched files" code={files.join('\n')} maxLines={12} />
    </Stack>
  );
}

/** Discard with an AlertDialog: removes the generated package and reverts this build's edits. */
export function DiscardButton({ job, busy, onDiscard }: { job: BuildView; busy: string | null; onDiscard: () => void }) {
  const [open, setOpen] = useState(false);
  const files = job.touched.length;
  return (
    <>
      <Inline gap={2}>
        <Button variant="danger" size="sm" icon="trash" onClick={() => setOpen(true)}>Discard this build</Button>
      </Inline>
      <AlertDialog
        open={open}
        onClose={() => setOpen(false)}
        title={`Discard ${job.connector_id || 'this build'}?`}
        body={files
          ? `Removes the generated package and reverts the ${plural(files, 'file')} this build changed. Files changed since then are left as they are.${job.status === 'published' ? ' The connector stays loaded in this server until it restarts.' : ''}`
          : 'Nothing in your checkout was changed yet; this just closes the build.'}
        confirmLabel="Discard"
        busy={busy === 'discard'}
        onConfirm={() => { setOpen(false); onDiscard(); }}
      />
    </>
  );
}

/** After Discard: what was reverted and what was left. */
export function DiscardedPanel({ job, onNew }: { job: BuildView; onNew: () => void }) {
  const d = job.discard;
  return (
    <Stack gap={5}>
      <Callout kind="info" title="Build discarded" action={<Button variant="primary" size="sm" icon="plus" onClick={onNew}>Start a new build</Button>}>
        {d?.reverted.length ? `Reverted ${plural(d.reverted.length, 'path')}.` : 'Nothing needed reverting.'}
        {d?.note ? ` ${d.note}` : ''}
      </Callout>
      {d && d.reverted.length > 0 && <CodeBlock title="Reverted" code={d.reverted.join('\n')} maxLines={12} />}
      {d && d.skipped.length > 0 && (
        <Stack gap={2}>
          <Inline gap={2}><Icon name="alert-triangle" /><Text role="small" strong>Left as is</Text></Inline>
          <CodeBlock title="Skipped" code={d.skipped.join('\n')} />
        </Stack>
      )}
    </Stack>
  );
}

/** "Build #… · status" chip line under the stepper. */
export function JobStatus({ job }: { job: BuildView }) {
  const word = job.status === 'idle' ? 'not run' : job.status;
  const tone = job.status === 'failed' ? 'fail' : job.status === 'running' ? 'run' : job.status === 'succeeded' || job.status === 'published' ? 'ok' : 'idle';
  return <Chip tone="status" status={tone}>{job.connector_id || 'unnamed'} · {word}</Chip>;
}

export async function discardJob(id: string) {
  return post<BuildView>(`builds/${id}/discard`);
}
