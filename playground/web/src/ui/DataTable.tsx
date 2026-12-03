// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import type { KeyboardEvent, ReactNode } from 'react';
import css from './DataTable.module.css';

export interface DataTableColumn<T> {
  key: string;
  header: ReactNode;
  width?: 'auto' | 'xs' | 'sm' | 'md' | 'lg';
  align?: 'start' | 'end';
  render: (row: T) => ReactNode;
  /** This column names the row (rendered as a row header, th scope=row). */
  rowHeader?: boolean;
}

export interface DataTableProps<T> {
  /** Accessible name (visually hidden caption). */
  label: string;
  columns: DataTableColumn<T>[];
  rows: T[];
  rowKey: (row: T) => string;
  /** Whole-row click (Enter on a focused row too). Prefer real links/buttons in cells. */
  onRowClick?: (row: T) => void;
  /** Dim a row (disabled tenant). */
  muted?: (row: T) => boolean;
  empty?: ReactNode;
  density?: 'md' | 'sm';
}

/** Real <table> with uppercase mono headers and hairline rows. */
export function DataTable<T>({ label, columns, rows, rowKey, onRowClick, muted, empty, density = 'md' }: DataTableProps<T>) {
  const onKey = (row: T) => (e: KeyboardEvent) => {
    if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      onRowClick?.(row);
    }
  };
  return (
    <div className={css.wrap} data-clickable={onRowClick ? 'true' : undefined}>
      <table className={css.table} data-density={density} data-clickable={onRowClick ? 'true' : undefined}>
        <caption className="nw-visually-hidden">{label}</caption>
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key} scope="col" className={css.th} data-width={c.width ?? 'auto'} data-align={c.align ?? 'start'}>{c.header}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && empty != null ? (
            <tr><td className={css.empty} colSpan={columns.length}>{empty}</td></tr>
          ) : (
            rows.map((row) => (
              <tr
                key={rowKey(row)}
                className={css.tr}
                data-muted={muted?.(row) ? 'true' : undefined}
                data-clickable={onRowClick ? 'true' : undefined}
                data-control={onRowClick ? '' : undefined}
                tabIndex={onRowClick ? 0 : undefined}
                onClick={onRowClick ? () => onRowClick(row) : undefined}
                onKeyDown={onRowClick ? onKey(row) : undefined}
              >
                {columns.map((c) => {
                  const Cell = c.rowHeader ? 'th' : 'td';
                  return (
                    <Cell key={c.key} scope={c.rowHeader ? 'row' : undefined} className={css.td} data-align={c.align ?? 'start'} data-width={c.width ?? 'auto'}>
                      {c.render(row)}
                    </Cell>
                  );
                })}
              </tr>
            ))
          )}
        </tbody>
      </table>
    </div>
  );
}
