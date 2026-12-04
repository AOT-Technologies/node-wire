// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Click-to-connect preview: React Flow only draws a connection line while dragging, so after a
// handle is clicked, draw one from that handle to the cursor until the second click (or Escape).
import { useEffect, useState } from 'react';
import {
  Position, ViewportPortal, getSmoothStepPath, useConnectionStore, useInternalNode, useOptionsStore, useReactFlow,
  type XYPosition,
} from '@xyflow/react';

const FLIP: Record<Position, Position> = {
  [Position.Top]: Position.Bottom, [Position.Bottom]: Position.Top, [Position.Left]: Position.Right, [Position.Right]: Position.Left,
};

export function ClickConnectionLine() {
  const start = useConnectionStore((s) => s.connectionClickStartHandle);
  const cancel = useOptionsStore((s) => s.updateConnectionClickStart);
  const node = useInternalNode(start?.nodeId ?? '');
  const rf = useReactFlow();
  const [cursor, setCursor] = useState<XYPosition | null>(null);

  useEffect(() => {
    if (!start) { setCursor(null); return; }
    const onMove = (e: PointerEvent) => setCursor(rf.screenToFlowPosition({ x: e.clientX, y: e.clientY }));
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') cancel(null); };
    // A click on empty canvas abandons the pending connection. Nodes render inside the pane, so
    // match the pane element itself, not its descendants.
    const onDown = (e: PointerEvent) => {
      if ((e.target as Element | null)?.classList.contains('react-flow__pane')) cancel(null);
    };
    window.addEventListener('pointermove', onMove);
    window.addEventListener('keydown', onKey);
    window.addEventListener('pointerdown', onDown);
    return () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('pointerdown', onDown);
    };
  }, [start, rf, cancel]);

  if (!start || !node || !cursor) return null;
  const handle = node.internals.handleBounds?.[start.type]?.find((h) => (h.id ?? null) === (start.id ?? null));
  if (!handle) return null;
  const from = {
    x: node.internals.positionAbsolute.x + handle.x + handle.width / 2,
    y: node.internals.positionAbsolute.y + handle.y + handle.height / 2,
  };
  const [path] = getSmoothStepPath({
    sourceX: from.x, sourceY: from.y, sourcePosition: handle.position,
    targetX: cursor.x, targetY: cursor.y, targetPosition: FLIP[handle.position],
    borderRadius: 8, offset: 18,
  });
  return (
    <ViewportPortal>
      <svg className="nw-click-connection" aria-hidden="true">
        <path d={path} />
      </svg>
    </ViewportPortal>
  );
}
