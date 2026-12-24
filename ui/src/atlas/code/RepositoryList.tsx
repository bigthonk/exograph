// The Atlas's Repositories: every repository of the index by name, beside the vaults,
// whether or not a note points at its code (design spec 8.1). Choosing one shows its
// code. A long list is filtered by name and shown a part at a time.

import { useId, useMemo, useRef, useState } from 'react';
import { flushSync } from 'react-dom';

import { Button } from '../../components/Button';
import { ServerError } from '../../components/RetryLater';
import { LoadingState } from '../../components/states';
import { KindIcon } from './icons';
import { useRepositoryNames } from './names';
import { MAX_REEFS, type Repositories } from './repositories';
import { useRoving } from './useRoving';

/** Repositories listed at first, and by each press of Show more. */
const FIRST = 6;
const MORE = 50;

export const REPOSITORIES_ID = 'atlas-repositories';

export function RepositoryList({
  repositories,
  held,
  open,
  onOpen,
  onFocus,
}: {
  repositories: Repositories;
  /** The server failed or asked for time, so nothing is asked of it until it answers. */
  held: boolean;
  /** The repository whose code is shown. */
  open: string | null;
  onOpen: (id: string) => void;
  /** The repository that has the keyboard's focus, for the map to mark. */
  onFocus: (id: string | null) => void;
}) {
  const { total, asked, error } = repositories;
  const names = useRepositoryNames();
  // In the order of what is read, which is not that of the ids.
  const list = useMemo(() => {
    const named = repositories.list.map((repo) => ({ ...repo, name: names.of(repo.id) }));
    return named.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  }, [repositories.list, names]);
  const loading = repositories.loading || (!asked && !held);
  const [filter, setFilter] = useState('');
  const [limit, setLimit] = useState(FIRST);
  const filterId = useId();
  const box = useRef<HTMLUListElement>(null);
  const wanted = filter.trim().toLowerCase();
  // The id holds the name, and the folders a person may know it by.
  const matching = wanted ? list.filter((r) => r.id.toLowerCase().includes(wanted)) : list;
  // The repository opened last has its row, for the way back, however far down it is.
  const [kept, setKept] = useState(open);
  if (open !== null && open !== kept) setKept(open);
  const shown = matching.filter((r, i) => i < limit || r.id === kept);
  const roving = useRoving(box, shown.length);
  return (
    <section aria-labelledby={REPOSITORIES_ID} className="border-b border-line pb-3">
      <h2
        id={REPOSITORIES_ID}
        tabIndex={-1}
        className="flex items-baseline justify-between px-4 pt-3 pb-1 text-xs text-fg-subtle uppercase"
      >
        Repositories
        {total > 0 ? <span className="tabular-nums">{total.toLocaleString()}</span> : null}
      </h2>
      {loading ? (
        <div className="px-4">
          <LoadingState label="Loading the repositories" lines={2} />
        </div>
      ) : null}
      {!asked && held ? (
        <p className="px-4 py-1 text-sm text-fg-muted">
          The repositories are listed once the server answers.
        </p>
      ) : null}
      {error ? (
        <div className="px-3 py-1">
          <ServerError error={error} onRetry={repositories.reload} />
        </div>
      ) : null}
      {asked && !loading && !error && total === 0 ? (
        <p className="px-4 py-1 text-sm text-fg-muted">
          No repository is configured. Add a <code className="text-mono">[[repo]]</code> table to
          exograph.toml, and its code can be explored here.
        </p>
      ) : null}
      {list.length > FIRST || filter !== '' ? (
        <div className="px-3 pb-1">
          <label htmlFor={filterId} className="sr-only">
            Filter repositories by name
          </label>
          <input
            id={filterId}
            type="search"
            value={filter}
            placeholder="Filter by name"
            onKeyDown={(event) => {
              // Escape empties the field first, and goes up a level only from an empty one.
              if (event.key !== 'Escape' || filter === '') return;
              event.preventDefault();
              setFilter('');
              setLimit(FIRST);
            }}
            onChange={(event) => {
              setFilter(event.target.value);
              setLimit(FIRST);
            }}
            className="h-8 w-full rounded-md border border-line-control bg-surface px-2 text-md text-fg placeholder:text-fg-subtle"
          />
          <p role="status" className="sr-only">
            {wanted ? `${String(matching.length)} of ${String(list.length)} repositories` : ''}
          </p>
        </div>
      ) : null}
      {shown.length > 0 ? (
        <ul
          ref={box}
          role="list"
          aria-labelledby={REPOSITORIES_ID}
          onKeyDown={roving.list.onKeyDown}
          onFocus={(event) => {
            roving.list.onFocus(event);
            const button = event.target.closest<HTMLElement>('[data-repository]');
            onFocus(button?.dataset['repository'] ?? null);
          }}
          onBlur={() => {
            onFocus(null);
          }}
        >
          {shown.map((repo, i) => (
            <li key={repo.id}>
              <button
                type="button"
                {...roving.item(i)}
                data-repository={repo.id}
                aria-current={repo.id === open ? 'true' : undefined}
                title={repo.id}
                onClick={() => {
                  onOpen(repo.id);
                }}
                className={`mx-1 flex min-h-7 w-[calc(100%-8px)] items-start gap-2 rounded-md px-2 py-1 text-left text-md ${
                  repo.id === open
                    ? 'bg-accent-soft text-accent-soft-fg'
                    : 'text-fg hover:bg-surface-2'
                }`}
              >
                <span className="grid h-5 place-items-center">
                  <KindIcon kind="repo" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block break-words">{repo.name}</span>{' '}
                  {!repo.indexed ? (
                    <span className="block text-xs text-fg-muted">not indexed yet</span>
                  ) : repo.failure !== null ? (
                    <span className="block text-xs text-warning">sync failing</span>
                  ) : null}
                </span>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      {wanted && matching.length === 0 ? (
        <p className="px-4 py-1 text-sm text-fg-muted">No repository has that in its name.</p>
      ) : null}
      {matching.length > shown.length ? (
        <Button
          variant="ghost"
          className="mx-2"
          onClick={() => {
            // The focus goes on to the first repository this adds.
            const next = Math.min(limit, matching.length - 1);
            // Now, not in a later frame: that would take it from a field clicked meanwhile.
            flushSync(() => {
              setLimit((n) => n + MORE);
            });
            box.current?.querySelectorAll<HTMLElement>('[data-roving]')[next]?.focus();
          }}
        >
          Show {Math.min(MORE, matching.length - limit)} more of {matching.length}
        </Button>
      ) : null}
      {total > list.length && !loading && !error ? (
        <p className="px-4 py-1 text-sm text-fg-muted">
          The server listed {list.length} of {total} repositories, at its size limit.
        </p>
      ) : null}
      {list.length > MAX_REEFS ? (
        <p className="px-4 py-1 text-sm text-fg-muted">The map has room for only some of these.</p>
      ) : null}
    </section>
  );
}
