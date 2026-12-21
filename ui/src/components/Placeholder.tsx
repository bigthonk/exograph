import type { ReactNode } from 'react';

import { EmptyState } from './states';

/** Where a view that is not built yet will be: what it will show, in one sentence. */
export function Placeholder({
  icon,
  title,
  children,
  action,
}: {
  icon: ReactNode;
  title: string;
  children: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="rounded-lg border border-dashed border-line-control bg-surface">
      <EmptyState icon={icon} title={title} action={action}>
        {children}
      </EmptyState>
    </div>
  );
}
