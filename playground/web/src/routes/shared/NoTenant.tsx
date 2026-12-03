// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Tenant-scoped screens need a header tenant when multitenancy is on.
import type { ReactNode } from 'react';
import { EmptyState, LinkButton } from '../../ui';
import { useEffectiveTenant, useStatus, useTenants } from '../../lib/queries';
import { useTenant } from '../../lib/tenant';

/**
 * Whether a tenant-scoped screen shows "No tenant yet". Only when there is none to pick: while the
 * header switcher is still picking the first one (a fresh browser) the screen shows its own
 * loading state instead of flashing the empty state and then jumping to the real page. A failed
 * tenants request still shows it (with its link to create one), as before.
 */
export function showNoTenant(s: {
  multitenancy: boolean | undefined; tenant: string | null; tenants: string[] | undefined; tenantsFailed: boolean; drafts: string[];
}): boolean {
  if (!s.multitenancy || s.tenant) return false;
  return s.tenantsFailed || (!!s.tenants && s.tenants.length === 0 && s.drafts.length === 0);
}

export function NoTenant({ children }: { children: ReactNode }) {
  const status = useStatus().data;
  const tenant = useEffectiveTenant();
  const tenants = useTenants(!!status?.multitenancy);
  const drafts = useTenant((s) => s.drafts);
  if (showNoTenant({ multitenancy: status?.multitenancy, tenant, tenants: tenants.data, tenantsFailed: tenants.isError, drafts })) {
    return (
      <EmptyState icon="users" title="No tenant yet"
        body="Configs, chats and runs belong to a tenant. Create one to get started."
        action={<LinkButton to="/tenants" variant="primary" size="sm">Create a tenant</LinkButton>} />
    );
  }
  return <>{children}</>;
}
