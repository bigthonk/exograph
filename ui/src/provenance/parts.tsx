// Small pieces the parts of a line's lineage share: the closed disclosure of technical
// facts, and the look of a link.

import type { ReactNode } from 'react';

/** Ids, versions and trust labels: closed until asked for, after the facts they back. */
export function Technical({ label, children }: { label: string; children: ReactNode }) {
  return (
    <details className="mt-3 text-md">
      <summary className="w-fit cursor-pointer rounded-sm py-1 text-sm text-fg-muted hover:text-fg">
        {label}
      </summary>
      <div className="mt-2">{children}</div>
    </details>
  );
}

export const LINK = 'rounded-sm text-accent underline underline-offset-2 hover:text-accent-hover';
