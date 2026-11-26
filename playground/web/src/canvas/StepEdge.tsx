// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Edges: the path taken in a run is solid, untaken dims, the edge into the running step dashes.
import { memo } from 'react';
import { BaseEdge, EdgeLabelRenderer, getSmoothStepPath, type EdgeProps } from '@xyflow/react';
import type { StepEdge as StepEdgeT } from '../domain/circuit';
import { useCanvasInfo } from './CanvasInfo';
import css from './StepEdge.module.css';

type Visual = 'idle' | 'taken' | 'dim' | 'running';

function StepEdgeView(p: EdgeProps<StepEdgeT>) {
  const { run } = useCanvasInfo();
  const port = p.sourceHandleId ?? 'ok';
  let v: Visual = 'idle';
  if (run) {
    const src = run[p.source];
    const tgt = run[p.target];
    if (src && src.status !== 'waiting' && src.status !== 'running') {
      let taken = false;
      if (src.status === 'ok') taken = src.result != null ? String(src.result) === port : port === 'ok';
      else if (src.status === 'failed') taken = port === 'error' && src.handled;
      v = !taken ? 'dim' : tgt?.status === 'running' ? 'running' : 'taken';
    }
  }
  const [path, lx, ly] = getSmoothStepPath({ ...p, borderRadius: 8, offset: 18 });
  const label = port === 'true' || port === 'false' || port === 'error' ? port : null;
  return (
    <>
      <BaseEdge id={p.id} path={path} className={css.path} data-v={v} data-port={port} interactionWidth={16} />
      {label && (
        <EdgeLabelRenderer>
          <span className={`${css.label} nodrag nopan`} data-v={v} data-x={Math.round(lx)} ref={(el) => { if (el) el.style.transform = `translate(-50%, -50%) translate(${lx}px, ${ly}px)`; }}>{v === 'taken' && label !== 'error' ? `${label} · taken` : label}</span>
        </EdgeLabelRenderer>
      )}
    </>
  );
}
export const StepEdgeComponent = memo(StepEdgeView);
