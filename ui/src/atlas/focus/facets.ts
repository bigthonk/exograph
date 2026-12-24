// Whether a note beside the matches passes the search's facets. The server applied them
// to the matches; a neighbour comes from `links`, which takes none, so the same rules are
// applied here to what `read` says of it. A filter then hides a note whether it matched
// or is only connected.

import type { ObsLine, ReadResult } from '../../api/generated';
import { holdsOn } from '../../provenance';
import { hitMatches } from '../../search/filters';
import type { SearchState } from '../../search/grammar';

/** The segments of a path or a glob, without the empty ones and without `.`. */
function segments(path: string): string[] {
  return path.split('/').filter((s) => s !== '' && s !== '.');
}

/** One segment against a pattern in which only `*` is special. */
function segmentMatches(pattern: string, text: string): boolean {
  const [head = '', ...rest] = pattern.split('*');
  if (rest.length === 0) return pattern === text;
  if (!text.startsWith(head)) return false;
  const tail = rest.pop() ?? '';
  let at = head.length;
  for (const part of rest) {
    const found = text.indexOf(part, at);
    if (found < 0) return false;
    at = found + part.length;
  }
  return text.length - tail.length >= at && text.endsWith(tail);
}

/**
 * The server's `PathGlob` (exo_search, glob.rs): `*` inside a segment, `**` across
 * segments, and a pattern that matches a folder matches everything under it.
 */
export function pathMatches(glob: string, path: string): boolean {
  const pattern = segments(glob).filter((s, i, all) => s !== '**' || all[i - 1] !== '**');
  const settle = (at: Set<number>) => {
    for (let i = 0; i < pattern.length; i++) if (at.has(i) && pattern[i] === '**') at.add(i + 1);
    return at;
  };
  let at = settle(new Set([0]));
  for (const segment of segments(path)) {
    if (at.has(pattern.length)) return true;
    const next = new Set<number>();
    for (const i of at) {
      const part = pattern[i] ?? '';
      if (part === '**') next.add(i);
      else if (segmentMatches(part, segment)) next.add(i + 1);
    }
    if (next.size === 0) return false;
    at = settle(next);
  }
  return at.has(pattern.length);
}

function authorPasses(line: ObsLine, want: SearchState['author']): boolean {
  const { author } = line;
  const people = [...author.chain, author.actor, ...Object.values(author.owners)];
  const named = (kind: string, name: string) =>
    people.includes(name.startsWith(`${kind}:`) ? name : `${kind}:${name}`);
  if (want.id !== undefined && author.id !== want.id) return false;
  if (want.kind !== undefined && author.kind !== want.kind) return false;
  if (want.agent !== undefined && !named('agent', want.agent)) return false;
  if (want.principal !== undefined && !named('person', want.principal)) return false;
  if (want.model !== undefined) {
    const model = author.model ?? '';
    if (
      want.model.endsWith('*') ? !model.startsWith(want.model.slice(0, -1)) : model !== want.model
    )
      return false;
  }
  return true;
}

/** Whether the facets let one line through. */
export function linePasses(line: ObsLine, state: SearchState): boolean {
  if (state.cat.length > 0 && !state.cat.includes(line.category)) return false;
  if (!authorPasses(line, state.author)) return false;
  const date = line.date ?? line.written;
  const day = (when: string) => (/^\d{4}-\d{2}-\d{2}/.test(when) ? when.slice(0, 10) : null);
  const since = day(state.since);
  const until = day(state.until);
  if (since !== null && (date === undefined || date < since)) return false;
  if (until !== null && (date === undefined || date > until)) return false;
  return hitMatches({ loc: line.loc, scope: 'notes', score: 0, line }, state);
}

/** Whether any facet looks at a note's lines, and not only at where the note is. */
export function asksOfLines(state: SearchState): boolean {
  return (
    state.cat.length > 0 ||
    Object.keys(state.author).length > 0 ||
    state.since !== '' ||
    state.until !== '' ||
    state.prov.length > 0 ||
    state.drift ||
    state.defect ||
    state.superseded ||
    state.anchored
  );
}

/** Whether a facet can leave out a connected note, so a count before reading is a limit. */
export function narrows(state: SearchState): boolean {
  return state.vault.length > 0 || state.path !== '' || asksOfLines(state);
}

/** Whether the facets let a note in this place be shown. */
export function placePasses(state: SearchState, vault: string, path: string): boolean {
  // In a vault's name `*` stays inside one segment, and nothing is under a vault.
  const depth = segments(vault).length;
  const inVault = (v: string) => segments(v).length === depth && pathMatches(v, vault);
  if (state.vault.length > 0 && !state.vault.some(inVault)) return false;
  return state.path === '' || pathMatches(state.path, path);
}

/** The lines of a read that hold on the day shown; undated ones do not on a past day. */
export function linesOn(read: ReadResult, day: string | null): ObsLine[] {
  const lines = read.lines ?? [];
  return day === null ? lines : lines.filter((l) => l.valid !== undefined && holdsOn(l, day));
}

/** Whether a note read has a line the facets let through on the day shown. */
export function notePasses(state: SearchState, read: ReadResult, day: string | null): boolean {
  return !asksOfLines(state) || linesOn(read, day).some((line) => linePasses(line, state));
}
