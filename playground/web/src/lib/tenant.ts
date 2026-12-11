// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The header tenant: drives every screen and every API call (X-Tenant-ID).
import { create } from 'zustand';

const KEY = 'nw-tenant';
/** Where earlier playgrounds kept tenants created in this browser; read once, then removed. */
const LEGACY_DRAFTS = 'nw-tenant-drafts';

function read(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}

interface TenantState {
  tenant: string | null;
  setTenant: (t: string | null) => void;
}

export const useTenant = create<TenantState>()((set) => ({
  tenant: read(KEY),
  setTenant: (t) => {
    try { if (t) localStorage.setItem(KEY, t); else localStorage.removeItem(KEY); } catch { /* private mode */ }
    set({ tenant: t });
  },
}));

/** Tenants an earlier playground kept only in this browser ("drafts"), removed from storage as
 * they are read: the caller creates them on the server once. */
export function takeLegacyDrafts(): string[] {
  const raw = read(LEGACY_DRAFTS);
  if (!raw) return [];
  try { localStorage.removeItem(LEGACY_DRAFTS); } catch { /* ignore */ }
  try {
    const list = JSON.parse(raw) as unknown;
    return Array.isArray(list) ? list.filter((t): t is string => typeof t === 'string' && TENANT_ID.test(t)) : [];
  } catch { return []; }
}

export const getTenant = () => useTenant.getState().tenant;
export const TENANT_ID = /^[a-z0-9][a-z0-9-]{0,62}$/;
