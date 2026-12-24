// The whole id of a repository that is called by less (names.ts), on request: for the
// keyboard and for touch, which a tooltip does not serve.

import { useRepositoryNames } from './names';

export function RepositoryId({ id }: { id: string }) {
  const names = useRepositoryNames();
  if (names.of(id) === id) return null;
  return (
    <details className="text-sm text-fg-muted">
      <summary className="cursor-pointer">Full repository name</summary>
      <p className="mt-1 font-mono text-mono break-all text-fg">{id}</p>
    </details>
  );
}
