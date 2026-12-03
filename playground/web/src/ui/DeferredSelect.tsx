// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// A Select for screens that must not load Radix Select up front (the header, on every page): until
// the first sign of use it renders the trigger alone, with the same markup and classes as Select's,
// then swaps in the real Select. A press made before Select arrives opens it once loaded, and focus
// moves to the real trigger, so it behaves as if Select had been there all along.
import { useEffect, useId, useRef, useState, type ComponentType, type KeyboardEvent } from 'react';
import { Icon } from './Icon';
import type { SelectProps } from './Select';
import css from './overlays.module.css';

let loaded: ComponentType<SelectProps> | null = null;
const loadSelect = () => import('./Select').then((m) => (loaded = m.Select));

const OPEN_KEYS = new Set(['Enter', ' ', 'ArrowDown', 'ArrowUp']);

export function DeferredSelect(props: SelectProps) {
  const [Real, setReal] = useState<ComponentType<SelectProps> | null>(() => loaded);
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLDivElement>(null);
  const hadFocus = useRef(false);
  const id = useId();

  const load = () => { if (!Real) void loadSelect().then((S) => setReal(() => S)); };
  const openOnLoad = () => { setOpen(true); load(); };

  useEffect(() => {
    // The stand-in had focus: give it to the real trigger it was replaced by.
    if (Real && hadFocus.current) wrap.current?.querySelector<HTMLButtonElement>('button[role="combobox"]')?.focus();
  }, [Real]);

  if (Real) {
    return (
      <div ref={wrap} style={{ display: 'contents' }}>
        <Real {...props} open={props.open ?? open}
          onOpenChange={(o) => { setOpen(o); props.onOpenChange?.(o); }} />
      </div>
    );
  }

  const { label, hideLabel, value, items, placeholder = 'Choose…', size = 'md', variant = 'field', icon, mono, disabled, warn } = props;
  const current = items.find((i) => i.value === value);
  const labelInside = variant === 'pill';
  const labelId = `${id}-label`;
  return (
    <div ref={wrap} className={css.selectWrap} data-variant={variant}>
      {!labelInside && <span id={labelId} className={hideLabel ? 'nw-visually-hidden' : css.fieldLabel}>{label}</span>}
      <button
        type="button"
        role="combobox"
        aria-expanded="false"
        aria-autocomplete="none"
        dir="ltr"
        data-state="closed"
        data-placeholder={current ? undefined : ''}
        disabled={disabled}
        data-disabled={disabled ? '' : undefined}
        className={css.trigger}
        data-variant={variant}
        data-size={size}
        data-mono={mono ? 'true' : undefined}
        data-warn={warn ? 'true' : undefined}
        data-control=""
        aria-labelledby={labelInside && hideLabel ? undefined : labelId}
        aria-label={labelInside && hideLabel ? label : undefined}
        onPointerEnter={load}
        onFocus={() => { hadFocus.current = true; load(); }}
        onBlur={() => { hadFocus.current = false; }}
        onTouchStart={load}
        onPointerDown={(e) => { if (e.button === 0) { e.preventDefault(); hadFocus.current = true; openOnLoad(); } }}
        onKeyDown={(e: KeyboardEvent) => { if (OPEN_KEYS.has(e.key)) { e.preventDefault(); openOnLoad(); } }}
      >
        {icon && <span className={css.triggerIcon}><Icon name={icon} size={16} /></span>}
        {labelInside && !hideLabel && <span id={labelId} className={css.prefix}>{label}</span>}
        <span className={css.value}><span style={{ pointerEvents: 'none' }}>{current ? current.label : placeholder}</span></span>
        {current?.hint && variant === 'field' && <span className={css.itemHint}>{current.hint}</span>}
        <span aria-hidden="true" className={css.chevron}><Icon name="chevron-down" size={16} /></span>
      </button>
    </div>
  );
}
