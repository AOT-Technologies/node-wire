// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Zustand holds only the live canvas; server data stays in TanStack Query. Autosave is a PUT
// with the circuit's version (a stale version → 409 → the editor reloads).
import { DEFAULT_LLM_MODEL } from '../../lib/aiModels';
import { create } from 'zustand';
import { addEdge, type Connection, type EdgeChangeset, type NodeChangeset, type XYPosition } from '@xyflow/react';
import dagre from '@dagrejs/dagre';
import { NODE_H, NODE_W, TENANT_DEFAULT, TRIGGER, edgeId, fromFlow, newStepId, toFlow, wouldCycle, type StepEdge, type StepNode } from '../../domain/circuit';
import type { Circuit, CircuitDef, Port, StepDef, TriggerInput } from '../../lib/types';

export type NewStep = { kind: 'connector'; connector_id: string; action?: string | null } | { kind: 'condition' } | { kind: 'transform' } | { kind: 'llm' };

interface EditorState {
  circuitId: string | null;
  name: string;
  version: number;
  nodes: StepNode[];
  edges: StepEdge[];
  selectedId: string | null;
  dirty: number; // bumped on every definition change; autosave watches it
  fitTick: number;
  load: (c: Circuit) => void;
  setVersion: (v: number) => void;
  definition: () => CircuitDef;
  onNodesChange: (c: NodeChangeset<StepNode>) => void;
  onEdgesChange: (c: EdgeChangeset<StepEdge>) => void;
  canConnect: (c: { source: string | null; target: string | null; sourceHandle?: string | null }) => boolean;
  onConnect: (c: Connection) => void;
  addStep: (spec: NewStep, position?: XYPosition) => string;
  updateStep: (id: string, patch: Partial<StepDef>) => void;
  setInput: (id: string, key: string, value: unknown) => void;
  setTriggerInputs: (inputs: TriggerInput[]) => void;
  deleteStep: (id: string) => void;
  select: (id: string | null) => void;
  tidy: () => void;
  requestFit: () => void;
}

export function layoutDagre(nodes: StepNode[], edges: StepEdge[]): StepNode[] {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: 'TB', nodesep: 50, ranksep: 64, marginx: 20, marginy: 20 });
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of nodes) g.setNode(n.id, { width: n.measured?.width ?? NODE_W, height: n.measured?.height ?? NODE_H });
  for (const e of edges) g.setEdge(e.source, e.target);
  dagre.layout(g);
  return nodes.map((n) => {
    const p = g.node(n.id);
    return { ...n, position: { x: p.x - (n.measured?.width ?? NODE_W) / 2, y: p.y - (n.measured?.height ?? NODE_H) / 2 } };
  });
}

const STRUCTURAL = new Set(['remove', 'add', 'replace']);

export const useEditor = create<EditorState>()((set, get) => ({
  circuitId: null,
  name: '',
  version: 0,
  nodes: [],
  edges: [],
  selectedId: null,
  dirty: 0,
  fitTick: 0,

  load: (c) => {
    const { nodes, edges } = toFlow(c.definition);
    set({ circuitId: c.id, name: c.name, version: c.version, nodes, edges, selectedId: null, dirty: 0, fitTick: get().fitTick + 1 });
  },
  setVersion: (version) => set({ version }),
  definition: () => fromFlow(get().nodes, get().edges),

  onNodesChange: (changeset) => {
    const changes = changeset.toArray();
    // The trigger can't be removed.
    const filtered = changes.some((c) => c.type === 'remove' && c.id === TRIGGER);
    if (filtered) return;
    const nodes = changeset.applyTo(get().nodes);
    const patch: Partial<EditorState> = { nodes };
    if (changes.some((c) => c.type === 'select')) patch.selectedId = nodes.find((n) => n.selected)?.id ?? null;
    const moved = changes.some((c) => c.type === 'position' && !c.dragging);
    if (changes.some((c) => STRUCTURAL.has(c.type))) {
      const ids = new Set(nodes.map((n) => n.id));
      patch.edges = get().edges.filter((e) => ids.has(e.source) && ids.has(e.target));
      if (get().selectedId && !ids.has(get().selectedId!)) patch.selectedId = null;
      patch.dirty = get().dirty + 1;
    } else if (moved) patch.dirty = get().dirty + 1;
    set(patch);
  },
  onEdgesChange: (changeset) => {
    const edges = changeset.applyTo(get().edges);
    const structural = changeset.toArray().some((c) => c.type !== 'select');
    set(structural ? { edges, dirty: get().dirty + 1 } : { edges });
  },
  canConnect: ({ source, target, sourceHandle }) => {
    if (!source || !target || target === TRIGGER) return false;
    const { edges } = get();
    if (wouldCycle(edges, source, target)) return false;
    return !edges.some((e) => e.source === source && e.target === target && (e.sourceHandle ?? 'ok') === (sourceHandle ?? 'ok'));
  },
  onConnect: (c) => {
    if (!get().canConnect(c)) return;
    const port = (c.sourceHandle ?? 'ok') as Port;
    const e: StepEdge = { id: edgeId(c.source, port, c.target), source: c.source, target: c.target, sourceHandle: port, targetHandle: 'in', type: 'step' };
    set({ edges: addEdge(e, get().edges), dirty: get().dirty + 1 });
    if (port === 'error') get().updateStep(c.source, { on_error: 'error_output' });
  },
  addStep: (spec, position) => {
    const { nodes } = get();
    const ids = new Set(nodes.map((n) => n.id));
    let step: StepDef;
    if (spec.kind === 'connector') {
      step = { id: newStepId(spec.action ?? spec.connector_id, ids), kind: 'connector', connector_id: spec.connector_id, action: spec.action ?? null, config: TENANT_DEFAULT, inputs: {}, on_error: 'stop' };
    } else if (spec.kind === 'condition') {
      step = { id: newStepId('check', ids), kind: 'condition', title: 'New condition', match: 'all', rules: [{ left: '', op: 'equals', right: '' }] };
    } else if (spec.kind === 'transform') {
      step = { id: newStepId('transform', ids), kind: 'transform', title: 'Transform', fields: { value: '' } };
    } else {
      step = { id: newStepId('summarize', ids), kind: 'llm', action: 'summarize', model: DEFAULT_LLM_MODEL, inputs: {}, on_error: 'stop' };
    }
    const lowest = nodes.reduce((m, n) => Math.max(m, n.position.y), 0);
    const n: StepNode = { id: step.id, type: 'step', position: position ?? { x: 240, y: lowest + NODE_H + 60 }, data: { step }, selected: true };
    set({ nodes: [...nodes.map((x) => (x.selected ? { ...x, selected: false } : x)), n], selectedId: step.id, dirty: get().dirty + 1 });
    return step.id;
  },
  updateStep: (id, patch) => {
    set({
      nodes: get().nodes.map((n) => (n.id === id && n.data.step ? { ...n, data: { ...n.data, step: { ...n.data.step, ...patch } } } : n)),
      dirty: get().dirty + 1,
    });
  },
  setInput: (id, key, value) => {
    const n = get().nodes.find((x) => x.id === id);
    if (!n?.data.step) return;
    const inputs = { ...(n.data.step.inputs ?? {}) };
    if (value === undefined || value === '') delete inputs[key]; else inputs[key] = value;
    get().updateStep(id, { inputs });
  },
  setTriggerInputs: (inputs) => set({
    nodes: get().nodes.map((n) => (n.id === TRIGGER ? { ...n, data: { ...n.data, inputs } } : n)),
    dirty: get().dirty + 1,
  }),
  deleteStep: (id) => {
    if (id === TRIGGER) return;
    set({
      nodes: get().nodes.filter((n) => n.id !== id),
      edges: get().edges.filter((e) => e.source !== id && e.target !== id),
      selectedId: get().selectedId === id ? null : get().selectedId,
      dirty: get().dirty + 1,
    });
  },
  select: (id) => set({ selectedId: id, nodes: get().nodes.map((n) => ((n.id === id) !== !!n.selected ? { ...n, selected: n.id === id } : n)) }),
  tidy: () => set({ nodes: layoutDagre(get().nodes, get().edges), fitTick: get().fitTick + 1, dirty: get().dirty + 1 }),
  requestFit: () => set({ fitTick: get().fitTick + 1 }),
}));
