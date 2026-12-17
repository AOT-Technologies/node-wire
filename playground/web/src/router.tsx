// SPDX-FileCopyrightText: 2026 AOT Technologies
// SPDX-License-Identifier: Apache-2.0
// Typed routes under /playground/, code-split per screen, preloaded on hover/focus.
import { createRootRoute, createRoute, createRouter, lazyRouteComponent } from '@tanstack/react-router';
import { AppShell } from './routes/AppShell';

const rootRoute = createRootRoute({ component: AppShell });

const r = <P extends string>(path: P, load: () => Promise<{ default: React.ComponentType<any> }>) =>
  createRoute({ getParentRoute: () => rootRoute, path, component: lazyRouteComponent(load) });

const homeRoute = r('/', () => import('./routes/home/HomePage'));
const connectorsRoute = r('/connectors', () => import('./routes/connectors/ConnectorsPage'));
const buildRoute = r('/connectors/build', () => import('./routes/build/BuildCliPage'));
const buildAiRoute = r('/connectors/build/ai', () => import('./routes/build/BuildAiPage'));
const connectorRoute = r('/connectors/$id', () => import('./routes/connectors/ConnectorDetailPage'));
const tenantsRoute = r('/tenants', () => import('./routes/tenants/TenantsPage'));
const chatRoute = r('/chat', () => import('./routes/chat/ChatPage'));
const chatThreadRoute = r('/chat/$chatId', () => import('./routes/chat/ChatPage'));
const circuitsRoute = r('/circuits', () => import('./routes/circuits/CircuitsPage'));
const editorRoute = r('/circuits/$id', () => import('./routes/circuits/EditorPage'));
const runRoute = r('/circuits/$id/runs/$runId', () => import('./routes/circuits/RunPage'));
const kitRoute = r('/kit', () => import('./kit/KitPage'));
const adminRoute = r('/admin', () => import('./routes/admin/AdminPage'));

const routeTree = rootRoute.addChildren([
  homeRoute, connectorsRoute, buildRoute, buildAiRoute, connectorRoute, tenantsRoute,
  chatRoute, chatThreadRoute, circuitsRoute, editorRoute, runRoute, kitRoute, adminRoute,
]);

export const router = createRouter({
  routeTree,
  basepath: '/playground',
  defaultPreload: 'intent',
  defaultPreloadDelay: 50,
  scrollRestoration: true,
});

declare module '@tanstack/react-router' {
  interface Register { router: typeof router }
}
