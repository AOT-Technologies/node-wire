// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import type { ComponentPropsWithRef, ReactNode } from 'react';
import { Link } from '@tanstack/react-router';
import { Icon, type IconName } from './Icon';
import css from './Button.module.css';

export type ButtonVariant = 'primary' | 'outline' | 'text' | 'danger' | 'quiet' | 'select';
export type ControlSize = 'md' | 'sm';

export interface ButtonProps extends Omit<ComponentPropsWithRef<'button'>, 'className' | 'style'> {
  variant?: ButtonVariant;
  size?: ControlSize;
  icon?: IconName;
  iconRight?: IconName;
  /** Fill the container width. */
  full?: boolean;
  /** Shows a spinner in place of the icon, sets aria-busy and blocks clicks. */
  loading?: boolean;
  /** Status colour for the leading icon ("1 step needs a config" → run, "Run failed" → fail). */
  iconTone?: 'ok' | 'fail' | 'run';
}

function Content({ icon, iconRight, loading, iconTone, children }: { icon?: IconName; iconRight?: IconName; loading?: boolean; iconTone?: ButtonProps['iconTone']; children?: ReactNode }) {
  const s = 16;
  return (
    <>
      {loading ? <span className={css.lead} data-tone="run"><Icon name="loader" size={s} spin /></span> : icon && <span className={css.lead} data-icon-tone={iconTone}><Icon name={icon} size={s} /></span>}
      {children != null && <span className={css.label}>{children}</span>}
      {iconRight && <span className={css.trail}><Icon name={iconRight} size={s} /></span>}
    </>
  );
}

/**
 * Pill button. primary = inverse + uppercase, outline = 1.5px control border, text = sentence case, danger = outline with a
 * fail-coloured icon, quiet = hairline pill in sentence case (status badges, "Open run view"), select = a field-shaped
 * picker trigger (label left, chevron right).
 */
export function Button({ variant = 'outline', size = 'md', icon, iconRight, iconTone, full, loading, type = 'button', disabled, children, ...rest }: ButtonProps) {
  return (
    <button
      type={type}
      className={css.button}
      data-control=""
      data-variant={variant}
      data-size={size}
      data-full={full ? 'true' : undefined}
      aria-busy={loading || undefined}
      disabled={disabled || loading}
      {...rest}
    >
      <Content icon={icon} iconRight={iconRight} loading={loading} iconTone={iconTone}>{children}</Content>
    </button>
  );
}

export interface LinkButtonProps {
  to: string;
  params?: Record<string, string>;
  search?: Record<string, unknown>;
  variant?: ButtonVariant;
  size?: ControlSize;
  icon?: IconName;
  iconRight?: IconName;
  full?: boolean;
  /** Called on pointer enter / focus (prefetch data for the target screen). */
  onPreload?: () => void;
  children: ReactNode;
}

/** A router link that looks like a Button. */
export function LinkButton({ to, params, search, variant = 'outline', size = 'md', icon, iconRight, full, onPreload, children }: LinkButtonProps) {
  return (
    <Link
      to={to as never}
      params={params as never}
      search={search as never}
      className={css.button}
      data-control=""
      data-variant={variant}
      data-size={size}
      data-full={full ? 'true' : undefined}
      onPointerEnter={onPreload}
      onFocus={onPreload}
    >
      <Content icon={icon} iconRight={iconRight}>{children}</Content>
    </Link>
  );
}

export interface TextLinkProps {
  /** In-app route (TanStack Link). */
  to?: string;
  params?: Record<string, string>;
  /** Plain href (docs, GitHub). */
  href?: string;
  /** Opens in a new tab, with an external-link icon and a hidden "(opens in a new tab)". */
  external?: boolean;
  /** title = a row's name: inherits weight, underline only on hover. */
  tone?: 'default' | 'muted' | 'title';
  children: ReactNode;
}

export function TextLink({ to, params, href, external, tone = 'default', children }: TextLinkProps) {
  const inner = (
    <>
      {children}
      {external && (
        <>
          <Icon name="external-link" size={16} />
          <span className="nw-visually-hidden"> (opens in a new tab)</span>
        </>
      )}
    </>
  );
  if (to) {
    return <Link to={to as never} params={params as never} className={css.textLink} data-tone={tone}>{inner}</Link>;
  }
  return (
    <a href={href} className={css.textLink} data-tone={tone} target={external ? '_blank' : undefined} rel={external ? 'noreferrer noopener' : undefined}>
      {inner}
    </a>
  );
}

export interface IconButtonProps extends Omit<ComponentPropsWithRef<'button'>, 'className' | 'style' | 'children'> {
  icon: IconName;
  /** Accessible name (aria-label) and tooltip. */
  label: string;
  variant?: 'ghost' | 'outline' | 'solid';
  size?: ControlSize;
  /** Toggle state (aria-pressed). */
  pressed?: boolean;
  /** Short mono text instead of the icon (the `{ }` bind button). `icon` is still required as a fallback. */
  glyph?: string;
}

/** Round icon-only button. */
export function IconButton({ icon, label, variant = 'ghost', size = 'md', pressed, glyph, type = 'button', ...rest }: IconButtonProps) {
  return (
    <button
      type={type}
      className={css.iconButton}
      data-control=""
      data-variant={variant}
      data-size={size}
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      {...rest}
    >
      {glyph ? <span className={css.glyph} aria-hidden="true">{glyph}</span> : <Icon name={icon} size={size === 'sm' ? 16 : 20} />}
    </button>
  );
}
