/** Route boundaries are bundle boundaries. Editors/charts/terminal no longer load at login. */
import { createBrowserRouter, redirect } from 'react-router';
import { PublicLayout } from '@/components/layout/PublicLayout';
import { AppLayout } from '@/components/layout/AppLayout';
import { NotFoundPage } from '@/components/layout/Placeholder';
import { RouteErrorBoundary } from '@/components/common/RouteErrorBoundary';

const routeLoading = (
  <div
    className="grid min-h-dvh place-items-center bg-background text-sm text-muted-foreground"
    role="status"
  >
    正在打开工作台
  </div>
);

export const router = createBrowserRouter([
  {
    element: <PublicLayout />,
    hydrateFallbackElement: routeLoading,
    errorElement: <RouteErrorBoundary />,
    children: [
      {
        path: '/login',
        lazy: async () => ({
          Component: (await import('@/pages/auth/Login')).LoginPage,
        }),
      },
      {
        path: '/setup',
        lazy: async () => ({
          Component: (await import('@/pages/auth/Setup')).SetupPage,
        }),
      },
    ],
  },
  {
    path: '/',
    element: <AppLayout />,
    hydrateFallbackElement: routeLoading,
    errorElement: <RouteErrorBoundary />,
    children: [
      {
        index: true,
        element: routeLoading,
        loader: () => redirect('/dashboard'),
      },
      {
        path: 'dashboard',
        lazy: async () => ({
          Component: (await import('@/pages/dashboard/Dashboard')).Dashboard,
        }),
      },
      {
        path: 'monitor',
        lazy: async () => ({
          Component: (await import('@/pages/monitor/NodeMonitor')).NodeMonitor,
        }),
      },
      {
        path: 'nodes',
        lazy: async () => ({
          Component: (await import('@/pages/nodes/NodeList')).NodeList,
        }),
      },
      {
        path: 'scripts',
        lazy: async () => ({
          Component: (await import('@/pages/scripts/ScriptList')).ScriptList,
        }),
      },
      {
        path: 'scripts/marketplace',
        lazy: async () => ({
          Component: (await import('@/pages/scripts/ScriptMarketplace'))
            .ScriptMarketplace,
        }),
      },
      {
        path: 'scripts/:slug',
        lazy: async () => ({
          Component: (await import('@/pages/scripts/ScriptDetail'))
            .ScriptDetail,
        }),
      },
      {
        path: 'scripts/:slug/instances/:id',
        element: routeLoading,
        loader: ({ params }) =>
          redirect(
            `/scripts/${encodeURIComponent(params.slug ?? '')}?tab=instances&instance=${encodeURIComponent(params.id ?? '')}`,
          ),
      },
      {
        path: 'instances',
        lazy: async () => ({
          Component: (await import('@/pages/instances/InstanceList'))
            .InstanceList,
        }),
      },
      {
        path: 'runs',
        lazy: async () => ({
          Component: (await import('@/pages/runs/RunList')).RunList,
        }),
      },
      {
        path: 'runs/:id',
        lazy: async () => ({
          Component: (await import('@/pages/runs/RunList')).RunList,
        }),
      },
      {
        path: 'notifications',
        lazy: async () => ({
          Component: (await import('@/pages/notifications/NotificationHub'))
            .NotificationHub,
        }),
      },
      {
        path: 'notifications/channels/:id',
        lazy: async () => ({
          Component: (await import('@/pages/notifications/NotificationHub'))
            .NotificationHub,
        }),
      },
      {
        path: 'settings',
        element: routeLoading,
        loader: () => redirect('/settings/account'),
      },
      {
        path: 'settings/:tab',
        lazy: async () => ({
          Component: (await import('@/pages/settings/Settings')).Settings,
        }),
      },
    ],
  },
  { path: '*', element: <NotFoundPage /> },
]);
