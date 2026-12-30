// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Import a connector someone exported: choose the file → see what's in it → import → open it.
import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button, Callout, CheckboxRow, CodeBlock, Dialog, Disclosure, DropZone, KeyValue, LinkButton, LiveLog, Stack, Text } from '../../ui';
import { API, post } from '../../lib/api';
import { useEventStream } from '../../lib/sse';
import type { Build, ConnectorBundle } from '../../lib/types';
import { plural } from '../../lib/format';
import { applyBuildEvent, fileToBase64 } from '../build/buildModel';
import { ErrorNote } from '../build/BuildShared';
import { useAct } from '../build/useBuildJob';

type ImportJob = Build & { bundle: ConnectorBundle };
export const IMPORT_MAX = 5 * 1024 * 1024;

export function ImportDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { busy, error, setError, run } = useAct();
  const [job, setJob] = useState<ImportJob | null>(null);
  const [replace, setReplace] = useState(false);
  const running = job?.status === 'running';
  const done = job?.status === 'published';

  const refresh = () => {
    void qc.invalidateQueries({ queryKey: ['connectors'] });
    void qc.invalidateQueries({ queryKey: ['connector'] });
    void qc.invalidateQueries({ queryKey: ['readme'] });
    void qc.invalidateQueries({ queryKey: ['schema'] });
  };
  useEventStream(job && running ? `${API}/builds/${job.id}/events` : null, (event, data) => {
    setJob((old) => (applyBuildEvent(old ?? undefined, event, data) as ImportJob | undefined) ?? null);
    if (event === 'build_finished') refresh();
  });

  const choose = (file: File) => run('choose', async () => {
    if (file.size > IMPORT_MAX) throw new Error('Connector files are limited to 5 MB.');
    setReplace(false);
    setJob(await post<ImportJob>('imports', { content_b64: await fileToBase64(file) }));
  });
  const step = (name: 'install' | 'cancel' | 'discard', body?: unknown) => run(name, async () => {
    setJob(await post<ImportJob>(`imports/${job!.id}/${name}`, body));
  });
  const reset = () => { setJob(null); setReplace(false); setError(null); };
  const close = () => {
    if (!running) {
      // A file that was only looked at leaves nothing behind.
      if (job && !done && job.status !== 'discarded') void post(`imports/${job.id}/discard`).catch(() => {});
      reset();
    }
    onClose();
  };

  const b = job?.bundle;
  const blocked = !!b?.problems.length;
  const footer = !job || job.status === 'discarded' ? undefined : running ? (
    <Button variant="text" loading={busy === 'cancel'} onClick={() => step('cancel')}>Cancel import</Button>
  ) : done ? (
    <>
      <Button variant="text" loading={busy === 'discard'} onClick={async () => { await step('discard'); refresh(); }}>Undo import</Button>
      <LinkButton variant="primary" to="/connectors/$id" params={{ id: job.connector_id }}>Open connector</LinkButton>
    </>
  ) : (
    <>
      <Button variant="text" onClick={close}>Cancel</Button>
      <Button variant="primary" loading={busy === 'install'} disabled={blocked || (b!.exists && !replace)}
        onClick={() => step('install', { replace })}>
        {b!.exists ? 'Replace connector' : 'Import connector'}
      </Button>
    </>
  );

  return (
    <Dialog open={open} onClose={close} size="lg" title="Import a connector" footer={footer}
      description="Add a connector that someone exported from their node-wire.">
      <Stack gap={5}>
        <ErrorNote error={error} />
        {!job && (
          <DropZone label="Connector file" size="lg" accept=".zip" onFiles={([f]) => void choose(f)}
            hint={busy === 'choose' ? 'Checking the file…' : 'The .zip from Export, exactly as it was sent to you.'} />
        )}
        {job && b && !running && !done && job.status !== 'discarded' && (
          <>
            <KeyValue items={[
              { key: 'Connector', value: `${b.connector_id} ${b.version}`, mono: true },
              ...(b.exists ? [{ key: 'Here now', value: b.installed_version ?? 'unknown version', mono: true }] : []),
              { key: 'Exported with', value: `node-wire ${b.exported_with}`, mono: true },
              { key: 'Contents', value: plural(b.file_count, 'file') },
              { key: 'Secrets to add', value: b.secrets.join(', ') || 'None', mono: b.secrets.length > 0 },
            ]} />
            <Disclosure summary="Its settings">
              <CodeBlock code={JSON.stringify(b.entry, null, 2)} />
            </Disclosure>
            {job.error && <Callout kind="error" title="Not imported">{job.error}</Callout>}
            {b.problems.map((p) => <Callout key={p} kind="error" title="This can't be imported here">{p}</Callout>)}
            {b.warnings.map((w) => <Callout key={w} kind="warning">{w}</Callout>)}
            {!blocked && (
              <Callout kind="warning" title="Only import files from people you trust">
                Importing runs this connector's code on the server, with access to every tenant's secrets.
              </Callout>
            )}
            {b.exists && !blocked && (
              <CheckboxRow checked={replace} onChange={setReplace} title={`Replace ${b.connector_id}`}
                description="Overwrites the version that is here now. Its configs and secrets stay." />
            )}
          </>
        )}
        {job && (running || job.log.length > 0) && !done && job.status !== 'discarded' && (
          <LiveLog label="Import log" lines={job.log} maxHeight="sm" />
        )}
        {done && (
          <Callout kind="ready" title={`${job.connector_id} is imported`}>
            Next, add a config with your own secrets. {job.publish?.restart_note}
          </Callout>
        )}
        {job?.status === 'discarded' && (
          <>
            <Callout kind="info" title="Import undone">{job.discard?.note}</Callout>
            {!!job.discard?.skipped.length && <Text role="small">{job.discard.skipped.join(', ')}</Text>}
          </>
        )}
      </Stack>
    </Dialog>
  );
}
