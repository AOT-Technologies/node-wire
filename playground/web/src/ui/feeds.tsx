// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { useId, useLayoutEffect, useRef, useState, type DragEvent, type ReactNode } from 'react';
import { Icon } from './Icon';
import { formatBytes } from './format';
import css from './feeds.module.css';

export interface LiveLogProps {
  label: string;
  lines: string[];
  /** Header status ("Not run", a StatusLine…). */
  status?: ReactNode;
  maxHeight?: 'sm' | 'md' | 'lg';
  /** Keep the body at least this tall (a log beside a long form). Default: sm. */
  minHeight?: 'sm' | 'md' | 'lg';
  /** Shown while there are no lines. */
  placeholder?: ReactNode;
}

/** Streaming CLI output: role=log, aria-live=polite, sticks to the bottom as lines arrive. */
export function LiveLog({ label, lines, status, maxHeight = 'md', minHeight, placeholder }: LiveLogProps) {
  const id = useId();
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines.length]);
  return (
    <div className={css.log}>
      <header className={css.logHead}>
        <span id={`${id}-l`} className={css.logLabel}>{label}</span>
        {status && <span className={css.logStatus}>{status}</span>}
      </header>
      <div
        ref={ref}
        role="log"
        aria-live="polite"
        aria-labelledby={`${id}-l`}
        tabIndex={0}
        className={css.logBody}
        data-max={maxHeight}
        data-min={minHeight}
      >
        {lines.length === 0 && placeholder ? <p className={css.logPlaceholder}>{placeholder}</p> : null}
        {lines.map((l, i) => <div key={i} className={css.logLine}>{l || ' '}</div>)}
      </div>
    </div>
  );
}

export interface DropZoneProps {
  label: string;
  hint?: ReactNode;
  accept?: string;
  multiple?: boolean;
  onFiles: (files: File[]) => void;
  /** `meta` is shown after the size ("uploaded", "from a URL"). */
  files?: { name: string; size?: number | null; meta?: string }[];
  onRemove?: (name: string) => void;
  /** Replace opens this instead of the file picker (e.g. a picker that also takes a URL). */
  onReplace?: () => void;
  /** lg: a tall centred target with the hint inside ("Docs and samples", board 11). */
  size?: 'md' | 'lg';
}

/** Dashed drop target with a Browse button; lists chosen files with Replace/Remove. */
export function DropZone({ label, hint, accept, multiple, onFiles, files = [], onRemove, onReplace, size = 'md' }: DropZoneProps) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const take = (list: FileList | null) => {
    const arr = list ? Array.from(list) : [];
    if (arr.length) onFiles(multiple ? arr : arr.slice(0, 1));
  };
  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setOver(false);
    take(e.dataTransfer.files);
  };
  const has = files.length > 0;
  return (
    <div className={css.dz} role="group" aria-labelledby={`${id}-l`} aria-describedby={hint ? `${id}-h` : undefined}>
      <span id={`${id}-l`} className={css.dzLabel}>{label}</span>
      <div
        className={css.dzBox}
        data-over={over ? 'true' : undefined}
        data-has={has ? 'true' : undefined}
        data-size={size}
        onDragOver={(e) => { e.preventDefault(); setOver(true); }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
      >
        {has ? (
          <ul className={css.dzFiles}>
            {files.map((f) => (
              <li key={f.name} className={css.dzFile}>
                <Icon name="file" size={20} />
                <span className={css.dzFileText}>
                  <span className={css.dzFileName}>{f.name}</span>
                  <span className={css.dzFileSize}>{[f.size != null ? formatBytes(f.size) : null, f.meta].filter(Boolean).join(' · ')}</span>
                </span>
                {onRemove && (
                  <button type="button" className={css.dzAction} data-control="" aria-label={`Remove ${f.name}`} onClick={() => onRemove(f.name)}>
                    <Icon name="x" size={16} />
                  </button>
                )}
              </li>
            ))}
          </ul>
        ) : size === 'lg' ? (
          <span className={css.dzPromptLg}>
            <Icon name="upload" size={20} />
            <span className={css.dzPromptTitle}>
              Drop {multiple ? 'files' : 'a file'} here or{' '}
              <button type="button" className={css.dzLink} onClick={() => input.current?.click()}>browse</button>
            </span>
            {hint && <span id={`${id}-h`} className={css.dzHint}>{hint}</span>}
          </span>
        ) : (
          <span className={css.dzPrompt}>
            <Icon name="upload" size={20} />
            <span>Drop {multiple ? 'files' : 'a file'} here or</span>
          </span>
        )}
        {(size !== 'lg' || has) && <button type="button" className={css.dzBrowse} data-control="" onClick={() => (has && onReplace ? onReplace() : input.current?.click())}>
          {has ? 'Replace' : 'Browse'}
        </button>}
        <input
          ref={input}
          type="file"
          hidden
          tabIndex={-1}
          accept={accept}
          multiple={multiple}
          aria-label={label}
          onChange={(e) => { take(e.target.files); e.target.value = ''; }}
        />
      </div>
      {hint && (size !== 'lg' || has) && <p id={`${id}-h`} className={css.dzHint}>{hint}</p>}
    </div>
  );
}
