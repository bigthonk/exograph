import type { ReactNode } from 'react';

/** A key, as the person presses it. */
export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="inline-flex min-h-5 min-w-5 items-center justify-center rounded-sm border border-line-control bg-surface px-1 font-sans text-xs text-fg-muted">
      {children}
    </kbd>
  );
}
