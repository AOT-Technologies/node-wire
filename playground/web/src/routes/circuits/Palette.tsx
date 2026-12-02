// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Palette: logic blocks and the tenant's connectors ("not set up" ones are marked, still draggable).
import { useState, type DragEvent } from 'react';
import { Icon, SearchInput, Stack, Text, Tile } from '../../ui';
import { useStatus } from '../../lib/queries';
import type { ConnectorSummary } from '../../lib/types';
import { PALETTE_MIME } from '../../canvas/Canvas';
import { connectorGlyph } from '../../canvas/ConnectorTile';
import { useEditor, type NewStep } from './editorStore';
import css from './Palette.module.css';

function Item({ spec, tile, label, note, disabled }: { spec: NewStep; tile: string; label: string; note?: string; disabled?: boolean }) {
  const connector = spec.kind === 'connector';
  const glyph = connector ? connectorGlyph(label) : undefined;
  const onDragStart = (e: DragEvent) => { e.dataTransfer.setData(PALETTE_MIME, JSON.stringify(spec)); e.dataTransfer.effectAllowed = 'copy'; };
  return (
    <li>
      <button type="button" className={css.item} draggable={!disabled} disabled={disabled} onDragStart={onDragStart} data-control=""
        onClick={() => useEditor.getState().addStep(spec)} aria-label={`Add ${label}${note ? ` (${note})` : ''}`}
        title={connector ? 'Drag onto the canvas, then pick an action' : undefined} data-kind={connector ? 'connector' : 'logic'}>
        {connector && <span className={css.grip}><Icon name="grip" size={16} /></span>}
        <Tile text={tile} icon={glyph} size="sm" />
        <span className={css.label}>{label}</span>
        {note && <Text role="caption" as="span">{note}</Text>}
      </button>
    </li>
  );
}

export function Palette({ connectors }: { connectors: ConnectorSummary[] }) {
  const [q, setQ] = useState('');
  const claude = useStatus().data?.claude_available ?? false;
  const s = q.trim().toLowerCase();
  const logic: { spec: NewStep; tile: string; label: string; note?: string; disabled?: boolean }[] = [
    { spec: { kind: 'condition' }, tile: 'IF', label: 'Condition' },
    { spec: { kind: 'transform' }, tile: 'fx', label: 'Transform' },
    { spec: { kind: 'llm' }, tile: 'AI', label: 'LLM step', note: claude ? undefined : 'unavailable', disabled: !claude },
  ];
  const conns = connectors.filter((c) => !s || `${c.name} ${c.id}`.toLowerCase().includes(s));
  return (
    <Stack gap={4}>
      <SearchInput label="Search blocks and connectors" placeholder="Search blocks" size="sm" value={q} onChange={setQ} />
      <Stack gap={2}>
        <Text role="label" as="h2">Logic</Text>
        <ul className={css.list}>{logic.filter((l) => !s || l.label.toLowerCase().includes(s)).map((l) => <Item key={l.label} {...l} />)}</ul>
        {!claude && <Text role="caption">LLM steps need Claude Code on this machine (or NW_CLAUDE_BIN).</Text>}
      </Stack>
      <Stack gap={2}>
        <Text role="label" as="h2">Connectors · drag onto canvas</Text>
        <ul className={css.list}>
          {conns.map((c) => <Item key={c.id} spec={{ kind: 'connector', connector_id: c.id }} tile={c.monogram} label={c.name} note={c.status === 'not_set_up' ? 'not set up' : undefined} />)}
        </ul>
      </Stack>
    </Stack>
  );
}
