// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The app header (board 01) on every screen: logo, tenant switcher, AI models, nav, GitHub, theme
// toggle. The AI models dialog is mounted here once, so it opens from every page and every picker.
import { useEffect } from 'react';
import { Link, Outlet, useNavigate, useRouterState } from '@tanstack/react-router';
import { useQueryClient } from '@tanstack/react-query';
import { DeferredSelect, IconButton, Inline, Text } from '../ui';
import { keys, useStatus, useTenants } from '../lib/queries';
import { post } from '../lib/api';
import { useCanManageSettings } from '../lib/auth';
import { takeLegacyDrafts, useTenant } from '../lib/tenant';
import { useTheme } from '../lib/theme';
import { AiModelsButton } from './models/AiModelsButton';
import { AiModelsDialogMount } from './models/AiModelsDialogMount';
import { AuthGate } from './auth/AuthGate';
import { UserMenu } from './auth/UserMenu';
import css from './AppShell.module.css';

const NAV = [
  { to: '/connectors', label: 'Connectors' },
  { to: '/chat', label: 'Chat' },
  { to: '/circuits', label: 'Circuits' },
] as const;
const MANAGE = '__manage__';

/** Tenants an earlier playground kept only in this browser become real tenants, once. */
function useHandOverDrafts(enabled: boolean) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!enabled) return;
    const drafts = takeLegacyDrafts();
    if (!drafts.length) return;
    // A tenant that exists already (409) is fine: the draft is simply real now.
    void Promise.allSettled(drafts.map((id) => post('tenants', { id }, { tenant: null }))).then(() => {
      void qc.invalidateQueries({ queryKey: keys.tenants });
      void qc.invalidateQueries({ queryKey: ['tenant-list'] });
    });
  }, [enabled, qc]);
}

export function TenantSwitcher() {
  const status = useStatus().data;
  const tenants = useTenants(!!status?.multitenancy);
  const { tenant, setTenant } = useTenant();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const canManage = useCanManageSettings();
  const all = tenants.data ?? [];
  useHandOverDrafts(!!status?.multitenancy && canManage);
  useEffect(() => {
    if (!status?.multitenancy || !tenants.data) return;
    if (!tenant || !all.includes(tenant)) setTenant(all[0] ?? null);
  }, [status?.multitenancy, tenants.data, tenant, all.join(',')]); // eslint-disable-line react-hooks/exhaustive-deps
  // Until /status answers, show the remembered tenant (disabled) instead of nothing: the pill
  // popping in later widened the header and pushed the page down (layout shift).
  // isPending, not !data: a failed tenants request must leave the switcher usable.
  const loading = !status || (status.multitenancy && tenants.isPending);
  if (status && !status.multitenancy) return null;
  // DeferredSelect: the header is on every page, so Radix Select loads on first use, not up front.
  return (
    <DeferredSelect
      label="Tenant"
      variant="pill"
      icon="building"
      mono
      disabled={loading}
      value={tenant ?? ''}
      placeholder="No tenant yet"
      onValueChange={(v) => {
        if (v === MANAGE) { navigate({ to: '/tenants' }); return; }
        setTenant(v);
        qc.invalidateQueries({ queryKey: ['connectors'] });
        qc.invalidateQueries({ queryKey: ['connector'] });
      }}
      items={[
        ...(loading && tenant && !all.includes(tenant) ? [{ value: tenant, label: tenant, group: 'Tenants' }] : []),
        ...all.map((t) => ({ value: t, label: t, group: 'Tenants' })),
        { value: MANAGE, label: 'Manage tenants' },
      ]}
    />
  );
}

/** Sign-in first on a deployed playground: no screen (and no API call it makes) before that. */
export function AppShell() {
  return <AuthGate><Shell /></AuthGate>;
}

function Shell() {
  const [theme, toggle] = useTheme();
  const status = useStatus().data;
  const path = useRouterState({ select: (s) => s.location.pathname });
  const fullBleed = /^(\/playground)?\/(circuits\/[^/]+|chat)/.test(path);
  return (
    <div className={css.shell} data-layout={fullBleed ? 'full' : 'page'}>
      <a className="nw-visually-hidden" href="#main">Skip to content</a>
      <header className={css.header}>
        <Inline gap={4} align="center">
          <Link to="/" className={css.logo} aria-label="node-wire Playground home">
            <svg className={css.mark} viewBox="0 0 28 28" width="28" height="28" aria-hidden="true">
              <circle cx="7" cy="14" r="4.5" fill="none" stroke="currentColor" strokeWidth="2.2" />
              <circle cx="21" cy="14" r="4.5" fill="currentColor" />
              <line x1="11.5" y1="14" x2="16.5" y2="14" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
            </svg>
            {/* The spaces keep the visible text "node-wire Playground", which the label starts with. */}
            <span className={css.wordmark}>node-wire</span>{' '}
            <span className={css.divider} aria-hidden="true" />{' '}
            <Text role="small" tone="muted" as="span">Playground</Text>
          </Link>
          <TenantSwitcher />
          <AiModelsButton />
        </Inline>
        <Inline gap={2} align="center">
          <nav aria-label="Main">
            <ul className={css.nav}>
              {NAV.map((n) => (
                <li key={n.to}>
                  <Link to={n.to} className={css.navLink} activeProps={{ 'aria-current': 'page' } as never} data-control="">
                    {n.label}
                  </Link>
                </li>
              ))}
            </ul>
          </nav>
          <a className={css.iconLink} href={status?.repo ?? 'https://github.com/AOT-Technologies/node-wire'} target="_blank" rel="noreferrer" aria-label="node-wire on GitHub" data-control="">
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d="M15 22v-4a4.8 4.8 0 0 0-1-3.5c3 0 6-2 6-5.5.08-1.25-.27-2.48-1-3.5.28-1.15.28-2.35 0-3.5 0 0-1 0-3 1.5-2.64-.5-5.36-.5-8 0C6 2 5 2 5 2c-.3 1.15-.3 2.35 0 3.5A5.4 5.4 0 0 0 4 9c0 3.5 3 5.5 6 5.5-.39.49-.68 1.05-.85 1.65-.17.6-.22 1.23-.15 1.85v4" /><path d="M9 18c-4.51 2-5-2-7-2" /></svg>
          </a>
          <IconButton icon="contrast" label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'} variant="outline" onClick={toggle} />
          <UserMenu />
        </Inline>
      </header>
      <main id="main" className={css.main} tabIndex={-1}>
        <Outlet />
      </main>
      <AiModelsDialogMount />
      {!fullBleed && (
        <footer className={css.footer}>
          <Inline gap={4} justify="between" wrap>
            <Text role="caption">node-wire {status?.version ?? ''} · {status?.mode === 'deployed' ? 'deployed playground' : 'local playground'}</Text>
          </Inline>
        </footer>
      )}
    </div>
  );
}
