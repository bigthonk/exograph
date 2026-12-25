// The selected note's supersedes and evidence edges (design spec 8.1), which
// GET /api/graph leaves to `links`: `[supersedes]` pointers from `kind: ["relation"]`,
// both ways, and what a selected line's author had read from `kind: ["evidence"]`.
// Pure, so the canvas, the panel and the tests read the same answer. `links` walks only
// readable vaults (contract 7.3); an end in a vault the overview did not list is still
// dropped here, as the graph's own edges are.

import type { CodeLoc, CommitLoc, Link, LinkEnd, NoteLoc } from '../api/generated';
import { replacementsOn } from '../provenance';
import { noteKey, type PlacedNote, type Reef, type ShelfCell } from './layout';
import type { Scene, SceneEdge } from './model';
import type { ShownLine } from './NoteLines';

function isNote(end: LinkEnd): end is NoteLoc {
  return 'note' in end;
}

function isCode(end: LinkEnd): end is CodeLoc {
  return 'path' in end && 'repo' in end;
}

function isCommit(end: LinkEnd): end is CommitLoc {
  return 'commit' in end && !('path' in end);
}

/** A note end placed on the map, or the shelf cell of a source note. */
function placeNote(
  scene: Scene,
  end: NoteLoc,
): { note?: PlacedNote; shelf?: ShelfCell; listed: boolean } {
  if (!scene.world.byId.has(end.vault)) return { listed: false };
  const note = scene.notes.get(noteKey(end.vault, end.note));
  if (note) return { note, listed: true };
  const shelf = scene.vaults.get(end.vault)?.shelf.find((cell) => cell.path === end.note);
  return shelf ? { shelf, listed: true } : { listed: true };
}

/** One step of a note's replacement chain, as the panel lists it. */
export interface Replacement {
  /** `replaces`: a line of this note supersedes `vault/note`; `replaced_by`: the reverse. */
  direction: 'replaces' | 'replaced_by';
  vault: string;
  note: string;
  /** The other note's line, when the pointer names one. */
  lineId: string | undefined;
  /** The other note, when it is drawn. */
  target: PlacedNote | undefined;
}

/**
 * The supersedes edges at a note, from a `links` answer of `kind: ["relation"]`,
 * `direction: "both"`: each runs from the replacing note to the replaced one, and is
 * drawn with its arrow at the replacement (spec 8.1). Both ends must be drawn; a
 * replacement whose other note is not drawn is still listed.
 */
export function supersedesAt(
  scene: Scene,
  key: string,
  links: readonly Link[],
  selectedLine: string | null = null,
): { edges: SceneEdge[]; items: Replacement[] } {
  const edges = new Map<string, SceneEdge>();
  const items = new Map<string, Replacement>();
  for (const link of links) {
    if (link.kind !== 'relation' || link.name !== 'supersedes') continue;
    if (!isNote(link.from) || !isNote(link.to)) continue;
    const fromKey = noteKey(link.from.vault, link.from.note);
    const toKey = noteKey(link.to.vault, link.to.note);
    // A line replacing another of its own note is not an edge between notes.
    if (fromKey === toKey) continue;
    const direction = fromKey === key ? 'replaces' : toKey === key ? 'replaced_by' : null;
    if (direction === null) continue;
    const other = direction === 'replaces' ? link.to : link.from;
    const from = placeNote(scene, link.from);
    const to = placeNote(scene, link.to);
    if (!from.listed || !to.listed) continue;
    const target = direction === 'replaces' ? to.note : from.note;
    const lineId = other.line_id;
    const item = `${direction}\u0000${noteKey(other.vault, other.note)}\u0000${lineId ?? ''}`;
    if (!items.has(item)) {
      items.set(item, { direction, vault: other.vault, note: other.note, lineId, target });
    }
    // Keep both directions in the note summary. Light only this line's steps on the map.
    const here = direction === 'replaces' ? link.from : link.to;
    if (selectedLine && here.line_id !== selectedLine) continue;
    if (from.note && to.note && !edges.has(`${fromKey}\u0000${toKey}`)) {
      edges.set(`${fromKey}\u0000${toKey}`, {
        kind: 'supersedes',
        name: 'supersedes',
        from: from.note,
        toNote: to.note,
      });
    }
  }
  const order = (a: Replacement, b: Replacement) =>
    a.direction !== b.direction
      ? a.direction === 'replaces'
        ? -1
        : 1
      : noteKey(a.vault, a.note) < noteKey(b.vault, b.note)
        ? -1
        : 1;
  return { edges: [...edges.values()], items: [...items.values()].sort(order) };
}

/**
 * Whether a listed replacement of a line in `lines` starts only after `day`, and from when if
 * that is known. The `links` answer has no dates; the line replaced has its own.
 */
export function replacedLaterThan(
  item: Replacement,
  lines: readonly ShownLine[],
  day: string,
  startOf: (loc: NoteLoc) => string | undefined,
): { from: string | undefined } | undefined {
  if (item.direction !== 'replaced_by' || item.lineId === undefined) return undefined;
  const found = lines.flatMap(({ line, raw }) =>
    replacementsOn(line, day, { raw, startOf }).filter(
      ({ loc }) =>
        loc.vault === item.vault && loc.note === item.note && loc.line_id === item.lineId,
    ),
  );
  // It starts on one day. A line that cannot tell it counts it as started, so one that says
  // it comes later is right.
  const later = found.filter(({ started }) => !started);
  return later.length > 0
    ? { from: later.find(({ from }) => from !== undefined)?.from }
    : undefined;
}

/** What stands before a replacement that starts later: the line it replaces still holds. */
export function replacedLaterBy(from: string | undefined): string {
  return `Will be replaced ${from ? `from ${from}` : 'on a later day'} by`;
}

/** What a line's author had read, as the panel lists it. */
export type EvidenceItem =
  | { kind: 'note'; vault: string; note: string; target: PlacedNote | undefined }
  | {
      kind: 'code';
      repo: string;
      path: string;
      commit: string;
      lines: [number, number] | undefined;
    }
  | { kind: 'commit'; repo: string; commit: string };

/**
 * The evidence edges of a selected line, from a `links` answer of
 * `kind: ["evidence"]`, `direction: "out"`: one to each note drawn (or shelved), and one
 * to the reef of each repository read. Notes the overview did not list are left out
 * entirely, so the count of notes read counts readable notes only (spec 8.3).
 */
export function evidenceOf(
  scene: Scene,
  key: string,
  links: readonly Link[],
): { edges: SceneEdge[]; items: EvidenceItem[]; notes: number } {
  const from = scene.notes.get(key);
  const edges = new Map<string, SceneEdge>();
  const items = new Map<string, EvidenceItem>();
  for (const link of links) {
    if (link.kind !== 'evidence' || !isNote(link.from)) continue;
    if (noteKey(link.from.vault, link.from.note) !== key) continue;
    const to = link.to;
    if (isNote(to)) {
      const placed = placeNote(scene, to);
      if (!placed.listed) continue;
      const target = noteKey(to.vault, to.note);
      if (!items.has(`n:${target}`)) {
        items.set(`n:${target}`, {
          kind: 'note',
          vault: to.vault,
          note: to.note,
          target: placed.note,
        });
      }
      if (from && target !== key && !edges.has(target)) {
        if (placed.note) edges.set(target, { kind: 'evidence', from, toNote: placed.note });
        else if (placed.shelf) edges.set(target, { kind: 'evidence', from, toShelf: placed.shelf });
      }
      continue;
    }
    const repo = 'repo' in to ? to.repo : undefined;
    if (repo === undefined) continue;
    if (isCode(to)) {
      const id = `c:${repo}\u0000${to.path}\u0000${to.commit}\u0000${String(to.lines ?? '')}`;
      if (!items.has(id)) {
        items.set(id, {
          kind: 'code',
          repo,
          path: to.path,
          commit: to.commit,
          lines: to.lines,
        });
      }
    } else if (isCommit(to)) {
      const id = `k:${repo}\u0000${to.commit}`;
      if (!items.has(id)) items.set(id, { kind: 'commit', repo, commit: to.commit });
    }
    const reef: Reef | undefined = scene.world.reefByRepo.get(repo);
    if (from && reef && !edges.has(`r:${repo}`))
      edges.set(`r:${repo}`, { kind: 'evidence', from, toReef: reef });
  }
  const list = [...items.values()];
  return {
    edges: [...edges.values()],
    items: list,
    notes: list.filter((i) => i.kind === 'note').length,
  };
}
