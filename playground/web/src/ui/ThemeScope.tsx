// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { createContext, useContext, useState, type ReactNode } from 'react';
import css from './ThemeScope.module.css';

/** Where overlays (Select, Menu, Popover, Combobox) portal to. `null` = document.body. */
const PortalContainer = createContext<HTMLElement | null>(null);

export function usePortalContainer(): HTMLElement | undefined {
  return useContext(PortalContainer) ?? undefined;
}

/** Internal: lets a modal <dialog> keep its overlays inside the top layer. */
export const PortalContainerProvider = PortalContainer.Provider;

export interface ThemeScopeProps {
  theme: 'light' | 'dark';
  /** `panel` = bordered card (the kit's side-by-side panels); `plain` = just the theme root. */
  variant?: 'plain' | 'panel';
  label?: string;
  children: ReactNode;
}

/**
 * A subtree with its own `data-theme`. Overlays opened inside portal into it, so they
 * pick up the same theme (the app itself sets data-theme on <html>).
 */
export function ThemeScope({ theme, variant = 'plain', label, children }: ThemeScopeProps) {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  return (
    <div ref={setEl} data-theme={theme} data-variant={variant} className={css.scope} aria-label={label} role={label ? 'group' : undefined}>
      <PortalContainer.Provider value={el}>{children}</PortalContainer.Provider>
    </div>
  );
}
