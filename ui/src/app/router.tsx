import { Navigate, createBrowserRouter, type RouteObject } from 'react-router';

import { FEATURES, HOME } from './features';
import { NotFound, RouteError } from './NotFound';
import { Root } from './Root';

/** The routes: `/` goes to the Atlas, each view owns its path and everything below it. */
export const ROUTES: RouteObject[] = [
  {
    path: '/',
    element: <Root />,
    errorElement: <RouteError />,
    children: [
      { index: true, element: <Navigate to={HOME} replace /> },
      ...FEATURES.map<RouteObject>((feature) => ({
        // By its id the frame knows which view the router opened (useViewHref.ts).
        id: feature.id,
        path: `${feature.path.slice(1)}/*`,
        Component: feature.page,
        errorElement: <RouteError />,
      })),
      { path: '*', element: <NotFound /> },
    ],
  },
];

export function makeRouter() {
  return createBrowserRouter(ROUTES);
}
