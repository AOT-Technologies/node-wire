// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';
import { showNoTenant } from './NoTenant';

const base = { multitenancy: true, tenant: null, tenants: undefined, tenantsFailed: false, drafts: [] as string[] };

describe('showNoTenant', () => {
  it('waits while tenants load or the switcher is picking one (no empty-state flash)', () => {
    expect(showNoTenant(base)).toBe(false);
    expect(showNoTenant({ ...base, tenants: ['acme'] })).toBe(false);
    expect(showNoTenant({ ...base, tenants: [], drafts: ['draft'] })).toBe(false);
  });
  it('shows it when there is no tenant to pick, or the tenants request failed', () => {
    expect(showNoTenant({ ...base, tenants: [] })).toBe(true);
    expect(showNoTenant({ ...base, tenantsFailed: true })).toBe(true);
  });
  it('never with a tenant picked, or with multitenancy off', () => {
    expect(showNoTenant({ ...base, tenant: 'acme', tenants: [] })).toBe(false);
    expect(showNoTenant({ ...base, multitenancy: false, tenants: [] })).toBe(false);
    expect(showNoTenant({ ...base, multitenancy: undefined })).toBe(false);
  });
});
