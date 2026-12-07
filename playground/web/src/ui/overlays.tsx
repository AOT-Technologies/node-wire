// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Radix Select / DropdownMenu / Popover and cmdk-in-a-Popover. Every overlay portals into the
// nearest ThemeScope (or <dialog>) so it keeps the right theme and stays in the top layer.
// `pinned` is for the /kit catalogue: shown open, non-modal, no autofocus, never dismissed.
import { useMemo, useState, type ReactElement, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import * as RDM from '@radix-ui/react-dropdown-menu';
import * as RP from '@radix-ui/react-popover';
import { Command } from 'cmdk';
import { Icon, type IconName } from './Icon';
import { IconButton } from './Button';
import { usePortalContainer } from './ThemeScope';
import css from './overlays.module.css';

import { groupBy, noop } from './overlayUtils';

export { Select, type SelectItem, type SelectProps } from './Select';

/* ----------------------------------- Menu ----------------------------------- */

export type MenuItem =
  | { label: ReactNode; onSelect: () => void; icon?: IconName; danger?: boolean; disabled?: boolean; /** Current choice (shaded). */ current?: boolean }
  | { heading: string }
  | 'separator';

export interface MenuProps {
  /** Accessible name of the trigger (and its text when trigger="button"). */
  label: string;
  icon?: IconName;
  /** icon = round "⋯" button; button = outline pill with the label and a chevron; or your own element (must forward a ref). */
  trigger?: 'icon' | 'button' | ReactElement;
  items: MenuItem[];
  align?: 'start' | 'center' | 'end';
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** Kit only: shown open, non-modal, never dismissed. */
  pinned?: boolean;
}

/** Radix DropdownMenu: menu-button pattern (Enter/Space/ArrowDown open, arrows move, Esc closes). */
export function Menu({ label, icon, trigger = 'icon', items, align = 'end', open, onOpenChange, pinned }: MenuProps) {
  const container = usePortalContainer();
  return (
    <RDM.Root open={pinned ? true : open} onOpenChange={pinned ? noop : onOpenChange} modal={!pinned}>
      <RDM.Trigger asChild>
        {typeof trigger === 'object' ? trigger : trigger === 'icon' ? (
          <IconButton icon={icon ?? 'more-horizontal'} label={label} variant="outline" size="sm" />
        ) : (
          <button type="button" className={css.menuButton} data-control="">
            {icon && <Icon name={icon} size={16} />}
            <span>{label}</span>
            <Icon name="chevron-down" size={16} />
          </button>
        )}
      </RDM.Trigger>
      <RDM.Portal container={container}>
        <RDM.Content
          className={css.content}
          data-kind="menu"
          align={align}
          sideOffset={6}
          collisionPadding={12}
          avoidCollisions={!pinned}
          onCloseAutoFocus={pinned ? (e) => e.preventDefault() : undefined}
        >
          {items.map((it, i) =>
            it === 'separator' ? (
              <RDM.Separator key={`sep-${i}`} className={css.sep} />
            ) : 'heading' in it ? (
              <RDM.Label key={`h-${i}`} className={css.groupLabel}>{it.heading}</RDM.Label>
            ) : (
              <RDM.Item key={i} className={css.item} data-danger={it.danger ? 'true' : undefined} data-current={it.current ? 'true' : undefined} disabled={it.disabled} onSelect={it.onSelect}>
                {it.icon && <span className={css.menuIcon} data-danger={it.danger ? 'true' : undefined}><Icon name={it.icon} size={16} /></span>}
                <span className={css.itemMain}>{it.label}</span>
              </RDM.Item>
            ),
          )}
        </RDM.Content>
      </RDM.Portal>
    </RDM.Root>
  );
}

/* ---------------------------------- Popover --------------------------------- */

export interface PopoverProps {
  /** The trigger element (rendered via asChild: must accept a ref and spread props, e.g. Button). */
  trigger: ReactElement;
  children: ReactNode;
  /** Accessible name of the floating panel. */
  label?: string;
  align?: 'start' | 'center' | 'end';
  side?: 'top' | 'right' | 'bottom' | 'left';
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  width?: 'sm' | 'md' | 'lg';
  /** Kit only: shown open, non-modal, no autofocus, never dismissed. */
  pinned?: boolean;
}

/** Radix Popover for floating panels. */
export function Popover({ trigger, children, label, align = 'start', side = 'bottom', open, onOpenChange, width = 'md', pinned }: PopoverProps) {
  const container = usePortalContainer();
  return (
    <RP.Root open={pinned ? true : open} onOpenChange={pinned ? noop : onOpenChange}>
      <RP.Trigger asChild>{trigger}</RP.Trigger>
      <RP.Portal container={container}>
        <RP.Content
          className={css.content}
          data-kind="popover"
          data-width={width}
          align={align}
          side={side}
          sideOffset={8}
          collisionPadding={12}
          avoidCollisions={!pinned}
          aria-label={label}
          onOpenAutoFocus={pinned ? (e) => e.preventDefault() : undefined}
          onInteractOutside={pinned ? (e) => e.preventDefault() : undefined}
        >
          {children}
        </RP.Content>
      </RP.Portal>
    </RP.Root>
  );
}

/* --------------------------------- Combobox --------------------------------- */

export interface ComboboxItem {
  value: string;
  label: ReactNode;
  keywords?: string[];
  group?: string;
  /** Right-aligned mono hint (type, id, "not set up"). */
  hint?: ReactNode;
  /** Leading element (a small Tile). */
  lead?: ReactNode;
  disabled?: boolean;
  /** Themed hover tooltip with the full text, for labels that get cut off. */
  title?: string;
}

export interface ComboboxProps {
  trigger: ReactElement;
  /** Heading + accessible name of the search ("Pick a value from context"). */
  label: string;
  placeholder?: string;
  items: ComboboxItem[];
  onSelect: (value: string) => void;
  emptyText?: string;
  /** Controlled search text. With onSearchChange, filtering is the caller's (server-side search). */
  search?: string;
  onSearchChange?: (s: string) => void;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  align?: 'start' | 'center' | 'end';
  side?: 'top' | 'right' | 'bottom' | 'left';
  width?: 'sm' | 'md' | 'lg';
  /** Kit only: shown open, non-modal, no autofocus, never dismissed. */
  pinned?: boolean;
}

/** cmdk command list inside a Radix Popover ("Search actions", "Pick a value from context"). */
export function Combobox({
  trigger, label, placeholder = 'Search…', items, onSelect, emptyText = 'Nothing matches.', search, onSearchChange,
  open, onOpenChange, align = 'start', side = 'bottom', width = 'md', pinned,
}: ComboboxProps) {
  const [innerOpen, setInnerOpen] = useState(false);
  const [tip, setTip] = useState<{ text: string; left: number; top: number } | null>(null);
  const container = usePortalContainer();
  const isOpen = pinned ? true : open ?? innerOpen;
  const setOpen = (v: boolean) => {
    if (pinned) return;
    setTip(null);
    if (open === undefined) setInnerOpen(v);
    onOpenChange?.(v);
  };
  const groups = useMemo(() => groupBy(items), [items]);
  const serverSide = onSearchChange !== undefined;
  return (
    <Popover trigger={trigger} open={isOpen} onOpenChange={setOpen} align={align} side={side} width={width} label={label} pinned={pinned}>
      <Command label={label} shouldFilter={!serverSide} loop className={css.command}>
        <div className={css.cmdHead}><span className={css.groupLabel} aria-hidden="true">{label}</span></div>
        <div className={css.cmdSearch}>
          <span className={css.cmdSearchIcon}><Icon name="search" size={16} /></span>
          <Command.Input
            className={css.cmdInput}
            placeholder={placeholder}
            autoFocus={!pinned}
            {...(serverSide ? { value: search ?? '' } : {})}
            onValueChange={(v) => { setTip(null); onSearchChange?.(v); }}
          />
        </div>
        <Command.List className={css.cmdList} onScroll={() => setTip(null)}>
          <Command.Empty className={css.cmdEmpty}>{emptyText}</Command.Empty>
          {groups.map(([g, list], gi) => {
            const body = list.map((it) => (
              <Command.Item
                key={it.value}
                value={it.value}
                keywords={[...(typeof it.label === 'string' ? [it.label] : []), ...(it.keywords ?? [])]}
                disabled={it.disabled}
                onPointerEnter={(e) => { const r = e.currentTarget.getBoundingClientRect(); setTip(it.title ? { text: it.title, left: r.left, top: r.bottom + 4 } : null); }}
                onPointerLeave={() => setTip(null)}
                className={css.cmdItem}
                onSelect={() => { onSelect(it.value); setOpen(false); }}
              >
                {it.lead}
                <span className={css.cmdLabel}>{it.label}</span>
                {it.hint != null && <span className={css.itemHint}>{it.hint}</span>}
              </Command.Item>
            ));
            return g ? <Command.Group key={gi} heading={g}>{body}</Command.Group> : <Command.Group key={gi}>{body}</Command.Group>;
          })}
        </Command.List>
      </Command>
      {tip && createPortal(<div className={css.tip} role="tooltip" style={{ left: tip.left, top: tip.top }}>{tip.text}</div>, container ?? document.body)}
    </Popover>
  );
}
