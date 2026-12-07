// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Circuit editor (board 06, prototype variant A): top bar, palette, canvas, inspector, run panel.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useParams } from '@tanstack/react-router';
import { useQueryClient } from '@tanstack/react-query';
import { ReactFlowProvider, useReactFlow } from '@xyflow/react';
import { AlertDialog, Button, EmptyState, Icon, IconButton, Inline, InlineStatus, Menu, Spinner, Stack, StatusDot, Text, TextInput } from '../../ui';
import { ApiError, del, get, post, put } from '../../lib/api';
import { ago } from '../../lib/format';
import { keys, useCircuit, useCircuits, useEffectiveTenant, useRuns } from '../../lib/queries';
import type { Circuit } from '../../lib/types';
import { computeWarnings, configWarnCount, fromFlow, logicKey, stepNumbers, type StepNode } from '../../domain/circuit';
import { stepLabels } from '../../canvas/StepNode';
import { Canvas, CanvasZoom } from '../../canvas/Canvas';
import { CanvasInfoContext } from '../../canvas/CanvasInfo';
import { useEditor } from './editorStore';
import { stepMap, useCircuitCatalog, useLiveRun } from './hooks';
import { Palette } from './Palette';
import { Inspector } from './Inspector';
import { RunPanel } from './RunPanel';
import { RunDialog } from './RunDialog';
import css from './EditorPage.module.css';

const SAVE_DELAY = 600;

/** Run panel height limits: the minimum keeps the tab bar plus a few rows; the maximum leaves the canvas usable. */
const RUN_MIN = 120;
const RUN_MAX_FRACTION = 0.6;
const RUN_DEFAULT = 260;
const RUN_STEP = 24;
/** Dragged below this height, the panel snaps to its collapsed state (just the tab bar). */
const RUN_SNAP = 80;
const runMax = () => Math.max(RUN_MIN, Math.round(window.innerHeight * RUN_MAX_FRACTION));
const clampRun = (h: number) => Math.min(runMax(), Math.max(RUN_MIN, Math.round(h)));

/**
 * Run panel height: drag (pointer) or arrow keys on the separator, clamped, remembered across reloads.
 * Dragging below RUN_SNAP collapses the panel live; dragging back up (also from collapsed) reopens it.
 */
function useRunPanelHeight(open: boolean, setOpen: (open: boolean) => void, panel: React.RefObject<HTMLElement | null>) {
  const [height, setHeightState] = useState(() => {
    try { const v = Number(localStorage.getItem('nw-run-panel-h')); return v ? clampRun(v) : RUN_DEFAULT; } catch { return RUN_DEFAULT; }
  });
  const setHeight = useCallback((h: number) => {
    const v = clampRun(h);
    setHeightState(v);
    try { localStorage.setItem('nw-run-panel-h', String(v)); } catch { /* private mode */ }
  }, []);
  // Window got shorter: pull the panel back under the maximum.
  useEffect(() => {
    const onResize = () => setHeightState((h) => clampRun(h));
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  // y/h: where the drag started; restore: the height to come back to if the drag ends collapsed.
  const drag = useRef<{ y: number; h: number; restore: number } | null>(null);
  const [dragging, setDragging] = useState(false);
  /** Apply a dragged height: below the snap point collapse, otherwise open at the clamped height. */
  const follow = (raw: number) => {
    if (raw < RUN_SNAP) { setOpen(false); return; }
    setOpen(true);
    setHeightState(clampRun(raw));
  };
  const handleProps = {
    role: 'separator',
    'aria-orientation': 'horizontal' as const,
    'aria-label': 'Resize run panel',
    'aria-valuenow': open ? height : 0,
    'aria-valuemin': 0,
    'aria-valuemax': runMax(),
    tabIndex: 0,
    'data-dragging': dragging ? '' : undefined,
    onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => {
      if (e.button !== 0) return;
      e.preventDefault();
      e.currentTarget.setPointerCapture(e.pointerId);
      const shown = panel.current?.getBoundingClientRect().height ?? height;
      drag.current = { y: e.clientY, h: open ? height : shown, restore: height };
      setDragging(true);
    },
    onPointerMove: (e: React.PointerEvent<HTMLDivElement>) => {
      if (drag.current) follow(drag.current.h + drag.current.y - e.clientY);
    },
    onPointerUp: (e: React.PointerEvent<HTMLDivElement>) => {
      const d = drag.current;
      if (!d) return;
      drag.current = null;
      setDragging(false);
      const raw = d.h + d.y - e.clientY;
      if (raw < RUN_SNAP) { setOpen(false); setHeightState(d.restore); } // reopening comes back at the last real height
      else { setOpen(true); setHeight(raw); }
    },
    onPointerCancel: () => { if (drag.current) { setHeightState(drag.current.restore); drag.current = null; } setDragging(false); },
    onDoubleClick: () => { setOpen(true); setHeight(RUN_DEFAULT); },
    onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (!open) {
        if (e.key === 'ArrowUp' || e.key === 'End') { e.preventDefault(); setOpen(true); if (e.key === 'End') setHeight(runMax()); }
        return;
      }
      if (e.key === 'ArrowDown' && height <= RUN_MIN) { e.preventDefault(); setOpen(false); return; }
      const next = e.key === 'ArrowUp' ? height + RUN_STEP : e.key === 'ArrowDown' ? height - RUN_STEP
        : e.key === 'Home' ? RUN_MIN : e.key === 'End' ? runMax() : null;
      if (next === null) return;
      e.preventDefault();
      setHeight(next);
    },
  };
  return { height, handleProps };
}

/**
 * Autosave: one PUT at a time. An edit made while a save is in flight waits for it, then saves
 * with the version that save returned (so the editor never 409s against itself). Leaving the
 * page with an edit still waiting for its delay saves it straight away.
 */
function useAutosave(circuitId: string) {
  const qc = useQueryClient();
  const dirty = useEditor((s) => s.dirty);
  const [state, setState] = useState<'saved' | 'saving' | 'error' | 'conflict'>('saved');
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const inFlight = useRef(false);
  const again = useRef(false);

  const saveNow = useCallback(async (): Promise<void> => {
    if (inFlight.current) { again.current = true; return; }
    const s = useEditor.getState();
    if (s.circuitId !== circuitId) return;
    inFlight.current = true;
    const sent = s.dirty;
    setState('saving');
    try {
      const saved = await put<Circuit>(`circuits/${circuitId}`, { definition: s.definition(), version: s.version });
      useEditor.getState().setVersion(saved.version);
      qc.setQueryData(keys.circuit(circuitId), saved);
      qc.invalidateQueries({ queryKey: keys.circuits });
      if (useEditor.getState().dirty === sent) setState('saved');
    } catch (e) {
      again.current = false; // the reload (or the next edit) supersedes anything queued
      if (e instanceof ApiError && e.code === 'PLAYGROUND_VERSION_CONFLICT') {
        setState('conflict');
        const fresh = await qc.fetchQuery({ queryKey: keys.circuit(circuitId), queryFn: () => get<Circuit>(`circuits/${circuitId}`) });
        useEditor.getState().load(fresh);
      } else setState('error');
    } finally {
      inFlight.current = false;
      if (again.current) { again.current = false; void saveNow(); }
    }
  }, [circuitId, qc]);

  useEffect(() => {
    if (!dirty) return;
    clearTimeout(timer.current);
    timer.current = setTimeout(() => { timer.current = undefined; void saveNow(); }, SAVE_DELAY);
  }, [dirty, saveNow]);

  // Leaving (or switching circuits) with an edit still waiting: save it now, not never.
  useEffect(() => () => {
    if (timer.current !== undefined) {
      clearTimeout(timer.current);
      timer.current = undefined;
      void saveNow();
    }
  }, [saveNow]);
  return state;
}

export default function EditorPage() {
  const { id } = useParams({ strict: false }) as { id: string };
  const circuit = useCircuit(id);
  const load = useEditor((s) => s.load);
  const loadedId = useEditor((s) => s.circuitId);
  useEffect(() => { if (circuit.data && loadedId !== id) load(circuit.data); }, [circuit.data, loadedId, id, load]);
  if (circuit.isError) return <div className={css.center}><EmptyState icon="alert-circle" title="Circuit not found" body="It may have been deleted." /></div>;
  if (!circuit.data || loadedId !== id) return <div className={css.center}><Spinner label="Loading circuit" /></div>;
  return <ReactFlowProvider><Editor id={id} circuit={circuit.data} /></ReactFlowProvider>;
}

function Editor({ id, circuit }: { id: string; circuit: Circuit }) {
  const navigate = useNavigate();
  const rf = useReactFlow();
  const tenant = useEffectiveTenant() ?? '';
  const nodes = useEditor((s) => s.nodes);
  const edges = useEditor((s) => s.edges);
  const name = useEditor((s) => s.name);
  const steps = useMemo(() => nodes.map((n: StepNode) => n.data.step).filter(Boolean) as NonNullable<StepNode['data']['step']>[], [nodes]);
  const cat = useCircuitCatalog(steps);
  const warnings = useMemo(() => computeWarnings(nodes, edges, { lookup: cat.lookup, tenant, configs: cat.configs, names: cat.names }), [nodes, edges, cat.lookup, tenant, cat.configs, cat.names]);
  const save = useAutosave(id);
  const runs = useRuns(id);
  const [runId, setRunId] = useState<string | null>(null);
  const activeRunId = runId ?? runs.data?.[0]?.id ?? null;
  const run = useLiveRun(activeRunId);
  // Picking a run (or the top bar's run status) shows it even after edits, until the circuit's logic
  // changes again (moving steps doesn't count).
  const [pickedAt, setPickedAt] = useState<string | null>(null);
  const [runDialog, setRunDialog] = useState(false);
  const [panelOpen, setPanelOpen] = useState(true);
  const runPanelRef = useRef<HTMLElement>(null);
  const runPanel = useRunPanelHeight(panelOpen, setPanelOpen, runPanelRef);
  const [showHint, setShowHint] = useState(() => localStorage.getItem('nw-canvas-hint') !== 'off');
  const dismissHint = () => { try { localStorage.setItem('nw-canvas-hint', 'off'); } catch { /* private mode */ } setShowHint(false); };
  const [paletteOpen, setPaletteOpenState] = useState(() => { try { return localStorage.getItem('nw-palette') !== 'closed'; } catch { return true; } });
  const setPaletteOpen = (open: boolean) => { try { localStorage.setItem('nw-palette', open ? 'open' : 'closed'); } catch { /* private mode */ } setPaletteOpenState(open); };
  const numbers = useMemo(() => stepNumbers(nodes, edges), [nodes, edges]);
  const needConfig = configWarnCount(warnings);
  // A missing or duplicate title leaves the step without a ctx name: no run until it's fixed.
  const badTitles = Object.keys(warnings).filter((sid) => warnings[sid].some((w) => w.kind === 'title'));
  const last = run.data;
  const running = last?.status === 'running';
  // The run shows on the canvas while it runs, and afterwards while it still matches the canvas:
  // an edit to steps, edges or run inputs hides it, since its results no longer describe the circuit.
  const canvasKey = useMemo(() => logicKey(fromFlow(nodes, edges)), [nodes, edges]);
  const runKey = useMemo(() => (last?.definition ? logicKey(last.definition) : null), [last?.definition]);
  const showRun = running || pickedAt === canvasKey || runKey === canvasKey;
  const showPickedRun = () => setPickedAt(canvasKey);
  const info = useMemo(() => ({ run: showRun || running ? stepMap(last) : null, warnings, connectors: cat.display }), [showRun, running, last, warnings, cat.display]);
  const failedNum = last?.failed_step ? numbers[last.failed_step] : undefined;

  const goTo = (sid: string) => {
    useEditor.getState().select(sid);
    const n = useEditor.getState().nodes.find((x) => x.id === sid);
    if (n) rf.setCenter(n.position.x + 100, n.position.y + 38, { zoom: 1, duration: 200 });
  };
  const firstConfigWarn = nodes.find((n) => (warnings[n.id] ?? []).some((w) => w.kind === 'config' || w.kind === 'setup'))?.id;
  const title = (sid: string) => {
    const l = stepLabels(nodes.find((n) => n.id === sid)?.data.step ?? null, cat.display);
    return `${l.kind} · ${l.title}`;
  };

  return (
    <CanvasInfoContext.Provider value={info}>
      <div className={css.editor} data-panel={panelOpen ? 'open' : 'closed'} data-palette={paletteOpen ? 'open' : 'closed'}>
        <div className={css.bar}>
          <Button variant="text" size="sm" icon="chevron-left" onClick={() => navigate({ to: '/circuits' })}>Circuits</Button>
          <CircuitPicker id={id} name={name} />
          <Text role="caption" as="span">{save === 'saving' ? 'Saving…' : save === 'error' ? 'Not saved: retrying on next change' : save === 'conflict' ? 'Reloaded: it changed elsewhere' : 'Saved automatically'}</Text>
          <span className={css.spacer} />
          {needConfig > 0 && (
            <Button variant="quiet" size="sm" icon="alert-triangle" iconTone="run" onClick={() => firstConfigWarn && goTo(firstConfigWarn)}>
              {needConfig} step{needConfig === 1 ? '' : 's'} need{needConfig === 1 ? 's' : ''} a config
            </Button>
          )}
          {badTitles.length > 0 && (
            <Button variant="quiet" size="sm" icon="alert-triangle" iconTone="fail" onClick={() => goTo(badTitles[0])}>
              {badTitles.length} step{badTitles.length === 1 ? '' : 's'} need{badTitles.length === 1 ? 's' : ''} a unique title
            </Button>
          )}
          {last && (
            <Button variant="quiet" size="sm" icon={last.status === 'running' ? 'loader' : last.status === 'succeeded' ? 'circle-check' : last.status === 'cancelled' ? 'circle-x' : 'ban'}
              iconTone={last.status === 'succeeded' ? 'ok' : last.status === 'running' ? 'run' : last.status === 'failed' ? 'fail' : undefined}
              onClick={() => { showPickedRun(); setPanelOpen(true); if (last.failed_step) goTo(last.failed_step); }}>
              {last.status === 'failed' && last.failed_step ? <>Run failed at step {failedNum} · <code>{last.failed_step}</code></>
                : last.status === 'running' ? 'Running…' : `Run ${last.status}${last.handled_errors ? ` · ${last.handled_errors} handled` : ''}`}
            </Button>
          )}
          <Button variant="primary" icon="play" disabled={running || badTitles.length > 0} onClick={() => setRunDialog(true)}>Run circuit</Button>
        </div>
        {paletteOpen && <aside className={css.palette} aria-label="Steps palette"><Palette connectors={cat.connectors} /></aside>}
        <section className={css.canvas} aria-label="Canvas">
          <div className={css.paletteToggle}>
            <IconButton icon={paletteOpen ? 'panel-left-close' : 'panel-left-open'} variant="outline" size="sm"
              label={paletteOpen ? 'Hide steps palette' : 'Show steps palette'} aria-expanded={paletteOpen}
              onClick={() => setPaletteOpen(!paletteOpen)} />
          </div>
          <Canvas>
            {showHint && (
              <div className={css.hint}>
                <span className={css.hintText}><Text role="caption">Drag from a step’s bottom dot to another step’s top dot to connect them. Select a line or step and press Delete to remove it.</Text></span>
                <IconButton icon="x" size="sm" label="Dismiss hint" onClick={dismissHint} />
              </div>
            )}
            <div className={css.legend}>
              <Inline gap={4} align="center">
                <Inline gap={2} align="center"><StatusDot status="skip" /><Text role="caption" as="span">ok output</Text></Inline>
                <Inline gap={2} align="center"><StatusDot status="idle" /><Text role="caption" as="span">error output</Text></Inline>
              </Inline>
            </div>
            <div className={css.zoom}><CanvasZoom tidy /></div>
          </Canvas>
        </section>
        <aside className={css.inspector} aria-label="Inspector">
          <Inspector catalog={cat} warnings={warnings} tenant={tenant} run={showRun ? stepMap(last) : null} />
        </aside>
        <div className={css.resizer} {...runPanel.handleProps} title="Drag to resize · drag to the bottom to collapse · double-click to reset">
          <span className={css.grip} aria-hidden="true" />
        </div>
        <section ref={runPanelRef} className={css.runPanel} aria-label="Run panel" style={panelOpen ? { height: runPanel.height } : undefined}>
          <RunPanel circuitId={id} runs={runs.data ?? []} run={last ?? null} numbers={numbers} onPickRun={(r) => { setRunId(r); showPickedRun(); }}
            open={panelOpen} onToggle={() => setPanelOpen(!panelOpen)} title={title} />
        </section>
      </div>
      <RunDialog open={runDialog} onClose={() => setRunDialog(false)} circuit={circuit} warnings={warnings} tenant={tenant}
        onStarted={(r) => { setRunId(r); setPickedAt(null); setPanelOpen(true); setRunDialog(false); }} />
      {save === 'error' && <div className={css.toast}><InlineStatus kind="error">Autosave failed. Your next change retries.</InlineStatus></div>}
    </CanvasInfoContext.Provider>
  );
}

/** The circuit name picker: switch circuit, new, rename (inline), duplicate, delete. */
function CircuitPicker({ id, name }: { id: string; name: string }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const circuits = useCircuits().data ?? [];
  const [renaming, setRenaming] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [value, setValue] = useState(name);
  useEffect(() => setValue(name), [name]);
  const open = (cid: string) => navigate({ to: '/circuits/$id', params: { id: cid } });
  async function commit() {
    const v = value.trim();
    setRenaming(false);
    if (!v || v === name) { setValue(name); return; }
    const s = useEditor.getState();
    const saved = await put<Circuit>(`circuits/${id}`, { name: v, version: s.version });
    useEditor.setState({ name: saved.name, version: saved.version });
    qc.invalidateQueries({ queryKey: keys.circuits });
  }
  async function create(body: Record<string, unknown>) {
    const c = await post<Circuit>('circuits', body);
    qc.invalidateQueries({ queryKey: keys.circuits });
    open(c.id);
  }
  if (renaming) {
    return (
      <form className={css.rename} onSubmit={(e) => { e.preventDefault(); commit(); }}>
        <TextInput aria-label="Circuit name" autoFocus value={value} onChange={(e) => setValue(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Escape') { setValue(name); setRenaming(false); } }} />
        <Button type="submit" variant="primary" size="sm" disabled={!value.trim()}>Save</Button>
        <Button variant="text" size="sm" onClick={() => { setValue(name); setRenaming(false); }}>Cancel</Button>
      </form>
    );
  }
  const meta = (c: (typeof circuits)[number]) => {
    const r = c.last_run;
    if (!r) return 'Never run';
    return `${r.status === 'failed' ? 'Last run failed' : r.status[0].toUpperCase() + r.status.slice(1)} · ${ago(r.started_at)}`;
  };
  return (
    <>
      <Menu label="Circuit" align="start" trigger={(
        <button type="button" className={css.name} data-control="" aria-label={`Circuit: ${name}. Switch, rename or duplicate`}>
          <span className={css.nameText}>
            <Text role="label" as="span">Circuit</Text>
            <Text role="body" strong as="span" truncate>{name}</Text>
          </span>
          <Icon name="chevron-down" size={16} />
        </button>
      )} items={[
        { heading: 'Your circuits' },
        ...circuits.map((c) => ({
          label: <Stack gap={0}><Text role="small" strong as="span">{c.name}</Text><Text role="caption" as="span">{meta(c)}</Text></Stack>,
          current: c.id === id,
          onSelect: () => { if (c.id !== id) open(c.id); },
        })),
        'separator',
        { label: 'New circuit', icon: 'plus', onSelect: () => create({ from: 'blank', name: 'Untitled circuit' }) },
        { label: 'Rename', icon: 'pencil', onSelect: () => setRenaming(true) },
        { label: 'Duplicate', icon: 'copy', onSelect: () => create({ from: 'copy', circuit_id: id }) },
        { label: 'Delete circuit…', icon: 'trash', danger: true, onSelect: () => setDeleting(true) },
      ]} />
      {deleting && <AlertDialog open onClose={() => setDeleting(false)} title={`Delete “${name}”?`}
        body="The circuit and its run history are removed. Connector configs aren't affected." confirmLabel="Delete circuit"
        onConfirm={async () => { await del(`circuits/${id}`); setDeleting(false); qc.invalidateQueries({ queryKey: keys.circuits }); navigate({ to: '/circuits' }); }} />}
    </>
  );
}
