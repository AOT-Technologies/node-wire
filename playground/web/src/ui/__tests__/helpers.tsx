// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Test helpers: a minimal memory router for components that render TanStack <Link>.
import type { ReactNode } from 'react';
import { cleanup, render } from '@testing-library/react';
import { afterEach } from 'vitest';
import { createMemoryHistory, createRootRoute, createRouter, RouterProvider } from '@tanstack/react-router';

// vitest globals are off, so RTL's auto-cleanup is not registered: every test file imports this module.
afterEach(cleanup);

/** Renders `ui` as the root route's component inside a memory router at `/`. Await a find* query after. */
export function renderWithRouter(ui: ReactNode) {
  const rootRoute = createRootRoute({ component: () => <>{ui}</> });
  const router = createRouter({ routeTree: rootRoute, history: createMemoryHistory({ initialEntries: ['/'] }) });
  return render(<RouterProvider router={router as never} />);
}
