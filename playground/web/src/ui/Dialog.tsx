// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Native <dialog> + showModal(): focus trap, inert page, top layer. Esc closes; focus returns.
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode, type SyntheticEvent } from 'react';
import { Button, IconButton } from './Button';
import { TextInput } from './inputs';
import { PortalContainerProvider } from './ThemeScope';
import css from './Dialog.module.css';

function useNativeDialog(open: boolean, pinned: boolean | undefined, onClose: () => void) {
  const [el, setEl] = useState<HTMLDialogElement | null>(null);
  const restore = useRef<HTMLElement | null>(null);
  const openRef = useRef(open);
  openRef.current = open;
  useEffect(() => {
    if (!el || pinned) return;
    if (open && !el.open) {
      restore.current = document.activeElement as HTMLElement | null;
      el.showModal();
    } else if (!open && el.open) {
      el.close();
    }
  }, [el, open, pinned]);
  useEffect(() => () => { restore.current?.focus?.(); }, []);
  const handlers = pinned
    ? {}
    : {
        onKeyDown: (e: KeyboardEvent<HTMLDialogElement>) => {
          // Nested Radix layers (Select, Menu) prevent default on their own Esc.
          if (e.key === 'Escape' && !e.defaultPrevented) {
            e.preventDefault();
            onClose();
          }
        },
        onCancel: (e: SyntheticEvent<HTMLDialogElement>) => {
          e.preventDefault();
          onClose();
        },
        onClose: () => {
          const r = restore.current;
          restore.current = null;
          r?.focus?.();
          if (openRef.current) onClose();
        },
      };
  return { el, setEl, handlers };
}

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  size?: 'md' | 'lg';
  children?: ReactNode;
  footer?: ReactNode;
  /** Kit only: render the dialog box inline (non-modal, static). */
  pinned?: boolean;
}

export function Dialog({ open, onClose, title, description, size = 'md', children, footer, pinned }: DialogProps) {
  const id = useId();
  const { el, setEl, handlers } = useNativeDialog(open, pinned, onClose);
  const show = open || pinned;
  return (
    <dialog
      ref={setEl}
      className={css.dialog}
      data-size={size}
      data-pinned={pinned ? 'true' : undefined}
      open={pinned ? true : undefined}
      aria-labelledby={`${id}-t`}
      aria-describedby={description ? `${id}-d` : undefined}
      {...handlers}
    >
      {show && (
        <PortalContainerProvider value={pinned ? null : el}>
          <div className={css.box}>
            <header className={css.head}>
              <div className={css.titles}>
                <h2 id={`${id}-t`} className={css.title}>{title}</h2>
                {description && <p id={`${id}-d`} className={css.description}>{description}</p>}
              </div>
              <IconButton icon="x" label="Close" size="sm" onClick={onClose} />
            </header>
            {children != null && <div className={css.body}>{children}</div>}
            {footer && <footer className={css.footer}>{footer}</footer>}
          </div>
        </PortalContainerProvider>
      )}
    </dialog>
  );
}

export interface AlertDialogProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  body?: ReactNode;
  confirmLabel: string;
  onConfirm: () => void | Promise<void>;
  /** Type-to-confirm: the confirm button stays disabled until this exact text is typed. */
  confirmText?: string;
  busy?: boolean;
  cancelLabel?: string;
  /** Kit only: render inline (non-modal, static). */
  pinned?: boolean;
}

/** Destructive confirmation: role=alertdialog, danger confirm, Cancel focused first. */
export function AlertDialog({ open, onClose, title, body, confirmLabel, onConfirm, confirmText, busy, cancelLabel = 'Cancel', pinned }: AlertDialogProps) {
  const id = useId();
  const [typed, setTyped] = useState('');
  const close = () => { if (!busy) onClose(); };
  const { setEl, handlers } = useNativeDialog(open, pinned, close);
  useEffect(() => { if (!open) setTyped(''); }, [open]);
  const blocked = confirmText !== undefined && typed !== confirmText;
  const show = open || pinned;
  return (
    <dialog
      ref={setEl}
      role="alertdialog"
      className={css.dialog}
      data-size="md"
      data-pinned={pinned ? 'true' : undefined}
      open={pinned ? true : undefined}
      aria-labelledby={`${id}-t`}
      aria-describedby={body ? `${id}-d` : undefined}
      {...handlers}
    >
      {show && (
        <form
          className={css.box}
          onSubmit={(e) => {
            e.preventDefault();
            if (!blocked && !busy) void onConfirm();
          }}
        >
          <header className={css.head}>
            <div className={css.titles}>
              <h2 id={`${id}-t`} className={css.title}>{title}</h2>
              {body && <div id={`${id}-d`} className={css.description}>{body}</div>}
            </div>
          </header>
          {confirmText !== undefined && (
            <div className={css.body}>
              <label htmlFor={`${id}-c`} className={css.confirmLabel}>
                Type <code className={css.confirmCode}>{confirmText}</code> to confirm
              </label>
              <TextInput id={`${id}-c`} mono value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" spellCheck={false} autoFocus={!pinned} />
            </div>
          )}
          <footer className={css.footer}>
            <Button variant="text" onClick={close} disabled={busy} autoFocus={confirmText === undefined && !pinned}>{cancelLabel}</Button>
            <Button type="submit" variant="danger" icon="trash" disabled={blocked} loading={busy}>{confirmLabel}</Button>
          </footer>
        </form>
      )}
    </dialog>
  );
}
