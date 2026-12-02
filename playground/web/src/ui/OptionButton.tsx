// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import type { ComponentPropsWithRef, ReactNode } from 'react';
import { Icon, type IconName } from './Icon';
import css from './OptionButton.module.css';

export interface OptionButtonProps extends Omit<ComponentPropsWithRef<'button'>, 'className' | 'style' | 'children'> {
  /** option = one pickable item in a list (aria-pressed when `selected`); add = dashed "+ New …" slot. */
  variant?: 'option' | 'add';
  selected?: boolean;
  icon?: IconName;
  children: ReactNode;
}

/** 10px-radius list button (board 05 config list): pickable options and a dashed add slot. */
export function OptionButton({ variant = 'option', selected, icon, type = 'button', children, ...rest }: OptionButtonProps) {
  return (
    <button
      type={type}
      className={css.option}
      data-control=""
      data-variant={variant}
      aria-pressed={variant === 'option' ? !!selected : undefined}
      {...rest}
    >
      {icon && <Icon name={icon} size={16} />}
      {children}
    </button>
  );
}
