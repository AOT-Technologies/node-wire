// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// The header tenant: drives every screen and every API call (X-Tenant-ID).
import { create } from 'zustand';

const KEY = 'nw-tenant';
const DRAFTS = 'nw-tenant-drafts';

function read(key: string): string | null {
  try { return localStorage.getItem(key); } catch { return null; }
}

interface TenantState {
  tenant: string | null;
  /** Tenants created in the browser that have no saved config yet. */
  drafts: string[];
  setTenant: (t: string | null) => void;
  addDraft: (t: string) => void;
  removeDraft: (t: string) => void;
}

export const useTenant = create<TenantState>()((set, get) => ({
  tenant: read(KEY),
  drafts: JSON.parse(read(DRAFTS) ?? '[]') as string[],
  setTenant: (t) => {
    try { if (t) localStorage.setItem(KEY, t); else localStorage.removeItem(KEY); } catch { /* private mode */ }
    set({ tenant: t });
  },
  addDraft: (t) => {
    const drafts = [...new Set([...get().drafts, t])];
    try { localStorage.setItem(DRAFTS, JSON.stringify(drafts)); } catch { /* ignore */ }
    set({ drafts });
  },
  removeDraft: (t) => {
    const drafts = get().drafts.filter((d) => d !== t);
    try { localStorage.setItem(DRAFTS, JSON.stringify(drafts)); } catch { /* ignore */ }
    set({ drafts });
  },
}));

export const getTenant = () => useTenant.getState().tenant;
export const TENANT_ID = /^[a-z0-9][a-z0-9-]{0,62}$/;
