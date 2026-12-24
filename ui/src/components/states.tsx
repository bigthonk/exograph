// Empty, loading and error states (design spec, section 9): every view uses these, so
// they look and read alike.

import type { ReactNode } from 'react';

import { ApiError } from '../api/client';
import { Button } from './Button';
import { AlertIcon } from './icons';

/** A heading, one sentence, and at most one action. */
export function EmptyState({
  icon,
  title,
  children,
  action,
}: {
  icon?: ReactNode;
  title: string;
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="mx-auto flex max-w-md flex-col items-center p-12 text-center">
      {icon ? (
        <div className="mb-4 grid size-12 place-items-center rounded-lg border border-line bg-surface text-accent shadow-sm">
          {icon}
        </div>
      ) : null}
      <h2 className="text-2xl text-fg">{title}</h2>
      {children ? <p className="mt-2 text-md text-fg-muted">{children}</p> : null}
      {action ? <div className="mt-6">{action}</div> : null}
    </div>
  );
}

const BARS = ['w-11/12', 'w-3/4', 'w-7/12', 'w-5/12', 'w-1/4'];

/** Skeleton bars while an answer is on its way, named once for screen readers. They pulse only when motion is allowed. */
export function LoadingState({ label = 'Loading', lines = 3 }: { label?: string; lines?: number }) {
  return (
    <div role="status" className="flex flex-col gap-3 p-1">
      <span className="sr-only">{label}</span>
      {Array.from({ length: lines }, (_, i) => (
        <div
          key={i}
          aria-hidden="true"
          className={`h-4 rounded-sm bg-surface-3 motion-safe:animate-pulse ${BARS[i % BARS.length] ?? ''}`}
        />
      ))}
    </div>
  );
}

/** What a view calls the refusal of a server whose `exograph.toml` is broken. */
export const CONFIG_UNREADABLE = 'The server cannot read its exograph.toml';

/** What to do about it, and where the reason is when the server did not say. */
export function ConfigAdvice({ reason }: { reason: string }) {
  return (
    <>
      {reason === '' ? (
        <>
          The reason is in the server’s log. For <code className="text-mono">exograph ui</code> that
          is the terminal it runs in.{' '}
        </>
      ) : null}
      Once the file is corrected, try again. The server does not need a restart.
    </>
  );
}

function errorTitle(error: ApiError | Error): string {
  if (error instanceof ApiError) {
    if (error.code === 'network') return 'The server could not be reached';
    if (error.configProblem !== undefined) return CONFIG_UNREADABLE;
  }
  return 'The server refused this';
}

/** The server's message, its error code, and Try again when a retry can help. */
export function ErrorState({ error, onRetry }: { error: ApiError | Error; onRetry?: () => void }) {
  const code = 'code' in error ? error.code : undefined;
  const config = error instanceof ApiError ? error.configProblem : undefined;
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-lg border border-danger bg-danger-soft p-4 text-md"
    >
      <AlertIcon className="mt-1 shrink-0 text-danger" />
      <div className="min-w-0 flex-1">
        <p className="font-medium text-fg">{errorTitle(error)}</p>
        <p className="mt-1 break-words text-fg-muted">
          {error.message}
          {code && code !== 'network' ? (
            <code className="ml-2 rounded-sm bg-surface px-1 text-mono text-fg-muted">{code}</code>
          ) : null}
        </p>
        {config !== undefined ? (
          <p className="mt-1 text-fg-muted">
            <ConfigAdvice reason={config} />
          </p>
        ) : null}
      </div>
      {onRetry ? (
        <Button variant="secondary" onClick={onRetry} className="shrink-0">
          Try again
        </Button>
      ) : null}
    </div>
  );
}
