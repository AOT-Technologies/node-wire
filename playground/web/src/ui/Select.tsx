// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Select, on its own so screens that only need it (the header's tenant picker) don't load Menu,
// Popover and Combobox. Styles are shared with them in overlays.module.css.
import { useId, type ReactNode } from 'react';
import * as RS from '@radix-ui/react-select';
import { Icon, type IconName } from './Icon';
import { type ControlSize } from './Button';
import { usePortalContainer } from './ThemeScope';
import { groupBy } from './overlayUtils';
import css from './overlays.module.css';

/* ---------------------------------- Select ---------------------------------- */

export interface SelectItem {
  value: string;
  label: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
  group?: string;
  /** Right-aligned mono id ("post_message"). */
  hint?: string;
}

export interface SelectProps {
  label: string;
  hideLabel?: boolean;
  value: string;
  onValueChange: (v: string) => void;
  items: SelectItem[];
  placeholder?: string;
  size?: ControlSize;
  /** field = full-width 10px-radius control; pill = compact pill with the label inside (tenant switcher). */
  variant?: 'field' | 'pill';
  /** Leading icon inside the trigger (pill). */
  icon?: IconName;
  /** Monospace value text (tenant ids). */
  mono?: boolean;
  disabled?: boolean;
  /** Dashed border: the value needs attention (missing action/config). */
  warn?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  /** Kit only: render the list open inline (inert preview; Radix Select is always modal). */
  pinned?: boolean;
}

/** Radix Select: listbox with typeahead, Esc, focus return. */
export function Select({
  label, hideLabel, value, onValueChange, items, placeholder = 'Choose…', size = 'md', variant = 'field',
  icon, mono, disabled, warn, open, onOpenChange, pinned,
}: SelectProps) {
  const id = useId();
  const container = usePortalContainer();
  const labelId = `${id}-label`;
  const groups = groupBy(items);
  const current = items.find((i) => i.value === value);
  const labelInside = variant === 'pill';

  const renderItems = (preview: boolean) =>
    groups.map(([g, list], gi) => {
      const body = list.map((it) =>
        preview ? (
          <div key={it.value} className={css.item} data-state={it.value === value ? 'checked' : 'unchecked'} data-highlighted={it.value === value ? '' : undefined} data-disabled={it.disabled ? '' : undefined}>
            <ItemBody it={it} />
            {it.value === value && <span className={css.check}><Icon name="check" size={16} /></span>}
          </div>
        ) : (
          <RS.Item key={it.value} value={it.value} disabled={it.disabled} className={css.item}>
            <span className={css.itemMain}>
              <RS.ItemText>{it.label}</RS.ItemText>
              {it.description && <span className={css.itemDesc}>{it.description}</span>}
            </span>
            {it.hint && <span className={css.itemHint}>{it.hint}</span>}
            <RS.ItemIndicator className={css.check}><Icon name="check" size={16} /></RS.ItemIndicator>
          </RS.Item>
        ),
      );
      if (!g) {
        // An ungrouped block after a group (e.g. "Manage tenants") is set apart by a separator.
        const sep = gi > 0 && (preview ? <div className={css.sep} /> : <RS.Separator className={css.sep} />);
        return preview ? <div key={gi}>{sep}{body}</div> : <RS.Group key={gi}>{sep}{body}</RS.Group>;
      }
      return preview ? (
        <div key={gi}>
          {gi > 0 && <div className={css.sep} />}
          <div className={css.groupLabel}>{g}</div>
          {body}
        </div>
      ) : (
        <RS.Group key={gi}>
          {gi > 0 && <RS.Separator className={css.sep} />}
          <RS.Label className={css.groupLabel}>{g}</RS.Label>
          {body}
        </RS.Group>
      );
    });

  return (
    <div className={css.selectWrap} data-variant={variant}>
      {!labelInside && <span id={labelId} className={hideLabel ? 'nw-visually-hidden' : css.fieldLabel}>{label}</span>}
      <RS.Root value={value} onValueChange={onValueChange} disabled={disabled} open={open} onOpenChange={onOpenChange}>
        <RS.Trigger
          className={css.trigger}
          data-variant={variant}
          data-size={size}
          data-mono={mono ? 'true' : undefined}
          data-warn={warn ? 'true' : undefined}
          data-control=""
          aria-labelledby={labelInside && hideLabel ? undefined : labelId}
          aria-label={labelInside && hideLabel ? label : undefined}
        >
          {icon && <span className={css.triggerIcon}><Icon name={icon} size={16} /></span>}
          {labelInside && !hideLabel && <span id={labelId} className={css.prefix}>{label}</span>}
          <span className={css.value}>
            <RS.Value placeholder={placeholder}>{current?.label}</RS.Value>
          </span>
          {current?.hint && variant === 'field' && <span className={css.itemHint}>{current.hint}</span>}
          <RS.Icon className={css.chevron}><Icon name="chevron-down" size={16} /></RS.Icon>
        </RS.Trigger>
        <RS.Portal container={container}>
          <RS.Content className={css.content} position="popper" sideOffset={6} collisionPadding={12}>
            <RS.Viewport className={css.viewport}>{renderItems(false)}</RS.Viewport>
          </RS.Content>
        </RS.Portal>
      </RS.Root>
      {pinned && (
        <div className={css.content} data-pinned="true" aria-hidden="true" inert>
          <div className={css.viewport}>{renderItems(true)}</div>
        </div>
      )}
    </div>
  );
}

function ItemBody({ it }: { it: SelectItem }) {
  return (
    <>
      <span className={css.itemMain}>
        <span>{it.label}</span>
        {it.description && <span className={css.itemDesc}>{it.description}</span>}
      </span>
      {it.hint && <span className={css.itemHint}>{it.hint}</span>}
    </>
  );
}
