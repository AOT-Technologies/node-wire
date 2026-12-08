// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The shared React Flow surface (editor and read-only run view).
import '../theme/canvas.css';
import { useCallback, useEffect, useRef, type DragEvent, type ReactNode } from 'react';
import { Background, ReactFlow, useReactFlow, useViewport, type IsValidConnection } from '@xyflow/react';
import { ZoomControls } from '../ui';
import { NODE_W, type StepEdge, type StepNode } from '../domain/circuit';
import { useEditor, type NewStep } from '../routes/circuits/editorStore';
import { StepNodeComponent } from './StepNode';
import { StepEdgeComponent } from './StepEdge';
import { ClickConnectionLine } from './ClickConnectionLine';

const nodeTypes = { step: StepNodeComponent };
const edgeTypes = { step: StepEdgeComponent };
const proOptions = { hideAttribution: true };
const deleteKeys = ['Delete', 'Backspace'];
// Room for the overlays: the hint card (top left) and the legend + zoom bar (bottom).
const fitOpts = { padding: { top: '120px', bottom: '80px', x: '48px' }, maxZoom: 1 } as const;
/** How long after mount layout changes still refit the graph (the page settling, not the user). */
const SETTLE_MS = 600;
export const PALETTE_MIME = 'application/x-nw-step';

export function Canvas({ children, readOnly, onNodeClick }: { children?: ReactNode; readOnly?: boolean; onNodeClick?: (id: string) => void }) {
  const nodes = useEditor((s) => s.nodes);
  const edges = useEditor((s) => s.edges);
  const onNodesChange = useEditor((s) => s.onNodesChange);
  const onEdgesChange = useEditor((s) => s.onEdgesChange);
  const onConnect = useEditor((s) => s.onConnect);
  const fitTick = useEditor((s) => s.fitTick);
  const rf = useReactFlow<StepNode, StepEdge>();
  const wrap = useRef<HTMLDivElement>(null);
  const userMoved = useRef(false);

  // The canvas settles its size right after mount (run panel, inspector, top bar): keep the graph
  // fitted to that size until it settles or the user pans/zooms. After that, a layout change (palette
  // hidden, run panel resized, top bar wrapping) never refits or rescales: the viewport shifts by
  // however far the canvas's top-left corner moved, so the graph stays put on screen.
  useEffect(() => {
    const el = wrap.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    let id = 0;
    let settled = false;
    const settle = setTimeout(() => { settled = true; }, SETTLE_MS);
    let prev = el.getBoundingClientRect();
    const ro = new ResizeObserver(() => {
      const box = el.getBoundingClientRect();
      const dx = box.left - prev.left;
      const dy = box.top - prev.top;
      prev = box;
      cancelAnimationFrame(id);
      if (!settled && !userMoved.current) { id = requestAnimationFrame(() => rf.fitView(fitOpts)); return; }
      if (dx === 0 && dy === 0) return;
      const vp = rf.getViewport();
      rf.setViewport({ x: vp.x - dx, y: vp.y - dy, zoom: vp.zoom });
    });
    ro.observe(el);
    return () => { clearTimeout(settle); cancelAnimationFrame(id); ro.disconnect(); };
  }, [rf]);

  useEffect(() => {
    if (fitTick === 0) return;
    const id = requestAnimationFrame(() => rf.fitView({ ...fitOpts, duration: 200 }));
    return () => cancelAnimationFrame(id);
  }, [fitTick, rf]);

  const isValidConnection: IsValidConnection<StepEdge> = useCallback(
    (c) => useEditor.getState().canConnect({ source: c.source, target: c.target, sourceHandle: c.sourceHandle }), []);
  const onDragOver = useCallback((e: DragEvent) => { if (readOnly) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; }, [readOnly]);
  const onDrop = useCallback((e: DragEvent) => {
    const raw = e.dataTransfer.getData(PALETTE_MIME);
    if (!raw || readOnly) return;
    e.preventDefault();
    const spec = JSON.parse(raw) as NewStep;
    const p = rf.screenToFlowPosition({ x: e.clientX, y: e.clientY });
    useEditor.getState().addStep(spec, { x: p.x - NODE_W / 2, y: p.y - 38 });
  }, [readOnly, rf]);

  return (
    <ReactFlow<StepNode, StepEdge>
      ref={wrap}
      onMoveStart={(e) => { if (e) userMoved.current = true; }}
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      edgeTypes={edgeTypes}
      onNodesChange={readOnly ? undefined : onNodesChange}
      onEdgesChange={readOnly ? undefined : onEdgesChange}
      onConnect={readOnly ? undefined : onConnect}
      onNodeClick={(_, n) => onNodeClick?.(n.id)}
      isValidConnection={isValidConnection}
      onDragOver={onDragOver}
      onDrop={onDrop}
      nodesDraggable={!readOnly}
      nodesConnectable={!readOnly}
      elementsSelectable
      deleteKeyCode={readOnly ? null : deleteKeys}
      proOptions={proOptions}
      fitView
      fitViewOptions={fitOpts}
      minZoom={0.05}
      maxZoom={2}
      defaultEdgeOptions={{ type: 'step' }}
      aria-label="Circuit canvas"
    >
      <Background gap={20} size={1} />
      {!readOnly && <ClickConnectionLine />}
      {children}
    </ReactFlow>
  );
}

export function CanvasZoom({ tidy }: { tidy?: boolean }) {
  const rf = useReactFlow();
  const { zoom } = useViewport();
  const doTidy = useEditor((s) => s.tidy);
  return (
    <ZoomControls zoom={zoom} onZoomIn={() => rf.zoomIn({ duration: 120 })} onZoomOut={() => rf.zoomOut({ duration: 120 })}
      onFit={() => rf.fitView({ ...fitOpts, duration: 200 })} onTidy={tidy ? doTidy : undefined} />
  );
}
