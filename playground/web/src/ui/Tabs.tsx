// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import * as RT from '@radix-ui/react-tabs';
import type { ReactNode } from 'react';
import css from './Tabs.module.css';

export interface TabsProps {
  value: string;
  onValueChange: (v: string) => void;
  items: { value: string; label: ReactNode; badge?: ReactNode; disabled?: boolean }[];
  /** Accessible name of the tab list. */
  label?: string;
  /** Content to the right of the tab list ("Last run · failed at step 5"). */
  end?: ReactNode;
  children?: ReactNode;
}

/** Underline tabs (Radix Tabs: arrow keys, Home/End, automatic activation). Children are TabPanel. */
export function Tabs({ value, onValueChange, items, label, end, children }: TabsProps) {
  return (
    <RT.Root value={value} onValueChange={onValueChange} className={css.root}>
      <div className={css.bar}>
        <RT.List aria-label={label} className={css.list}>
          {items.map((t) => (
            <RT.Trigger key={t.value} value={t.value} disabled={t.disabled} className={css.tab} data-control="">
              <span>{t.label}</span>
              {t.badge != null && <span className={css.badge}>{t.badge}</span>}
            </RT.Trigger>
          ))}
        </RT.List>
        {end && <div className={css.end}>{end}</div>}
      </div>
      {children}
    </RT.Root>
  );
}

export function TabPanel({ value, children }: { value: string; children: ReactNode }) {
  return <RT.Content value={value} className={css.panel}>{children}</RT.Content>;
}
