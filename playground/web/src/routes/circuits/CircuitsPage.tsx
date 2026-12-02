// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Circuits (board 08): list with last run, search/filter/sort, row actions, New circuit.
import { useMemo, useState } from 'react';
import { useNavigate } from '@tanstack/react-router';
import { useQueryClient } from '@tanstack/react-query';
import { AlertDialog, Button, Card, Chip, DataTable, Dialog, EmptyState, Field, Inline, Menu, NativeSelect, RadioGroup, SearchInput, Stack, StatusDot, Text, TextInput, TextLink, Tile, type Status } from '../../ui';
import { ApiError, del, post, put } from '../../lib/api';
import { ago, plural } from '../../lib/format';
import { keys, useCircuits, useConnectors, useTemplates } from '../../lib/queries';
import type { Circuit, CircuitRow, RunSummary } from '../../lib/types';
import { LLM_TILE, connectorGlyph } from '../../canvas/ConnectorTile';
import { NoTenant } from '../shared/NoTenant';
import css from './CircuitsPage.module.css';

type Display = Record<string, { name: string; monogram: string }>;

const RUN_DOT: Record<RunSummary['status'], Status> = { succeeded: 'ok', failed: 'fail', running: 'run', cancelled: 'skip' };
const RUN_WORD: Record<RunSummary['status'], string> = { succeeded: 'Succeeded', failed: 'Failed', running: 'Running', cancelled: 'Cancelled' };

function LastRun({ c }: { c: CircuitRow }) {
  const r = c.last_run;
  if (!r) return <Inline gap={2} align="center"><StatusDot status="idle" /><Text role="small" tone="fg2" as="span">Never run</Text></Inline>;
  return (
    <Text role="small" as="span">
      <TextLink to={`/circuits/${c.id}/runs/${r.id}`} tone="muted">
        <StatusDot status={RUN_DOT[r.status]} />
        {RUN_WORD[r.status]}{r.handled_errors ? ` · ${plural(r.handled_errors, 'handled error')}` : ''} · {ago(r.started_at)}
      </TextLink>
    </Text>
  );
}

function ConnectorTiles({ ids, display }: { ids: string[]; display: Display }) {
  return (
    <Inline gap={1} wrap>
      {ids.map((id) => {
        const d = id === 'llm' ? LLM_TILE : display[id];
        const glyph = connectorGlyph(d?.name);
        return (
          <span key={id} className={css.tile} title={d?.name ?? id}>
            <Tile size="sm" text={d?.monogram ?? id.slice(0, 2)} icon={glyph} />
            <span className="nw-visually-hidden">{d?.name ?? id}</span>
          </span>
        );
      })}
    </Inline>
  );
}

export default function CircuitsPage() {
  const q = useCircuits();
  const connectors = useConnectors();
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('any');
  const [sort, setSort] = useState('run');
  const [creating, setCreating] = useState(false);
  const [renaming, setRenaming] = useState<CircuitRow | null>(null);
  const [deleting, setDeleting] = useState<CircuitRow | null>(null);
  const display: Display = useMemo(() => Object.fromEntries((connectors.data ?? []).map((c) => [c.id, { name: c.name, monogram: c.monogram }])), [connectors.data]);
  const all = useMemo(() => q.data ?? [], [q.data]);
  const rows = useMemo(() => {
    const s = search.trim().toLowerCase();
    const names = (c: CircuitRow) => c.connectors.map((x) => `${x} ${(x === 'llm' ? LLM_TILE : display[x])?.name ?? ''}`).join(' ');
    return all.filter((c) => (!s || `${c.name} ${names(c)}`.toLowerCase().includes(s))
      && (filter === 'any' || (filter === 'never' ? !c.last_run : filter === 'failed' ? c.last_run?.status === 'failed' : c.last_run?.status === 'succeeded')))
      .sort((a, b) => sort === 'name' ? a.name.localeCompare(b.name)
        : sort === 'edited' ? b.updated_at.localeCompare(a.updated_at)
          : (b.last_run?.started_at ?? '').localeCompare(a.last_run?.started_at ?? ''));
  }, [all, display, search, filter, sort]);
  const refresh = () => qc.invalidateQueries({ queryKey: keys.circuits });
  async function duplicate(c: CircuitRow) {
    const copy = await post<Circuit>('circuits', { from: 'copy', circuit_id: c.id });
    refresh();
    navigate({ to: '/circuits/$id', params: { id: copy.id } });
  }
  async function run(c: CircuitRow) {
    navigate({ to: '/circuits/$id', params: { id: c.id } });
  }
  const empty = q.isLoading ? <Text role="small" tone="muted">Loading…</Text>
    : all.length === 0
      ? <EmptyState icon="workflow" title="No circuits yet" body="Start from a template, or a blank circuit." action={<Button variant="primary" size="sm" onClick={() => setCreating(true)}>New circuit</Button>} />
      : <EmptyState title="No circuits match" body="Try another search or last-run filter, or start a new circuit." action={<Button onClick={() => setCreating(true)}>New circuit</Button>} />;
  return (
    <Stack gap={6}>
      <Inline justify="between" align="end" gap={4} wrap>
        <Stack gap={3}>
          <Text role="h1">Circuits</Text>
          <span className={css.lede}>
            <Text role="body" tone="fg2">Saved chains of connector steps. Open one in wire-kit to edit it, or run it straight from here. Every tenant shares them; a run uses the header tenant.</Text>
          </span>
        </Stack>
        <Button variant="primary" icon="plus" onClick={() => setCreating(true)}>New circuit</Button>
      </Inline>
      <NoTenant>
        <Stack gap={6}>
          <div className={css.filters}>
            <span className={css.search}><SearchInput label="Search circuits" placeholder="Search by name or connector" value={search} onChange={setSearch} /></span>
            <NativeSelect label="Last run" hideLabel size="sm" value={filter} onChange={setFilter} options={[{ value: 'any', label: 'Any last run' }, { value: 'failed', label: 'Failed' }, { value: 'succeeded', label: 'Succeeded' }, { value: 'never', label: 'Never run' }]} />
            <span className={css.spacer} />
            <Text role="code" tone="muted" as="span">{rows.length} of {plural(all.length, 'circuit')}</Text>
            <NativeSelect label="Sort" hideLabel size="sm" value={sort} onChange={setSort} options={[{ value: 'run', label: 'Recently run' }, { value: 'edited', label: 'Recently edited' }, { value: 'name', label: 'Name A–Z' }]} />
          </div>
          <DataTable<CircuitRow> label="Circuits" rows={rows} rowKey={(c) => c.id} onRowClick={(c) => navigate({ to: '/circuits/$id', params: { id: c.id } })}
            empty={empty}
            columns={[
              { key: 'name', header: 'Circuit', rowHeader: true, render: (c) => (
                <Stack gap={1}>
                  <Text role="body" strong as="span"><TextLink to={`/circuits/${c.id}`} tone="title">{c.name}</TextLink></Text>
                  <Text role="small" tone="muted" as="span">{plural(c.step_count, 'step')} · edited {ago(c.updated_at)}</Text>
                </Stack>) },
              { key: 'connectors', header: 'Connectors', width: 'md', render: (c) => <ConnectorTiles ids={c.connectors} display={display} /> },
              { key: 'last', header: 'Last run', width: 'lg', render: (c) => <span onClick={(e) => e.stopPropagation()}><LastRun c={c} /></span> },
              { key: 'actions', header: 'Actions', width: 'md', align: 'end', render: (c) => (
                <Inline gap={2} justify="end">
                  <Button size="sm" variant="outline" icon="play" aria-label={`Run ${c.name}`} onClick={(e) => { e.stopPropagation(); run(c); }}>Run</Button>
                  <span onClick={(e) => e.stopPropagation()}>
                    <Menu label={`More actions for ${c.name}`} icon="more-horizontal" items={[
                      { label: 'Edit circuit', icon: 'pencil', onSelect: () => navigate({ to: '/circuits/$id', params: { id: c.id } }) },
                      { label: 'View latest run', icon: 'eye', disabled: !c.last_run, onSelect: () => c.last_run && navigate({ to: '/circuits/$id/runs/$runId', params: { id: c.id, runId: c.last_run.id } }) },
                      { label: 'Rename', icon: 'pencil', onSelect: () => setRenaming(c) },
                      { label: 'Duplicate', icon: 'copy', onSelect: () => duplicate(c) },
                      'separator',
                      { label: 'Delete…', icon: 'trash', danger: true, onSelect: () => setDeleting(c) },
                    ]} />
                  </span>
                </Inline>) },
            ]} />
        </Stack>
      </NoTenant>
      {creating && <NewCircuitDialog circuits={all} onClose={() => setCreating(false)} onCreated={(id) => { refresh(); navigate({ to: '/circuits/$id', params: { id } }); }} />}
      {renaming && <RenameDialog circuit={renaming} onClose={() => setRenaming(null)} onDone={() => { setRenaming(null); refresh(); }} />}
      {deleting && <AlertDialog open onClose={() => setDeleting(null)} title={`Delete “${deleting.name}”?`}
        body="The circuit and its run history are removed. Connector configs aren't affected." confirmLabel="Delete circuit"
        onConfirm={async () => { await del(`circuits/${deleting.id}`); setDeleting(null); refresh(); }} />}
    </Stack>
  );
}

function NewCircuitDialog({ circuits, onClose, onCreated }: { circuits: CircuitRow[]; onClose: () => void; onCreated: (id: string) => void }) {
  const templates = useTemplates().data ?? [];
  const [from, setFrom] = useState('template');
  const [template, setTemplate] = useState('');
  const [copyOf, setCopyOf] = useState('');
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);
  const tpl = template || templates[0]?.id || '';
  async function create() {
    try {
      const body = from === 'template' ? { from, template: tpl, name: name || undefined } : from === 'copy' ? { from, circuit_id: copyOf || circuits[0]?.id, name: name || undefined } : { from: 'blank', name: name || 'Untitled circuit' };
      const c = await post<Circuit>('circuits', body);
      onCreated(c.id);
    } catch (e) { setError(e instanceof ApiError ? e.message : String(e)); }
  }
  return (
    <Dialog open onClose={onClose} title="New circuit" size="lg"
      footer={<Inline gap={3} justify="end"><Button variant="text" onClick={onClose}>Cancel</Button><Button variant="primary" onClick={create}>Create circuit</Button></Inline>}>
      <Stack gap={5}>
        <RadioGroup label="Start from" value={from} onChange={setFrom} options={[
          { value: 'blank', label: 'Blank canvas', description: 'Start with just a manual trigger' },
          { value: 'copy', label: 'Copy an existing circuit', description: 'Pick one from your list and change it', disabled: !circuits.length },
          { value: 'template', label: 'A template', description: 'Start from a sample circuit, such as read patient → summarize → post' },
        ]} />
        {from === 'template' && (
          <ul aria-label="Templates">
            {templates.map((t) => (
              <li key={t.id}>
                <Card variant="interactive" padding="sm" role="radio" aria-checked={tpl === t.id} {...{ tabIndex: 0, onClick: () => setTemplate(t.id), onKeyDown: (e: React.KeyboardEvent) => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); setTemplate(t.id); } } } as any}>
                  <Stack gap={1}>
                    <Inline justify="between"><Text role="small" strong>{t.name}</Text>{tpl === t.id && <Chip tone="inverse">selected</Chip>}</Inline>
                    <Text role="caption">{t.description}</Text>
                    <Inline gap={1} wrap>{t.connectors.map((c) => <Chip key={c} tone="code">{c}</Chip>)}</Inline>
                  </Stack>
                </Card>
              </li>
            ))}
          </ul>
        )}
        {from === 'copy' && <NativeSelect label="Circuit to copy" value={copyOf || circuits[0]?.id || ''} onChange={setCopyOf} options={circuits.map((c) => ({ value: c.id, label: c.name }))} />}
        <Field label="Name" htmlFor="new-circuit-name" optional><TextInput id="new-circuit-name" value={name} onChange={(e) => setName(e.target.value)} placeholder={from === 'template' ? templates.find((t) => t.id === tpl)?.name : 'Untitled circuit'} /></Field>
        {error && <Text role="small">{error}</Text>}
      </Stack>
    </Dialog>
  );
}

function RenameDialog({ circuit, onClose, onDone }: { circuit: CircuitRow; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState(circuit.name);
  async function save() { await put(`circuits/${circuit.id}`, { name }); onDone(); }
  return (
    <Dialog open onClose={onClose} title="Rename circuit"
      footer={<Inline gap={3} justify="end"><Button variant="text" onClick={onClose}>Cancel</Button><Button variant="primary" disabled={!name.trim()} onClick={save}>Save</Button></Inline>}>
      <Field label="Name" htmlFor="rename-circuit"><TextInput id="rename-circuit" autoFocus value={name} onChange={(e) => setName(e.target.value)} /></Field>
    </Dialog>
  );
}
