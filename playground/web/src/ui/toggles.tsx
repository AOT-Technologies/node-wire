// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useId, useRef, type KeyboardEvent, type ReactNode } from 'react';
import { Icon } from './Icon';
import type { ControlSize } from './Button';
import css from './toggles.module.css';

export interface SwitchProps {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
  hideLabel?: boolean;
  disabled?: boolean;
  /** Text after the switch that reflects the state ("Enabled"/"Disabled"); defaults to none. */
  stateLabels?: [on: string, off: string];
}

/** role=switch button: Space/Enter toggle (native button activation). */
export function Switch({ checked, onChange, label, hideLabel, disabled, stateLabels }: SwitchProps) {
  const id = useId();
  return (
    <span className={css.switchRow} data-disabled={disabled ? 'true' : undefined}>
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={hideLabel ? label : undefined}
        aria-labelledby={hideLabel ? undefined : `${id}-l`}
        disabled={disabled}
        className={css.track}
        data-checked={checked ? 'true' : 'false'}
        onClick={() => onChange(!checked)}
      >
        <span className={css.thumb} />
      </button>
      {!hideLabel && <label id={`${id}-l`} htmlFor={id} className={css.switchLabel}>{label}</label>}
      {stateLabels && <span className={css.stateLabel} aria-hidden="true">{checked ? stateLabels[0] : stateLabels[1]}</span>}
    </span>
  );
}

export interface SwitchChipProps {
  checked: boolean;
  onChange: (v: boolean) => void;
  label: string;
  disabled?: boolean;
}

/** A pill chip holding a small switch ("Set up only", "Errors only"). */
export function SwitchChip({ checked, onChange, label, disabled }: SwitchChipProps) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      disabled={disabled}
      className={css.chip}
      data-control=""
      data-checked={checked ? 'true' : 'false'}
      onClick={() => onChange(!checked)}
    >
      <span className={css.track} data-size="sm" data-checked={checked ? 'true' : 'false'} aria-hidden="true"><span className={css.thumb} /></span>
      <span>{label}</span>
    </button>
  );
}

export interface CheckboxRowProps {
  checked: boolean;
  onChange: (v: boolean) => void;
  title: string;
  description?: ReactNode;
  disabled?: boolean;
  /** Shown on hover over the whole row, e.g. why it is disabled (a disabled input gets no hover). */
  hint?: string;
}

/** Big checkbox + title + description ("Python wheels — Needs Docker on the server"). */
export function CheckboxRow({ checked, onChange, title, description, disabled, hint }: CheckboxRowProps) {
  const id = useId();
  return (
    <label className={css.checkRow} data-disabled={disabled ? 'true' : undefined} title={hint}>
      <span className={css.checkBox}>
        <input
          type="checkbox"
          className={css.checkInput}
          checked={checked}
          disabled={disabled}
          aria-describedby={description ? `${id}-d` : undefined}
          onChange={(e) => onChange(e.target.checked)}
        />
        <span className={css.checkMark} aria-hidden="true"><Icon name="check" size={16} /></span>
      </span>
      <span className={css.checkText}>
        <span className={css.checkTitle}>{title}</span>
        {description && <span id={`${id}-d`} className={css.checkDesc}>{description}</span>}
      </span>
    </label>
  );
}

interface RovingOption { value: string; disabled?: boolean }

/** Arrow keys / Home / End move focus and selection across enabled options (radio pattern). */
function useRoving<T extends RovingOption>(options: T[], value: string, onChange: (v: string) => void) {
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const enabled = options.map((o, i) => (o.disabled ? -1 : i)).filter((i) => i >= 0);
  const current = options.findIndex((o) => o.value === value);
  const tabStop = current >= 0 && !options[current].disabled ? current : enabled[0];
  const onKeyDown = (e: KeyboardEvent) => {
    const pos = enabled.indexOf(current >= 0 ? current : enabled[0]);
    let next: number | undefined;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = enabled[(pos + 1) % enabled.length];
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = enabled[(pos - 1 + enabled.length) % enabled.length];
    else if (e.key === 'Home') next = enabled[0];
    else if (e.key === 'End') next = enabled[enabled.length - 1];
    if (next === undefined) return;
    e.preventDefault();
    refs.current[next]?.focus();
    onChange(options[next].value);
  };
  return { refs, tabStop, onKeyDown };
}

export interface RadioGroupProps {
  label: string;
  /** Visually hide the group label (it stays the accessible name). */
  hideLabel?: boolean;
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: ReactNode; description?: ReactNode; disabled?: boolean }[];
  /** row: cards side by side, wrapping ("Actions to serve", board 10). Default: stacked. */
  layout?: 'stack' | 'row';
}

/** Stacked radio cards (model picker, "Actions to serve"). Roving tabindex + arrow keys. */
export function RadioGroup({ label, hideLabel, value, onChange, options, layout = 'stack' }: RadioGroupProps) {
  const id = useId();
  const { refs, tabStop, onKeyDown } = useRoving(options, value, onChange);
  return (
    <div className={css.radioWrap}>
      <span id={`${id}-l`} className={hideLabel ? 'nw-visually-hidden' : css.groupLabel}>{label}</span>
      <div role="radiogroup" aria-labelledby={`${id}-l`} className={css.radioGroup} data-layout={layout} onKeyDown={onKeyDown}>
        {options.map((o, i) => (
          <button
            key={o.value}
            ref={(el) => { refs.current[i] = el; }}
            type="button"
            role="radio"
            aria-checked={o.value === value}
            aria-describedby={o.description ? `${id}-${i}-d` : undefined}
            tabIndex={i === tabStop ? 0 : -1}
            disabled={o.disabled}
            className={css.radio}
            data-control=""
            onClick={() => onChange(o.value)}
          >
            <span className={css.radioRing} aria-hidden="true" />
            <span className={css.checkText}>
              <span className={css.checkTitle}>{o.label}</span>
              {o.description && <span id={`${id}-${i}-d`} className={css.checkDesc}>{o.description}</span>}
            </span>
          </button>
        ))}
      </div>
    </div>
  );
}

export interface SegmentedProps {
  label: string;
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: ReactNode; disabled?: boolean }[];
  size?: ControlSize;
}

/** Pill segmented control with radio semantics ("All / Healthcare / Messaging"). */
export function Segmented({ label, value, onChange, options, size = 'md' }: SegmentedProps) {
  const { refs, tabStop, onKeyDown } = useRoving(options, value, onChange);
  return (
    <div role="radiogroup" aria-label={label} className={css.segmented} data-size={size} onKeyDown={onKeyDown}>
      {options.map((o, i) => (
        <button
          key={o.value}
          ref={(el) => { refs.current[i] = el; }}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          tabIndex={i === tabStop ? 0 : -1}
          disabled={o.disabled}
          className={css.segment}
          onClick={() => onChange(o.value)}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
