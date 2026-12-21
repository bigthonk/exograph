// Empty, loading and error states: every view uses these, so they look and read alike.

import type { ReactNode } from 'react';

import type { ApiError } from '../api/client';
import { Button } from './Button';
import { AlertIcon } from './icons';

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
    <div className="mx-auto flex max-w-md flex-col items-center px-6 py-16 text-center">
      {icon ? (
        <div className="mb-4 grid size-12 place-items-center rounded-2xl border border-line bg-surface text-accent shadow-sm">
          {icon}
        </div>
      ) : null}
      <h2 className="text-[15px] font-semibold tracking-tight text-fg">{title}</h2>
      {children ? (
        <div className="mt-1.5 text-sm leading-relaxed text-fg-muted">{children}</div>
      ) : null}
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
}

/** Placeholder lines while an answer is on its way; announced once to screen readers. */
export function LoadingState({ label = 'Loading', lines = 3 }: { label?: string; lines?: number }) {
  return (
    <div role="status" aria-live="polite" className="space-y-3 p-1">
      <span className="sr-only">{label}…</span>
      {Array.from({ length: lines }, (_, i) => (
        <div
          key={i}
          className="h-4 animate-pulse rounded-md bg-surface-3"
          style={{ width: `${92 - i * 17}%` }}
        />
      ))}
    </div>
  );
}

export function ErrorState({ error, onRetry }: { error: ApiError | Error; onRetry?: () => void }) {
  const code = 'code' in error ? error.code : undefined;
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-xl border border-danger/30 bg-danger-soft p-4 text-sm"
    >
      <AlertIcon className="mt-0.5 shrink-0 text-danger" />
      <div className="min-w-0 flex-1">
        <p className="font-medium text-fg">
          {code === 'network' ? 'The server could not be reached' : 'The server refused this'}
        </p>
        <p className="mt-0.5 break-words text-fg-muted">
          {error.message}
          {code && code !== 'network' ? (
            <code className="ml-2 rounded bg-surface px-1.5 py-0.5 text-xs text-fg-muted">
              {code}
            </code>
          ) : null}
        </p>
      </div>
      {onRetry ? (
        <Button variant="secondary" onClick={onRetry} className="h-8 shrink-0">
          Try again
        </Button>
      ) : null}
    </div>
  );
}
