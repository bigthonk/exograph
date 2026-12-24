// A place in the indexed code, as the Atlas's address names it (design spec 2 and 8.1):
// /atlas?repo=<id>&path=<directory or file>&symbol=<qualified name>&at=<line>
// A repository alone is its top level. `at` is the line a definition starts on: it only
// tells apart definitions that share a qualified name in one file, so a line that moved
// since still opens the symbol.

import type { CodeLoc } from '../../api/generated';

export interface CodePlace {
  repo: string;
  /** A directory or a file, without a leading or trailing slash; null at the top. */
  path: string | null;
  symbol: string | null;
  at: number | null;
}

/** The code part of the Atlas's address. */
export interface CodeParams {
  repo: string | null;
  path: string | null;
  symbol: string | null;
  at: number | null;
}

/** An address that shows the map: no code. */
export const NO_CODE: CodeParams = { repo: null, path: null, symbol: null, at: null };

/** The code place of an address, dropping parts that mean nothing without the others. */
export function readCodeParams(params: URLSearchParams): CodeParams {
  const repo = params.get('repo') || null;
  if (repo === null) return NO_CODE;
  const path = (params.get('path') ?? '').replace(/^\/+|\/+$/g, '') || null;
  const symbol = path === null ? null : params.get('symbol') || null;
  const at = Number(params.get('at'));
  return {
    repo,
    path,
    symbol,
    at: symbol !== null && Number.isSafeInteger(at) && at > 0 ? at : null,
  };
}

/** Writes the code place into `params`, after whatever is there. */
export function writeCodeParams(params: URLSearchParams, code: CodeParams): void {
  if (code.repo === null) return;
  params.set('repo', code.repo);
  if (code.path === null) return;
  params.set('path', code.path);
  if (code.symbol === null) return;
  params.set('symbol', code.symbol);
  if (code.at !== null) params.set('at', String(code.at));
}

export function placeOf(code: CodeParams): CodePlace | null {
  return code.repo === null ? null : { ...code, repo: code.repo };
}

/** One string for a place, to compare places and to key what belongs to one. */
export function placeKey(place: CodePlace): string {
  return JSON.stringify([place.repo, place.path, place.symbol, place.at]);
}

/** The Atlas's address for a place in the code, for any view that has a code location. */
export function codeHref(place: CodePlace): string {
  const params = new URLSearchParams();
  writeCodeParams(params, place);
  return `/atlas?${params.toString()}`;
}

/** The place of a code location the server gave: its symbol, else its file. */
export function placeOfLoc(loc: Pick<CodeLoc, 'repo' | 'path' | 'symbol'>): CodePlace {
  return { repo: loc.repo, path: loc.path, symbol: loc.symbol ?? null, at: null };
}

/** The place a definition is at: its name and the line it starts on. */
export function placeOfDefinition(loc: CodeLoc): CodePlace {
  return { ...placeOfLoc(loc), at: loc.symbol ? (loc.lines?.[0] ?? null) : null };
}

export function baseName(path: string): string {
  return path.slice(path.lastIndexOf('/') + 1);
}

/** The place one level up, or null when that is the map. */
export function parentOf(place: CodePlace): CodePlace | null {
  const up = { ...place, symbol: null, at: null };
  if (place.symbol !== null) return up;
  if (place.path === null) return null;
  const slash = place.path.lastIndexOf('/');
  return { ...up, path: slash < 0 ? null : place.path.slice(0, slash) };
}

export interface Crumb {
  text: string;
  place: CodePlace;
}

/** Every level from the repository, by its name, to `place`, for the breadcrumb. */
export function crumbsOf(place: CodePlace, repository: string): Crumb[] {
  const crumbs: Crumb[] = [];
  for (let at: CodePlace | null = place; at !== null; at = parentOf(at)) {
    crumbs.unshift({
      text: at.symbol ?? (at.path === null ? repository : baseName(at.path)),
      place: at,
    });
  }
  return crumbs;
}

/**
 * The child of `parent` that leads to `place`, when `place` is under it: the tile to put
 * the focus back on after going up. Null when `place` is not under `parent`.
 */
export function childTowards(parent: CodePlace, place: CodePlace): CodePlace | null {
  const key = placeKey(parent);
  for (let at = place; ;) {
    const up = parentOf(at);
    if (up === null) return null;
    if (placeKey(up) === key) return at;
    at = up;
  }
}
