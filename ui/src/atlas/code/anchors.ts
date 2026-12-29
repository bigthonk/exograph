// The notes linked to a place in the code: anchors of note lines the caller can read, as
// `links` gives them. The server leaves out every line of a vault the caller cannot
// read, so nothing here can count or name one.

import type { CodeLoc, Drift, Link, NoteLoc, SymbolInfo } from '../../api/generated';
import type { CodePlace } from './place';

/** An anchor edge with its ends told apart. */
export interface Anchor {
  from: NoteLoc;
  to: CodeLoc;
  link: Link;
}

/**
 * The anchor edges among `edges`. With `repo`, only those into that repository: a path and
 * a symbol name can be the same in two, and an anchor into one says nothing of the other.
 */
export function anchorsOf(edges: readonly Link[] | undefined, repo?: string): Anchor[] {
  return (edges ?? []).flatMap((link) =>
    link.kind === 'anchor' &&
    'note' in link.from &&
    'path' in link.to &&
    (repo === undefined || link.to.repo === repo)
      ? [{ from: link.from, to: link.to, link }]
      : [],
  );
}

function under(path: string, at: string): boolean {
  return path === at || path.startsWith(`${at}/`);
}

/** How many different notes point at `path` or below it. */
export function notesUnder(anchors: readonly Anchor[], path: string): number {
  return count(anchors.filter((a) => under(a.to.path, path)));
}

/**
 * Whether the anchor points at the symbol at `loc`, in its repository: by its name, or at
 * lines of it. Lines are compared while the code is as the note saw it; after a drift, the
 * server says where they went (`cited_by` of `read`).
 */
function pointsAt({ to, link }: Anchor, loc: CodeLoc): boolean {
  if (to.repo !== loc.repo || to.path !== loc.path) return false;
  if (to.symbol !== undefined) return to.symbol === loc.symbol;
  if (!to.lines || !loc.lines || link.drift?.drift !== 'none') return false;
  return to.lines[0] <= loc.lines[1] && loc.lines[0] <= to.lines[1];
}

/** How many different notes point at the symbol at `loc`. */
export function notesOfSymbol(anchors: readonly Anchor[], loc: CodeLoc): number {
  return count(anchors.filter((a) => pointsAt(a, loc)));
}

function count(anchors: readonly Anchor[]): number {
  return new Set(anchors.map((a) => `${a.from.vault}\n${a.from.note}`)).size;
}

export function lineKey(loc: NoteLoc): string {
  return `${loc.vault}\n${loc.note}\n${loc.line_id ?? String(loc.lines?.[0] ?? '')}`;
}

/**
 * How the code a line cites in one place compares with the newest indexed version: the one
 * comparison its anchors there agree on, `mixed` when they do not, and undefined when no
 * anchor tells.
 */
export type Compared = Drift | 'mixed' | undefined;

/** What the anchors of one line say together, whatever order `links` gave them in. */
export function comparedBy(anchors: readonly Anchor[]): Compared {
  const said = anchors.map(({ link }) => link.drift);
  const first = said[0];
  const same = said.every((d) => d?.drift === first?.drift && d?.basis === first?.basis);
  return same ? first : 'mixed';
}

/** One note line that is linked: with an anchor edge of it, when `links` gave one. */
export interface LinkedLine {
  loc: NoteLoc;
  /** For the line's words and writer, which every anchor of one line carries alike. */
  anchor: Anchor | null;
  compared: Compared;
}

/** Whether the anchor is to lines that are known not to be those of the symbol at `loc`. */
function elsewhere({ to, link }: Anchor, loc: CodeLoc): boolean {
  if (!to.lines || !loc.lines || link.drift?.drift !== 'none') return false;
  return to.lines[1] < loc.lines[0] || loc.lines[1] < to.lines[0];
}

/**
 * The lines linked to a symbol: those whose anchor points at it, then those the server
 * says cite its lines (`cited_by` of `read`, for the lines that were read: an anchor to a
 * range that moved, or to the whole file). A line that cites the symbol more than once is
 * one row, and all its anchors that can be why it is there count together: one that
 * points at the symbol, and for a line the server lists, also one that may be to its lines.
 */
export function linesOfSymbol(
  anchors: readonly Anchor[],
  loc: CodeLoc,
  citedBy: readonly NoteLoc[],
): LinkedLine[] {
  const here = anchors.filter((a) => a.to.repo === loc.repo && a.to.path === loc.path);
  const cited = new Set(citedBy.map(lineKey));
  // What may be why the server lists a line: not an anchor that names another symbol, and
  // not one to lines that have not moved and are outside this symbol.
  const may = (a: Anchor) =>
    cited.has(lineKey(a.from)) && a.to.symbol === undefined && !elsewhere(a, loc);
  const lines = new Map<string, { loc: NoteLoc; pointing: Anchor | null; group: Anchor[] }>();
  for (const anchor of here) {
    if (pointsAt(anchor, loc) && !lines.has(lineKey(anchor.from))) {
      lines.set(lineKey(anchor.from), { loc: anchor.from, pointing: anchor, group: [] });
    }
  }
  for (const citing of citedBy) {
    if (!lines.has(lineKey(citing))) {
      lines.set(lineKey(citing), { loc: citing, pointing: null, group: [] });
    }
  }
  for (const anchor of here) {
    if (pointsAt(anchor, loc) || may(anchor)) lines.get(lineKey(anchor.from))?.group.push(anchor);
  }
  return [...lines.values()].map(({ loc: from, pointing, group }) => ({
    loc: from,
    anchor: pointing ?? group[0] ?? null,
    compared: comparedBy(group),
  }));
}

/** Whether some anchor outside `lines` does not itself say which symbol it is to. */
export function openAnchors(anchors: readonly Anchor[], lines: readonly LinkedLine[]): boolean {
  const known = new Set(lines.map(({ loc }) => lineKey(loc)));
  return anchors.some(
    ({ from, to, link }) =>
      to.symbol === undefined &&
      (!to.lines || link.drift?.drift !== 'none') &&
      !known.has(lineKey(from)),
  );
}

/** The definitions of exactly this name in this file: `name` matches a tail as well. */
export function definitionsOf(
  symbols: readonly SymbolInfo[] | undefined,
  place: CodePlace,
): SymbolInfo[] {
  return (symbols ?? []).filter((s) => s.loc.symbol === place.symbol && s.loc.path === place.path);
}
