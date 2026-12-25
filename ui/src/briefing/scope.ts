// The briefing's part of the address, and what it means by a project:
// /briefing?vault=<id>&folder=<path>&since=<day>&show=<part>
//
// A project is a vault, or one folder of it: the two things `GET /api/graph` can list
// and the Atlas can open. No tool or route knows a project by another name, so the
// briefing claims none. `since` is the first day of the window it reports on; absent, the
// day of the last visit this browser remembers, else yesterday (memory.ts). `show` is the
// optional part that is open (LookBack.tsx), so that Back from the map opens it again.

/** What the briefing reports on. `folder` null means the whole vault. */
export interface Scope {
  vault: string;
  folder: string | null;
}

/** The optional parts under the recap, by their name in the address. */
const PARTS = ['discover', 'review'] as const;
export type Part = (typeof PARTS)[number];

export interface BriefingLocation {
  vault: string | null;
  folder: string | null;
  /** As written in the address: it may be no day at all. */
  since: string | null;
  /** The optional part that is open; null when none is. */
  show: Part | null;
}

export function readBriefingLocation(params: URLSearchParams): BriefingLocation {
  const get = (name: string) => {
    const value = params.get(name);
    return value === null || value === '' ? null : value;
  };
  // A folder is a clean relative path, as the server asks: no slash at either end.
  const folder = get('folder')?.replace(/^\/+|\/+$/g, '') ?? null;
  const show = get('show');
  return {
    vault: get('vault'),
    folder: folder === '' ? null : folder,
    since: get('since'),
    show: PARTS.find((part) => part === show) ?? null,
  };
}

/** The query string of a location, in the order above, without empty parameters. */
export function briefingSearch(location: BriefingLocation): string {
  const params = new URLSearchParams();
  if (location.vault !== null) params.set('vault', location.vault);
  if (location.vault !== null && location.folder !== null) params.set('folder', location.folder);
  if (location.since !== null) params.set('since', location.since);
  if (location.show !== null) params.set('show', location.show);
  const text = params.toString();
  return text ? `?${text}` : '';
}

/** The briefing's address for a project. */
export function briefingHref(
  { vault, folder }: Scope,
  since: string | null = null,
  show: Part | null = null,
): string {
  return `/briefing${briefingSearch({ vault, folder, since, show })}`;
}

/** Whether a note of the scope's vault is in the scope: at or below its folder. */
export function inFolder(notePath: string, folder: string | null): boolean {
  return folder === null || notePath.startsWith(`${folder}/`);
}

/** Whether a note is in the scope. */
export function inScope(scope: Scope, vault: string, notePath: string): boolean {
  return vault === scope.vault && inFolder(notePath, scope.folder);
}

/** The top folder of a note, as the Atlas's `folder` names it: '' at the vault's top. */
export function topFolder(notePath: string): string {
  const slash = notePath.indexOf('/');
  return slash < 0 ? '' : notePath.slice(0, slash);
}

/** A project as words: `team/harbor`, or `team/harbor, folder decisions`. */
export function scopeName(scope: Scope): string {
  return scope.folder === null ? scope.vault : `${scope.vault}, folder ${scope.folder}`;
}

/** One project as one string, for a key of what is remembered about it. */
export function scopeKey(scope: Scope): string {
  return JSON.stringify([scope.vault, scope.folder]);
}

/** A file name without its folders and `.md`, for a note whose title is not known. */
export function noteName(path: string): string {
  return (path.split('/').pop() ?? path).replace(/\.md$/i, '');
}
