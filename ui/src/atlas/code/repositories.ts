// The repositories of the index, for the Atlas's Repositories list and its map. `status`
// names every configured repository, whether or not any note points at it. What is
// indexed is served to every caller of a root (contract 7.3); vault access is separate,
// so the list neither depends on notes nor tells of them. The same answer counts the notes
// the caller may read, which the Atlas says when none of them is on the map.

import { useMemo } from 'react';

import type { ApiError } from '../../api/client';
import type { RepoStatus, StatusResult } from '../../api/generated';
import { useToolQuery } from '../../api/hooks';

export interface Repository {
  id: string;
  /** At least one of its refs is indexed, so its code can be browsed. */
  indexed: boolean;
  /** Why its last clone, fetch or index pass failed, when one did. */
  failure: string | null;
}

export interface Repositories {
  list: readonly Repository[];
  /** How many the index has in all: more than `list` when the server cut its answer. */
  total: number;
  /** The notes the caller may read, sources among them; undefined until it is known. */
  notes: number | undefined;
  /** What the server counted; undefined until it is known. */
  counts: Counts | undefined;
  /** False until the server may be asked. */
  asked: boolean;
  /** It was asked, and there is no answer yet. */
  loading: boolean;
  error: ApiError | undefined;
  reload: () => void;
  refresh: () => void;
}

/** What tells a memory without a first note from one that holds something already. */
export interface Counts {
  /** No note, no source and no file that it could not read. There may be repositories. */
  noteless: boolean;
  repositories: number;
}

export function countsOf({
  vault,
  totals,
  repos,
}: Pick<StatusResult, 'vault' | 'totals' | 'repos'>): Counts {
  const { unreadable, oversize } = vault.skipped;
  return {
    noteless: vault.notes + unreadable + oversize === 0,
    repositories: Math.max(totals.repos, new Set(repos.map(({ repo }) => repo)).size),
  };
}

/** One entry per repository, in id order; `status` has one per tracked ref. */
export function repositoriesOf(status: Pick<StatusResult, 'repos'>): Repository[] {
  const byId = new Map<string, Repository>();
  for (const entry of status.repos as readonly RepoStatus[]) {
    const known = byId.get(entry.repo);
    const indexed = entry.indexed !== undefined;
    const failure = entry.sync_error?.message ?? null;
    if (known) {
      known.indexed ||= indexed;
      known.failure ??= failure;
    } else byId.set(entry.repo, { id: entry.repo, indexed, failure });
  }
  return [...byId.values()].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
}

const NONE: readonly Repository[] = [];

/**
 * Every configured repository, asked for once `ready`. (`detailed`: without it, `status`
 * leaves out those up to date.)
 */
export function useRepositories(ready: boolean): Repositories {
  const { data, error, reload, refresh } = useToolQuery(
    'status',
    ready ? { verbosity: 'detailed' } : null,
  );
  const list = useMemo(() => (data ? repositoriesOf(data) : NONE), [data]);
  const counts = useMemo(() => (data ? countsOf(data) : undefined), [data]);
  return {
    list,
    counts,
    total: counts?.repositories ?? 0,
    notes: data?.vault.notes,
    asked: ready,
    loading: ready && data === undefined && error === undefined,
    error,
    reload,
    refresh,
  };
}

/** Repositories drawn on the map at most; the list beside it has them all. */
export const MAX_REEFS = 48;

/**
 * The repositories the map draws, once each: those notes anchor to, which their edges
 * need, then the rest of the index in id order, up to `MAX_REEFS`.
 */
export function reefsOf(anchored: readonly string[], list: readonly Repository[]): string[] {
  const drawn = new Set(anchored);
  for (const { id } of list) {
    if (drawn.size >= MAX_REEFS) break;
    drawn.add(id);
  }
  return [...drawn].sort();
}
