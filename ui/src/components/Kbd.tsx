import type { ReactNode } from 'react';

/** A key, as the person presses it. */
export function Kbd({ children }: { children: ReactNode }) {
  return (
    <kbd className="inline-flex h-5 min-w-5 items-center justify-center rounded border border-line bg-surface-2 px-1 font-sans text-[11px] font-medium text-fg-muted shadow-[0_1px_0_var(--line-strong)]">
      {children}
    </kbd>
  );
}
