// The notes linked to a place in the code: anchors of note lines the caller can read, as
// `links` gives them. The server leaves out every line of a vault the caller cannot
// read, so nothing here can count or name one.

import type { CodeLoc, Link, NoteLoc, SymbolInfo } from '../../api/generated';
import type { CodePlace } from './place';

/** An anchor edge with its ends told apart. */
export interface Anchor {
  from: NoteLoc;
  to: CodeLoc;
  link: Link;
}

export function anchorsOf(edges: readonly Link[] | undefined): Anchor[] {
  return (edges ?? []).flatMap((link) =>
    link.kind === 'anchor' && 'note' in link.from && 'path' in link.to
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

/** How many different notes point at the symbol by name. */
export function notesOfSymbol(anchors: readonly Anchor[], symbol: string): number {
  return count(anchors.filter((a) => a.to.symbol === symbol));
}

function count(anchors: readonly Anchor[]): number {
  return new Set(anchors.map((a) => `${a.from.vault}\n${a.from.note}`)).size;
}

export function lineKey(loc: NoteLoc): string {
  return `${loc.vault}\n${loc.note}\n${loc.line_id ?? String(loc.lines?.[0] ?? '')}`;
}

/** One note line that is linked: with its anchor edge, when `links` gave it. */
export interface LinkedLine {
  loc: NoteLoc;
  anchor: Anchor | null;
}

/**
 * The lines linked to a symbol: those whose anchor names it, then those the server says
 * cite its lines (`cited_by` of `read`: an anchor to a line range, or to the whole file).
 */
export function linesOfSymbol(
  anchors: readonly Anchor[],
  symbol: string,
  citedBy: readonly NoteLoc[],
): LinkedLine[] {
  const lines = new Map<string, LinkedLine>();
  const byLine = new Map(anchors.map((a) => [lineKey(a.from), a]));
  for (const anchor of anchors) {
    if (anchor.to.symbol === symbol) lines.set(lineKey(anchor.from), { loc: anchor.from, anchor });
  }
  for (const loc of citedBy) {
    const key = lineKey(loc);
    if (!lines.has(key)) lines.set(key, { loc, anchor: byLine.get(key) ?? null });
  }
  return [...lines.values()];
}

/** The definitions of exactly this name in this file: `name` matches a tail as well. */
export function definitionsOf(
  symbols: readonly SymbolInfo[] | undefined,
  place: CodePlace,
): SymbolInfo[] {
  return (symbols ?? []).filter((s) => s.loc.symbol === place.symbol && s.loc.path === place.path);
}
