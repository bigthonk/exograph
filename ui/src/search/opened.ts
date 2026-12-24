// The code or commit the reader of the Search view has open, as Search's address names it
// (design spec 2), so that Back, a reload and a link open it again:
// repo=<id>&file=<path>&commit=<id>&lines=<first>-<last>&symbol=<name>
// A commit has no file. `in` is the scope of the hit where the rest does not tell it:
// one commit can match by its message and by its diff.

import type { CodeLoc, CommitLoc, Hit, Lines, Scope } from '../api/generated';
import { isCodeLoc, isReadableHit } from './loc';

export interface Opened {
  loc: CodeLoc | CommitLoc;
  scope: Scope;
}

function linesIn(value: string | null): Lines | null {
  const [, first, last] = /^(\d{1,9})-(\d{1,9})$/.exec(value ?? '') ?? [];
  const lines: Lines = [Number(first), Number(last)];
  return lines[0] >= 1 && lines[1] >= lines[0] ? lines : null;
}

/** What an address has open. An address that is not whole has nothing open. */
export function readOpened(params: URLSearchParams): Opened | null {
  const repo = params.get('repo');
  const commit = params.get('commit');
  if (!repo || !commit) return null;
  const path = params.get('file');
  // Without its file it would be the whole commit.
  if (!path && ['file', 'lines', 'symbol'].some((part) => params.has(part))) return null;
  const told = params.get('in');
  const scope = told === 'code' || told === 'commits' || told === 'diffs' ? told : null;
  if (!path) return { loc: { repo, commit }, scope: scope === 'diffs' ? scope : 'commits' };
  const loc: CodeLoc = { repo, path, commit };
  if (params.has('lines')) {
    const lines = linesIn(params.get('lines'));
    if (!lines) return null;
    loc.lines = lines;
  }
  const symbol = params.get('symbol');
  if (symbol) loc.symbol = symbol;
  return { loc, scope: scope ?? 'code' };
}

/** The address of `search`, the parameters of a search, with `opened` open. */
export function withOpened(search: string, opened: Opened | null): string {
  if (!opened) return search;
  const { loc, scope } = opened;
  const params = new URLSearchParams(search);
  params.set('repo', loc.repo);
  if (isCodeLoc(loc)) params.set('file', loc.path);
  params.set('commit', loc.commit);
  if (isCodeLoc(loc)) {
    if (loc.lines) params.set('lines', loc.lines.join('-'));
    if (loc.symbol) params.set('symbol', loc.symbol);
  }
  if (scope !== (isCodeLoc(loc) ? 'code' : 'commits')) params.set('in', scope);
  return params.toString();
}

/** One string for a place in the code or the history, to compare and to key by. */
export function locKey(loc: CodeLoc | CommitLoc): string {
  const code = isCodeLoc(loc) ? [loc.path, loc.lines ?? null, loc.symbol ?? null] : [];
  return JSON.stringify([loc.repo, loc.commit, ...code]);
}

/** Where the hit that was opened is among `hits`, or -1. */
export function indexOfOpened(opened: Opened, hits: readonly Hit[]): number {
  const key = locKey(opened.loc);
  return hits.findIndex(
    (hit) => hit.scope === opened.scope && isReadableHit(hit) && locKey(hit.loc) === key,
  );
}
