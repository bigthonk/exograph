// A layout for the prototype that stays put while the map changes (issue 423). The
// production layout (../../layout.ts) places a vault's notes by rank: one more note, or
// one more page of a listing, gives most notes another place, which is why the
// production map waits for a whole listing before it draws a vault.
//
// Here a note's place depends on its own path and on its folder's capacity:
//
// - An island and each of its folders are sized for a capacity, not a count: the count
//   with a quarter to spare, rounded up to a step of a series that grows by the square
//   root of two. A folder keeps its sector, and an island its radius and its place among
//   the islands, until a count crosses a step.
// - A folder's sector holds one slot per unit of capacity, ordered so that consecutive
//   slots are neighbours on the ground. A note's home slot is a hash of its path. Notes
//   are seated in path order, each on the first free slot from its home on. That is one
//   arrangement per set of notes, so a reload shows the map as it was (design spec 8.1).
// - A listing comes in path order, so each page's notes take free slots and no note
//   already drawn moves. A note written later takes the first free slot from its home
//   on, and the notes that were seated keep their seats (`kept`) until the next full
//   reload, as the design spec says. After that reload the note sits where path order
//   puts it, which can move the few notes seated from its home on.
//
// The folder counts come from the listing's first page (`folder_index`), so every note
// of every later page already has its place when it arrives, and the pages can be drawn
// as they come. Read-only on the production modules: nothing here changes them.

import { hashString } from '../../hash';
import {
  discRadius,
  layoutVault,
  layoutWorld,
  noteKey,
  type FolderRegion,
  type Island,
  type PlacedNote,
  type VaultLayout,
  type WorldLayout,
} from '../../layout';
import type { GraphFolder } from '../../types';

/** A top folder of a whole vault and its count of notes (`folder_index`). */
export interface FolderCount {
  path: string;
  notes: number;
}

/** The production layout's spacing of discs (layout.ts NOTE_SPACING; a test holds them equal). */
export const SPACING = 22;
/** Room to spare, so that a new note usually finds its home slot free. */
const SLACK = 1.25;
const MIN_CAPACITY = 8;
/** Neighbouring discs are about this many spacings apart; a band of slots is one wide. */
const BAND = 1.8;

const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const TAU = Math.PI * 2;
/** Sectors start at the top of the island and go clockwise, as in production. */
const START = -Math.PI / 2;

const byPath = <T extends { path: string }>(a: T, b: T) =>
  a.path < b.path ? -1 : a.path > b.path ? 1 : 0;

/**
 * The slots kept for `notes` notes: at least a quarter more than the count, on a
 * series 8, 11, 16, 23, 32, … so the number changes only when the count crosses a step.
 */
export function capacity(notes: number): number {
  const need = Math.ceil(Math.max(0, notes) * SLACK);
  let step = 0;
  let cap = MIN_CAPACITY;
  while (cap < need) {
    step += 1;
    cap = Math.round(MIN_CAPACITY * 2 ** (step / 2));
  }
  return cap;
}

/**
 * The islands, sized and packed for each vault's capacity: a write moves no island
 * until a vault's count crosses a step. Each island's `count` is that capacity.
 */
export function stableWorld(
  vaults: ReadonlyArray<{ id: string; notes: number }>,
  repos: readonly string[],
): WorldLayout {
  return layoutWorld(
    vaults.map((v) => ({ id: v.id, notes: capacity(v.notes) })),
    repos,
  );
}

/** A note's home among `cap` slots: a hash of its path, the same on every machine. */
export function homeSlot(path: string, cap: number): number {
  return Math.min(cap - 1, Math.floor((hashString(path) / 2 ** 32) * cap));
}

/** The seats a vault's notes took: for each top folder, its capacity and each path's slot. */
export type Seats = ReadonlyMap<string, { cap: number; slots: ReadonlyMap<string, number> }>;

/**
 * The slot of each path among `cap` slots. A path in `kept` keeps its slot. The others
 * are seated in path order, each on the first free slot from its home on, or, when
 * every slot from there on is taken, on the last free slot before it. Without `kept`
 * the answer depends only on the set of paths. Throws when there are more paths than
 * slots.
 */
export function assignSlots(
  paths: readonly string[],
  cap: number,
  kept?: ReadonlyMap<string, number>,
): Map<string, number> {
  if (paths.length > cap) {
    throw new Error(`${String(paths.length)} notes do not fit ${String(cap)} slots`);
  }
  const taken = new Uint8Array(cap);
  const slots = new Map<string, number>();
  const unseated: string[] = [];
  for (const path of paths) {
    const slot = kept?.get(path);
    if (slot === undefined || slot < 0 || slot >= cap || taken[slot] === 1) {
      unseated.push(path);
    } else {
      taken[slot] = 1;
      slots.set(path, slot);
    }
  }
  for (const path of unseated.sort()) {
    const home = homeSlot(path, cap);
    let slot = home;
    while (slot < cap && taken[slot] === 1) slot += 1;
    if (slot === cap) {
      slot = home - 1;
      while (taken[slot] === 1) slot -= 1;
    }
    taken[slot] = 1;
    slots.set(path, slot);
  }
  return slots;
}

/** A vault's layout, and the seats it gave. */
export interface StableVault extends VaultLayout {
  seats: Seats;
}

interface Point {
  /** The angle from the top of the island, clockwise, in [0, 2π). */
  turn: number;
  radius: number;
}

/**
 * Places a vault's loaded notes on its island. `index` names every top folder of the
 * whole vault with its count; a folder it does not name (an older server, or a note
 * written since) counts the notes loaded. Folders that hold nothing yet still get their
 * sector, so the island reads the same before, during and after a listing. Notes seated
 * in `kept` keep their seats while their folder keeps its capacity.
 */
export function stableVault(
  island: Island,
  index: readonly FolderCount[] | null,
  folders: readonly GraphFolder[],
  sources: ReadonlyArray<{ path: string; title: string }>,
  kept?: Seats,
): StableVault {
  const loaded = new Map(folders.map((f) => [f.path, f.notes]));
  const counts = new Map<string, number>();
  for (const f of index ?? []) counts.set(f.path, f.notes);
  for (const [path, notes] of loaded) {
    counts.set(path, Math.max(counts.get(path) ?? 0, notes.length));
  }
  const ordered = [...counts]
    .filter(([, notes]) => notes > 0)
    .map(([path, notes]) => ({ path, cap: capacity(notes) }))
    .sort(byPath);
  const total = ordered.reduce((n, f) => n + f.cap, 0);
  const { cx, cy } = island.inner;
  // The spiral covers every slot, within the ground the vault's capacity promised.
  const spacing = Math.min(SPACING, (island.inner.r - 8) / Math.sqrt(Math.max(1, total)));
  const points: Point[] = Array.from({ length: total }, (_, i) => {
    const angle = i * GOLDEN;
    return { turn: (((angle - START) % TAU) + TAU) % TAU, radius: spacing * Math.sqrt(i + 0.5) };
  }).sort((a, b) => a.turn - b.turn || a.radius - b.radius);
  const band = (p: Point) => Math.floor(p.radius / (spacing * BAND));

  const regions: FolderRegion[] = [];
  const seats = new Map<string, { cap: number; slots: ReadonlyMap<string, number> }>();
  let at = 0;
  for (const folder of ordered) {
    const chunk = points.slice(at, at + folder.cap);
    const previous = points[at - 1];
    const first = points[at];
    const last = points[at + folder.cap - 1];
    const after = points[at + folder.cap];
    at += folder.cap;
    const a0 = regions.length === 0 ? 0 : ((previous?.turn ?? 0) + (first?.turn ?? 0)) / 2;
    const a1 = at >= total ? TAU : ((last?.turn ?? TAU) + (after?.turn ?? TAU)) / 2;
    // Slots run band by band from the centre out, back and forth across the sector, so
    // the slot after a slot is beside it.
    const slots = chunk.sort((a, b) => {
      const ba = band(a);
      const bb = band(b);
      if (ba !== bb) return ba - bb;
      return ba % 2 === 0 ? a.turn - b.turn : b.turn - a.turn;
    });
    const notes = loaded.get(folder.path) ?? [];
    const before = kept?.get(folder.path);
    const assigned = assignSlots(
      notes.map((n) => n.path),
      folder.cap,
      before?.cap === folder.cap ? before.slots : undefined,
    );
    seats.set(folder.path, { cap: folder.cap, slots: assigned });
    const placed = [...notes].sort(byPath).map((note): PlacedNote => {
      const p = slots[assigned.get(note.path) ?? 0] ?? { turn: 0, radius: 0 };
      const angle = START + p.turn;
      return {
        key: noteKey(note.vault, note.path),
        note,
        folder: folder.path,
        x: cx + Math.cos(angle) * p.radius,
        y: cy + Math.sin(angle) * p.radius,
        r: discRadius(note.lines),
      };
    });
    const mid = START + (a0 + a1) / 2;
    const rim = island.inner.r + 18;
    regions.push({
      vault: island.id,
      path: folder.path,
      cx,
      cy,
      r: island.inner.r,
      a0,
      a1,
      labelX: cx + Math.cos(mid) * rim,
      labelY: cy + Math.sin(mid) * rim,
      notes: placed,
    });
  }
  return {
    vault: island.id,
    folders: regions,
    notes: regions.flatMap((r) => r.notes),
    // The shelf is the production one: sources are few and keep their order.
    shelf: layoutVault(island, [], sources).shelf,
    seats,
  };
}
