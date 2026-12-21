// A `429` or a `503` (design spec 9): the server is not refusing the read, it asks for
// time. So the page says so calmly, in the neutral surface rather than the danger one,
// with the server's message and code, and offers Try again once the server's
// `Retry-After` has passed: the button stays in place and keeps its focus, but does
// nothing until then. A thin bar shows the wait; with motion off it steps instead of
// gliding (spec 10). Nothing is retried without the person.

import { useId } from 'react';

import type { ApiError } from '../api/client';
import { useRetryAfter } from '../api/useRetryAfter';
import { Button } from '../components/Button';
import { StatusIcon } from '../components/icons';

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
    <div className="rounded-lg border border-line bg-surface-2 p-4 text-md">
      <div role="alert" className="flex items-start gap-3">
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
          aria-describedby={`${id}-wait`}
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
        <p id={`${id}-wait`} className="text-sm text-fg-muted">
          {waiting
            ? `The server asked to wait; you can try again in ${waitText(wait)}.`
            : total === undefined
              ? 'Try again in a moment.'
              : 'You can try again now.'}
        </p>
      </div>
      {total !== undefined && total > 0 ? (
        <div aria-hidden="true" className="mt-3 ms-8 h-1 overflow-hidden rounded-full bg-line">
          <div
            className="h-full rounded-full bg-fg-subtle motion-safe:transition-[width] motion-safe:duration-1000 motion-safe:ease-linear"
            style={{ width: `${String((wait / total) * 100)}%` }}
          />
        </div>
      ) : null}
      {/* Said once, when the wait is over; the count itself is not read out each second. */}
      <p role="status" className="sr-only">
        {total !== undefined && total > 0 && !waiting ? 'You can try again now.' : ''}
      </p>
    </div>
  );
}
