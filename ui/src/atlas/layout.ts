// Where everything sits on the atlas, in world units (CSS pixels at zoom 1). The layout
// is deterministic (design spec 8.1): islands depend only on the readable vaults and
// their note counts, and a note's place only on its vault's island and the paths of the
// notes in its folder, so the same notes keep their places across reloads.

import { hashString, seeded } from './hash';
import type { GraphFolder, GraphNote } from './types';

export type VaultKind = 'org' | 'team' | 'person' | 'agent';

/** A vault's kind, from its id: `team/…`, `person/…`, `agent/…`, else the organisation's. */
export function vaultKind(id: string): VaultKind {
  const head = id.split('/')[0];
  return head === 'team' || head === 'person' || head === 'agent' ? head : 'org';
}

export interface Island {
  id: string;
  kind: VaultKind;
  /** Notes in the vault, from the overview. */
  count: number;
  cx: number;
  cy: number;
  /** The radius the coast stays within. */
  r: number;
  /** The ground the notes sit on: a circle above the shelf. */
  inner: { cx: number; cy: number; r: number };
  /** The coast, a closed polygon. */
  coast: ReadonlyArray<readonly [number, number]>;
}

export interface Reef {
  repo: string;
  x: number;
  y: number;
  r: number;
}

export interface Bounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

export interface WorldLayout {
  islands: Island[];
  byId: ReadonlyMap<string, Island>;
  reefs: Reef[];
  reefByRepo: ReadonlyMap<string, Reef>;
  /** Every island, with its coast. */
  bounds: Bounds;
}

/** Spacing of discs on an island: the sunflower constant (neighbours about 1.8x apart). */
const NOTE_SPACING = 22;
/** Sea between islands. */
const SEA_GAP = 96;

/** The radius of the ground an island's notes sit on. */
export function groundRadius(notes: number): number {
  return NOTE_SPACING * Math.sqrt(Math.max(1, notes)) + 8;
}

/**
 * The radius an island needs for `notes` notes: their ground, a rim for folder names
 * above it and the source shelf below it, inside the coast's narrowest point.
 */
export function islandRadius(notes: number): number {
  return Math.round((groundRadius(notes) + 40) / 0.8);
}

/** A disc's radius at zoom 1: the square root of its lines, clamped to 8–22 (spec 8.1). */
export function discRadius(lines: number): number {
  return Math.min(22, Math.max(8, 3.5 * Math.sqrt(lines)));
}

interface Circle {
  x: number;
  y: number;
  r: number;
}

/**
 * Packs circles, in the order given, each as close to the origin as it fits without
 * overlapping those before it by less than `gap`. Deterministic: candidates are tried
 * at fixed angles around each placed circle.
 */
export function packCircles(radii: readonly number[], gap: number): Circle[] {
  const placed: Circle[] = [];
  const steps = 36;
  for (const r of radii) {
    if (placed.length === 0) {
      placed.push({ x: 0, y: 0, r });
      continue;
    }
    let best: Circle | null = null;
    let bestDistance = Infinity;
    for (const anchor of placed) {
      const d = anchor.r + r + gap;
      for (let s = 0; s < steps; s++) {
        const angle = (s / steps) * Math.PI * 2;
        const x = anchor.x + Math.cos(angle) * d;
        const y = anchor.y + Math.sin(angle) * d;
        // Prefer a wide arrangement over a tall one: screens are wider than tall.
        const distance = Math.hypot(x * 0.8, y * 1.25);
        if (distance >= bestDistance) continue;
        let clear = true;
        for (const other of placed) {
          if (Math.hypot(other.x - x, other.y - y) < other.r + r + gap - 0.01) {
            clear = false;
            break;
          }
        }
        if (clear) {
          best = { x, y, r };
          bestDistance = distance;
        }
      }
    }
    placed.push(best ?? { x: 0, y: 0, r });
  }
  return placed;
}

function coastOf(id: string, cx: number, cy: number, r: number): Array<readonly [number, number]> {
  const random = seeded(hashString(`coast:${id}`));
  const p1 = random() * Math.PI * 2;
  const p2 = random() * Math.PI * 2;
  const p3 = random() * Math.PI * 2;
  const points: Array<readonly [number, number]> = [];
  const n = 72;
  for (let i = 0; i < n; i++) {
    const t = (i / n) * Math.PI * 2;
    const k =
      0.95 +
      0.03 * Math.sin(3 * t + p1) +
      0.015 * Math.sin(5 * t + p2) +
      0.01 * Math.sin(8 * t + p3);
    points.push([cx + Math.cos(t) * r * k, cy + Math.sin(t) * r * k]);
  }
  return points;
}

/** A reef's radius, and the sea each has along the ring and between two rings. */
const REEF_RADIUS = 26;
const REEF_GAP = 96;
/** The least sea between a reef and a coast or another reef. */
const REEF_SEA = 16;

/** Lays out the islands of the readable vaults and the reefs off their coasts. */
export function layoutWorld(
  vaults: ReadonlyArray<{ id: string; notes: number }>,
  repos: readonly string[],
): WorldLayout {
  const order = [...vaults]
    .map((v) => ({ ...v, r: islandRadius(v.notes) }))
    .sort((a, b) => b.r - a.r || (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  const circles = packCircles(
    order.map((v) => v.r),
    SEA_GAP,
  );
  const islands: Island[] = order.map((v, i) => {
    const c = circles[i] ?? { x: 0, y: 0, r: v.r };
    const ground = groundRadius(v.notes);
    return {
      id: v.id,
      kind: vaultKind(v.id),
      count: v.notes,
      cx: c.x,
      cy: c.y,
      r: v.r,
      inner: { cx: c.x, cy: c.y - v.r * 0.06, r: ground },
      coast: coastOf(v.id, c.x, c.y, v.r),
    };
  });
  // In vault-id order: the order the tree lists them and labels give way in.
  islands.sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));

  const bounds: Bounds = islands.length
    ? {
        minX: Math.min(...islands.map((i) => i.cx - i.r)),
        minY: Math.min(...islands.map((i) => i.cy - i.r)),
        maxX: Math.max(...islands.map((i) => i.cx + i.r)),
        maxY: Math.max(...islands.map((i) => i.cy + i.r)),
      }
    : { minX: -200, minY: -150, maxX: 200, maxY: 150 };

  // Reefs ring the archipelago, starting east and going clockwise, in repository order.
  // More than a ring has room for go on in another ring outside it. An ellipse round the
  // bounds still crosses the shoulders of large islands: a reef there goes further out.
  const cx = (bounds.minX + bounds.maxX) / 2;
  const cy = (bounds.minY + bounds.maxY) / 2;
  const rx = (bounds.maxX - bounds.minX) / 2 + 120;
  const ry = (bounds.maxY - bounds.minY) / 2 + 100;
  const sortedRepos = [...repos].sort();
  const reefs: Reef[] = [];
  for (let ring = 0; reefs.length < sortedRepos.length; ring++) {
    const a = rx + ring * REEF_GAP;
    const b = ry + ring * REEF_GAP;
    // At least the shorter way round the ellipse.
    const room = Math.max(8, Math.floor((2 * Math.PI * Math.min(a, b)) / REEF_GAP));
    const here = sortedRepos.slice(reefs.length, reefs.length + room);
    here.forEach((repo, i) => {
      const angle = -Math.PI / 5 + i * ((Math.PI * 2) / Math.max(8, here.length));
      const reef = {
        repo,
        x: cx + Math.cos(angle) * a,
        y: cy + Math.sin(angle) * b,
        r: REEF_RADIUS,
      };
      const near = (x: number, y: number, r: number) =>
        Math.hypot(reef.x - x, reef.y - y) < reef.r + r + REEF_SEA;
      while (islands.some((i) => near(i.cx, i.cy, i.r)) || reefs.some((o) => near(o.x, o.y, o.r))) {
        reef.x += Math.cos(angle) * REEF_SEA;
        reef.y += Math.sin(angle) * REEF_SEA;
      }
      reefs.push(reef);
    });
  }
  for (const reef of reefs) {
    bounds.minX = Math.min(bounds.minX, reef.x - reef.r);
    bounds.maxX = Math.max(bounds.maxX, reef.x + reef.r);
    bounds.minY = Math.min(bounds.minY, reef.y - reef.r);
    bounds.maxY = Math.max(bounds.maxY, reef.y + reef.r + 18);
  }
  return {
    islands,
    byId: new Map(islands.map((i) => [i.id, i])),
    reefs,
    reefByRepo: new Map(reefs.map((r) => [r.repo, r])),
    bounds,
  };
}

/** The key of a note across vaults: the same path in two vaults is two notes. */
export function noteKey(vault: string, path: string): string {
  return `${vault}\u0000${path}`;
}

export interface PlacedNote {
  key: string;
  note: GraphNote;
  /** The top folder, "" for the vault's top. */
  folder: string;
  x: number;
  y: number;
  /** Radius at zoom 1. */
  r: number;
}

/** A top folder: a sector of its island's ground, from angle a0 to a1, clockwise. */
export interface FolderRegion {
  vault: string;
  path: string;
  /** The ground's centre and radius. */
  cx: number;
  cy: number;
  r: number;
  a0: number;
  a1: number;
  /** Where its name sits, on the rim outside the ground. */
  labelX: number;
  labelY: number;
  notes: PlacedNote[];
}

export interface ShelfCell {
  vault: string;
  path: string;
  title: string;
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface VaultLayout {
  vault: string;
  folders: FolderRegion[];
  notes: PlacedNote[];
  shelf: ShelfCell[];
}

const GOLDEN = Math.PI * (3 - Math.sqrt(5));
const TAU = Math.PI * 2;
/** Sectors start at the top of the island and go clockwise. */
const START = -Math.PI / 2;

const byPath = <T extends { path: string }>(a: T, b: T) =>
  a.path < b.path ? -1 : a.path > b.path ? 1 : 0;

/**
 * Places a vault's notes on its island: one sunflower spiral over the ground, cut into
 * a sector per top folder in path order, each with exactly its folder's notes. Spacing
 * is even everywhere, and a note's place depends only on the folders' sizes and the
 * paths. Sources sit on a shelf along the bottom, oldest to newest.
 */
export function layoutVault(
  island: Island,
  folders: readonly GraphFolder[],
  sources: ReadonlyArray<{ path: string; title: string }>,
): VaultLayout {
  const ordered = [...folders].filter((f) => f.notes.length > 0).sort(byPath);
  const total = ordered.reduce((n, f) => n + f.notes.length, 0);
  const { cx, cy } = island.inner;
  // The spiral is sized to the notes loaded, within the ground the count promised.
  const spacing = Math.min(NOTE_SPACING, (island.inner.r - 8) / Math.sqrt(Math.max(1, total)));
  const points = Array.from({ length: total }, (_, i) => {
    const angle = i * GOLDEN;
    const turn = (((angle - START) % TAU) + TAU) % TAU;
    return { turn, radius: spacing * Math.sqrt(i + 0.5) };
  }).sort((a, b) => a.turn - b.turn || a.radius - b.radius);
  const regions: FolderRegion[] = [];
  let at = 0;
  for (const folder of ordered) {
    const slice = points
      .slice(at, at + folder.notes.length)
      .sort((a, b) => a.radius - b.radius || a.turn - b.turn);
    const before = points[at - 1];
    const first = points[at];
    const last = points[at + folder.notes.length - 1];
    const after = points[at + folder.notes.length];
    at += folder.notes.length;
    const a0 = regions.length === 0 ? 0 : ((before?.turn ?? 0) + (first?.turn ?? 0)) / 2;
    const a1 = at >= total ? TAU : ((last?.turn ?? TAU) + (after?.turn ?? TAU)) / 2;
    const notes = [...folder.notes].sort(byPath).map((note, n): PlacedNote => {
      const p = slice[n] ?? { turn: 0, radius: 0 };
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
      notes,
    });
  }

  const sortedSources = [...sources].sort(byPath);
  const shelfWidth = island.r * 1.1;
  const step = sortedSources.length > 1 ? Math.min(22, shelfWidth / (sortedSources.length - 1)) : 0;
  const w = Math.max(4, Math.min(16, step - 4));
  const left = island.cx - (step * (sortedSources.length - 1)) / 2;
  const y = island.cy + island.r * 0.86 - 24;
  const shelf = sortedSources.map((s, i) => ({
    vault: island.id,
    path: s.path,
    title: s.title,
    x: left + i * step - w / 2,
    y,
    w,
    h: 12,
  }));
  return { vault: island.id, folders: regions, notes: regions.flatMap((r) => r.notes), shelf };
}
