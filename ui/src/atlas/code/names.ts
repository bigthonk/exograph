// What a repository is called on the page. Its id is what the server and the address know
// it by; one without a remote has the id `localhost/<its whole path on the disk>`, which
// buries the folder's name and shows the person's own folders to anyone looking on. Such a
// repository is called by the last part of its path, and by more of it where another ends
// the same. Any other id is its own name. The id stays one step away: in the tooltip, and
// under "Full repository name" where the repository is open (RepositoryId.tsx).

import { createContext, useContext, useMemo, useState } from 'react';

import { useRepositories } from './repositories';

const LOCAL = 'localhost/';

export interface RepositoryNames {
  /** The repositories told apart. */
  ids: ReadonlySet<string>;
  /** The name of a repository; no two of `ids` have the same. */
  of: (id: string) => string;
  /** `<id>/<path>`, as an anchor has it, with the repository's name in place of its id. */
  inPlace: (place: string) => string;
}

function isLocal(id: string): boolean {
  return id.startsWith(LOCAL);
}

/** The ends of a local repository's path, shortest first. */
function endsOf(id: string): string[] {
  const parts = id.slice(LOCAL.length).split('/');
  return parts.map((_, i) => parts.slice(parts.length - 1 - i).join('/'));
}

export function repositoryNames(repositories: Iterable<string>): RepositoryNames {
  const known = new Set(repositories);
  // How many local repositories' paths end in each of these.
  const ends = new Map<string, number>();
  for (const id of known) {
    if (!isLocal(id)) continue;
    for (const end of endsOf(id)) ends.set(end, (ends.get(end) ?? 0) + 1);
  }
  const of = (id: string) => {
    if (!isLocal(id)) return id;
    // One that is not listed gives way to those that are, and changes none of their names.
    const own = known.has(id) ? 1 : 0;
    return endsOf(id).find((end) => (ends.get(end) ?? 0) === own && !known.has(end)) ?? id;
  };
  const inPlace = (place: string) => {
    if (!isLocal(place)) return place;
    for (let at = place.length; at > 0; at = place.lastIndexOf('/', at - 1)) {
      const id = place.slice(0, at);
      if (known.has(id)) return of(id) + place.slice(at);
    }
    return place;
  };
  return { ids: known, of, inPlace };
}

/** The names of the repositories the Atlas knows, for what it shows. */
export const RepositoryNamesContext = createContext<RepositoryNames>(repositoryNames([]));

const NONE: readonly string[] = [];

/** Names from the Atlas around it, which also tell apart `more`: those of an answer. */
export function useRepositoryNames(more: readonly string[] = NONE): RepositoryNames {
  const around = useContext(RepositoryNamesContext);
  return useMemo(
    () =>
      more.every((id) => around.ids.has(id)) ? around : repositoryNames([...around.ids, ...more]),
    [around, more],
  );
}

/**
 * Names for the repositories of an answer, on a page that does not list the index's own.
 * The index is asked for the others once there is a local one to tell from them, and not
 * while the answer is `held`: the server failed, or asked for time.
 */
export function useNamesAmongAll(shown: readonly string[], held: boolean): RepositoryNames {
  const [asked, setAsked] = useState(false);
  if (!asked && !held && shown.some(isLocal)) setAsked(true);
  const { list } = useRepositories(asked);
  return useMemo(() => repositoryNames([...list.map((r) => r.id), ...shown]), [list, shown]);
}
