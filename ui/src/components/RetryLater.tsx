// A `429` or a `503` (design spec 9): the server is not refusing the call, it asks for
// time. So the view says so calmly, in the neutral surface rather than the danger one,
// with the server's message and code, and offers Try again once the server's
// `Retry-After` has passed: the button stays in place and keeps its focus, but does
// nothing until then. A thin bar shows the wait; with motion off it steps instead of
// gliding (spec 10). Nothing is retried without the person.
//
// `ServerError` picks this for a 429 or 503 and the shared ErrorState for anything else,
// so a view (inspector, atlas, search) can show any failed call with one component. The
// one 503 it leaves to ErrorState is that of a server that cannot read its config.

import { useId } from 'react';

import { ApiError } from '../api/client';
import { useRetryAfter } from '../api/useRetryAfter';
import { Button } from './Button';
import { StatusIcon } from './icons';
import { ErrorState } from './states';

/** "42 seconds", "1 minute 5 seconds". */
function waitText(seconds: number): string {
  const unit = (n: number, one: string) => `${String(n)} ${one}${n === 1 ? '' : 's'}`;
  if (seconds < 60) return unit(seconds, 'second');
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  return rest === 0
    ? unit(minutes, 'minute')
    : `${unit(minutes, 'minute')} ${unit(rest, 'second')}`;
}

export function RetryLater({ error, onRetry }: { error: ApiError; onRetry: () => void }) {
  const { total, wait } = useRetryAfter(error);
  const id = useId();
  const waiting = wait > 0;
  const title = error.status === 503 ? 'The server is busy' : 'The server asked to slow down';
  return (
    <div>
      <div role="alert" className="rounded-lg border border-line bg-surface-2 p-4 text-md">
        <div className="flex items-start gap-3">
          <StatusIcon className="mt-1 shrink-0 text-fg-muted" />
          <div className="min-w-0 flex-1">
            <p className="font-medium text-fg">{title}</p>
            <p className="mt-1 break-words text-fg-muted">
              {error.message}
              <code className="ml-2 rounded-sm bg-surface px-1 text-mono text-fg-muted">
                {error.code}
              </code>
            </p>
          </div>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-3 ps-8">
          <Button
            variant="secondary"
            aria-disabled={waiting || undefined}
            aria-describedby={waiting ? `${id}-why` : undefined}
            onClick={() => {
              if (!waiting) onRetry();
            }}
            className={
              waiting
                ? 'cursor-not-allowed border-line-control bg-surface-2 text-fg-subtle hover:bg-surface-2'
                : ''
            }
          >
            Try again
          </Button>
          {/* The count changes each second, so it is shown but not read out: while the
              wait lasts, the button's description stays the same. */}
          <p aria-hidden="true" className="text-sm text-fg-muted tabular-nums">
            {waiting
              ? `You can try again in ${waitText(wait)}.`
              : total === undefined
                ? 'Try again in a moment.'
                : 'You can try again now.'}
          </p>
          {waiting ? (
            <span id={`${id}-why`} className="sr-only">
              {`The server asked to wait ${waitText(total ?? wait)} before trying again.`}
            </span>
          ) : null}
        </div>
        {total !== undefined && total > 0 ? (
          <div aria-hidden="true" className="ms-8 mt-3 h-1 overflow-hidden rounded-full bg-line">
            <div
              className="h-full rounded-full bg-fg-subtle motion-safe:transition-[width] motion-safe:duration-1000 motion-safe:ease-linear"
              style={{ width: `${String((wait / total) * 100)}%` }}
            />
          </div>
        ) : null}
      </div>
      {/* Said once, when the wait is over. */}
      <p role="status" className="sr-only">
        {total !== undefined && total > 0 && !waiting ? 'You can try again now.' : ''}
      </p>
    </div>
  );
}

/**
 * Any failed call: the calm wait for a 429 or 503, else the shared error state. A server
 * that cannot read its config answers 503 too, but waiting does not help there.
 */
export function ServerError({ error, onRetry }: { error: ApiError | Error; onRetry?: () => void }) {
  if (
    onRetry &&
    error instanceof ApiError &&
    (error.status === 429 || error.status === 503) &&
    error.configProblem === undefined
  ) {
    return <RetryLater error={error} onRetry={onRetry} />;
  }
  return <ErrorState error={error} {...(onRetry ? { onRetry } : {})} />;
}
