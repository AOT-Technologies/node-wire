// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Tenant-scoped screens need a header tenant when multitenancy is on.
import type { ReactNode } from 'react';
import { EmptyState, LinkButton } from '../../ui';
import { useEffectiveTenant, useStatus } from '../../lib/queries';

export function NoTenant({ children }: { children: ReactNode }) {
  const status = useStatus().data;
  const tenant = useEffectiveTenant();
  if (status && status.multitenancy && !tenant) {
    return (
      <EmptyState icon="users" title="No tenant yet"
        body="Configs, chats and runs belong to a tenant. Create one to get started."
        action={<LinkButton to="/tenants" variant="primary" size="sm">Create a tenant</LinkButton>} />
    );
  }
  return <>{children}</>;
}
