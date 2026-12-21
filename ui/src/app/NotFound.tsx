import { Link, isRouteErrorResponse, useRouteError } from 'react-router';

import { CompassIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState, ErrorState } from '../components/states';
import { HOME } from './features';

export function NotFound() {
  return (
    <Page title="Not found">
      <EmptyState
        icon={<CompassIcon size={22} />}
        title="There is no view here"
        action={
          <Link to={HOME} className="text-sm font-medium text-accent hover:underline">
            Back to the Atlas
          </Link>
        }
      >
        The address may be from a later version of Exograph.
      </EmptyState>
    </Page>
  );
}

/** What a view that failed to render shows instead of a blank page. */
export function RouteError() {
  const error = useRouteError();
  const message = isRouteErrorResponse(error)
    ? `${String(error.status)} ${error.statusText}`
    : error instanceof Error
      ? error.message
      : String(error);
  return (
    <div className="mx-auto max-w-xl px-6 py-16">
      <ErrorState
        error={new Error(`This view failed: ${message}`)}
        onRetry={() => {
          window.location.reload();
        }}
      />
    </div>
  );
}
