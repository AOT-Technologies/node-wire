// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The React Flow node: the library's StepCard plus handles (in; ok/error or true/false).
import { modelShortName } from '../lib/aiModels';
import { memo } from 'react';
import { Handle, Position, type NodeProps } from '@xyflow/react';
import { Icon } from '../ui';
import { HARD, TENANT_DEFAULT, type StepNode as StepNodeT } from '../domain/circuit';
import type { StepDef } from '../lib/types';
import { StepCard, type StepCardStatus } from './StepCard';
import { useCanvasInfo } from './CanvasInfo';
import { connectorGlyph } from './ConnectorTile';
import css from './StepNode.module.css';

export function stepLabels(step: StepDef | null, connectors: Record<string, { name: string; monogram: string }>) {
  if (!step) return { kind: 'Trigger', title: 'Manual', tile: 'T' as const };
  if (step.kind === 'condition') return { kind: 'Condition', title: step.title || 'Condition', tile: 'IF' };
  if (step.kind === 'transform') return { kind: 'Transform', title: step.title || 'Transform', tile: 'fx' };
  if (step.kind === 'llm') return { kind: 'LLM', title: step.title || (step.action === 'extract' ? 'Extract fields' : 'Summarize'), tile: 'AI' };
  const c = connectors[step.connector_id ?? ''];
  const action = step.action ? step.action.replace(/_/g, ' ') : 'Choose an action';
  return { kind: c?.name ?? step.connector_id ?? 'Connector', title: step.title || action[0].toUpperCase() + action.slice(1), tile: c?.monogram ?? (step.connector_id ?? '?').slice(0, 2) };
}

function StepNodeView({ id, data, selected }: NodeProps<StepNodeT>) {
  const info = useCanvasInfo();
  const step = data.step;
  const r = info.run?.[id];
  const warnings = info.warnings[id] ?? [];
  const labels = stepLabels(step, info.connectors);
  const glyph = step?.kind === 'connector' ? connectorGlyph(info.connectors[step.connector_id ?? '']?.name) : undefined;
  let status: StepCardStatus | undefined;
  if (r && r.status !== 'waiting') status = r.reused_from_run && r.status === 'ok' ? 'reused' : (r.status as StepCardStatus);
  const hard = warnings.find((w) => HARD.includes(w.kind));
  const soft = warnings.find((w) => w.kind === 'type' || w.kind === 'ref' || w.kind === 'edge');
  let sub: string;
  if (status === 'failed' && r?.error) sub = `error: ${r.error.vendor_code ?? r.error.code}`;
  else if (status === 'skipped') sub = 'skipped';
  else if (!info.run && hard) sub = hard.text;
  else if (!info.run && soft) sub = soft.text;
  else if (!step) sub = (data.inputs ?? []).map((i) => i.key).join(', ') || 'no run inputs';
  else if (step.kind === 'condition') sub = `${step.rules?.length ?? 0} rule${step.rules?.length === 1 ? '' : 's'} · ${step.match ?? 'all'}`;
  else if (step.kind === 'transform') sub = `${Object.keys(step.fields ?? {}).length} fields`;
  else if (step.kind === 'llm') sub = modelShortName(step.model);
  else sub = `config: ${!step.config || step.config === TENANT_DEFAULT ? 'tenant default' : step.config}`;
  const badge = status === 'ok' && r?.result != null ? String(r.result) : undefined;
  const isCond = step?.kind === 'condition';
  const canError = step && (step.kind === 'connector' || step.kind === 'llm' || step.kind === 'transform');
  return (
    <div className={css.wrap} data-testid={`step-${id}`} aria-label={`${labels.kind} ${labels.title}${status ? `, ${status}` : ''}`}>
      {step && <Handle id="in" type="target" position={Position.Top} className={css.h} />}
      <StepCard kindLabel={labels.kind} title={labels.title} sub={sub} tile={glyph ? <Icon name={glyph} size={20} /> : labels.tile}
        status={status} badge={badge} selected={selected} number={info.numbers?.[id]}
        warn={!info.run && hard ? 'hard' : !info.run && soft?.kind === 'type' ? 'type' : null} />
      {isCond ? (
        <>
          <Handle id="true" type="source" position={Position.Bottom} className={css.h} data-port="true" title="true" />
          <Handle id="false" type="source" position={Position.Bottom} className={css.h} data-port="false" title="false" />
        </>
      ) : (
        <Handle id="ok" type="source" position={Position.Bottom} className={css.h} data-port="ok" title="ok output" />
      )}
      {canError && <Handle id="error" type="source" position={Position.Bottom} className={css.h} data-port="error" data-failed={status === 'failed' ? 'true' : undefined} title="error output" />}
    </div>
  );
}
export const StepNodeComponent = memo(StepNodeView);
