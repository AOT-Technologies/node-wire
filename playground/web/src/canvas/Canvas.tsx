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

  // The canvas settles its size after mount (run panel, inspector): keep the graph fitted to the
  // final size until the user pans or zooms.
  useEffect(() => {
    const el = wrap.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    let id = 0;
    const ro = new ResizeObserver(() => {
      if (userMoved.current) return;
      cancelAnimationFrame(id);
      id = requestAnimationFrame(() => rf.fitView(fitOpts));
    });
    ro.observe(el);
    return () => { cancelAnimationFrame(id); ro.disconnect(); };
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
