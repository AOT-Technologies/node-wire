// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import {
  Children, cloneElement, isValidElement, useId, useLayoutEffect, useRef, useState,
  type ComponentPropsWithRef, type ReactElement, type ReactNode,
} from 'react';
import { Icon } from './Icon';
import type { ControlSize } from './Button';
import css from './inputs.module.css';

export interface TextInputProps extends Omit<ComponentPropsWithRef<'input'>, 'className' | 'style' | 'size'> {
  /** Monospace value (ids, URLs, secrets, paths). */
  mono?: boolean;
  size?: ControlSize;
  invalid?: boolean;
}

export function TextInput({ mono, size = 'md', invalid, type = 'text', ...rest }: TextInputProps) {
  return (
    <input
      type={type}
      className={css.input}
      data-mono={mono ? 'true' : undefined}
      data-size={size}
      aria-invalid={invalid || rest['aria-invalid'] || undefined}
      {...rest}
    />
  );
}

export type SecretInputProps = Omit<TextInputProps, 'type' | 'mono'>;

/** Masked input with a show/hide toggle. Pair with Field hint "Stored as a secret, never shown again". */
export function SecretInput({ size = 'md', invalid, ...rest }: SecretInputProps) {
  const [shown, setShown] = useState(false);
  return (
    <span className={css.affix} data-size={size}>
      <TextInput
        {...rest}
        type={shown ? 'text' : 'password'}
        mono
        size={size}
        invalid={invalid}
        autoComplete={rest.autoComplete ?? 'off'}
        spellCheck={false}
      />
      <button
        type="button"
        className={css.affixButton}
        data-control=""
        aria-label={shown ? 'Hide value' : 'Show value'}
        aria-pressed={shown}
        onClick={() => setShown((s) => !s)}
        disabled={rest.disabled}
      >
        <Icon name={shown ? 'eye-off' : 'eye'} size={16} />
      </button>
    </span>
  );
}

export interface SearchInputProps {
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  /** Accessible name (no visible label; the placeholder is not a label). */
  label: string;
  size?: ControlSize;
  id?: string;
  autoFocus?: boolean;
}

/** Pill search field with a magnifier. */
export function SearchInput({ value, onChange, placeholder, label, size = 'md', id, autoFocus }: SearchInputProps) {
  return (
    <span className={css.search} data-size={size}>
      <span className={css.searchIcon}><Icon name="search" size={16} /></span>
      <input
        id={id}
        type="search"
        className={css.searchInput}
        aria-label={label}
        placeholder={placeholder}
        value={value}
        autoFocus={autoFocus}
        onChange={(e) => onChange(e.target.value)}
      />
    </span>
  );
}

export interface TextAreaProps extends Omit<ComponentPropsWithRef<'textarea'>, 'className' | 'style'> {
  rows?: number;
  /** Grow with the content (chat composer). */
  autoGrow?: boolean;
  mono?: boolean;
  invalid?: boolean;
  /** No box of its own: sits inside a framed composer (chat). The frame shows focus. */
  bare?: boolean;
}

export function TextArea({ rows = 3, autoGrow, mono, invalid, bare, ref, ...rest }: TextAreaProps) {
  const inner = useRef<HTMLTextAreaElement | null>(null);
  const value = rest.value;
  useLayoutEffect(() => {
    const el = inner.current;
    if (!autoGrow || !el) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  }, [autoGrow, value, rows]);
  return (
    <textarea
      ref={(el) => {
        inner.current = el;
        if (typeof ref === 'function') ref(el);
        else if (ref) ref.current = el;
      }}
      rows={rows}
      className={css.textarea}
      data-mono={mono ? 'true' : undefined}
      data-autogrow={autoGrow ? 'true' : undefined}
      data-bare={bare ? 'true' : undefined}
      aria-invalid={invalid || undefined}
      {...rest}
    />
  );
}

export interface FieldProps {
  label: string;
  /** Id of the control. When missing, one is generated and given to the (single) child. */
  htmlFor?: string;
  hint?: ReactNode;
  /** Adds "· optional" to the label. */
  optional?: boolean;
  /** Adds "required" at the end of the label row. */
  required?: boolean;
  error?: string;
  /** Extra label text (" · used by the tests") or a trailing action ("Edit config"). */
  suffix?: ReactNode;
  children: ReactNode;
}

/** Label + control + hint + error (role=alert). Wires id/aria-describedby/aria-invalid onto the child. */
export function Field({ label, htmlFor, hint, optional, required, error, suffix, children }: FieldProps) {
  const auto = useId();
  const only = Children.count(children) === 1 && isValidElement(children) ? (children as ReactElement<Record<string, unknown>>) : null;
  const id = htmlFor ?? (only?.props.id as string | undefined) ?? `${auto}-control`;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [only?.props['aria-describedby'] as string | undefined, hintId, errorId].filter(Boolean).join(' ') || undefined;
  const control = only
    ? cloneElement(only, {
        id,
        'aria-describedby': describedBy,
        ...(error ? { 'aria-invalid': true, ...(typeof only.type === 'string' ? {} : { invalid: true }) } : {}),
        ...(required ? { required: true } : {}),
      })
    : children;
  return (
    <div className={css.field}>
      <div className={css.labelRow}>
        <label htmlFor={id} className={css.label}>
          {label}
          {optional && <span className={css.labelExtra}> · optional</span>}
        </label>
        {suffix && <span className={css.suffix}>{suffix}</span>}
        {required && <span className={css.required}>required</span>}
      </div>
      {control}
      {hint && <p id={hintId} className={css.hint}>{hint}</p>}
      {error && (
        <p id={errorId} className={css.error} role="alert">
          <span className={css.errorIcon}><Icon name="alert-circle" size={16} /></span>
          {error}
        </p>
      )}
    </div>
  );
}

export interface NativeSelectProps {
  label: string;
  hideLabel?: boolean;
  value: string;
  onChange: (v: string) => void;
  options: { value: string; label: string }[];
  size?: ControlSize;
  disabled?: boolean;
  /** Monospace value (run pickers: "Run #3 · failed · just now"). */
  mono?: boolean;
}

/** Pill-styled native <select> (filters, sort, run picker). */
export function NativeSelect({ label, hideLabel, value, onChange, options, size = 'md', disabled, mono }: NativeSelectProps) {
  const id = useId();
  return (
    <span className={css.nativeWrap}>
      <label htmlFor={id} className={hideLabel ? 'nw-visually-hidden' : css.inlineLabel}>{label}</label>
      <span className={css.nativeBox} data-size={size}>
        <select
          id={id}
          className={css.native}
          data-control=""
          data-mono={mono ? 'true' : undefined}
          value={value}
          disabled={disabled}
          onChange={(e) => onChange(e.target.value)}
        >
          {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
        </select>
        <span className={css.nativeChevron}><Icon name="chevron-down" size={16} /></span>
      </span>
    </span>
  );
}
