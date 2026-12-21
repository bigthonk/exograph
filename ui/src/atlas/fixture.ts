// Invented atlas data, shaped as GET /api/graph answers it. The atlas draws from it
// until the server route is on main (it says so on screen), the tests use it, and the
// performance script uses it to draw 1,000+ notes. It names only the vaults it is
// given, which are the vaults the session reads: never a vault outside reach.

import { ApiError } from '../api/client';
import { asOfDay } from './day';
import { hashString, seeded } from './hash';
import type { GraphSource } from './data';
import type { Graph, GraphEdge, GraphNote, GraphQuery, GraphVault } from './types';

const FOLDERS = [
  'decisions',
  'services',
  'incidents',
  'runbooks',
  'projects',
  'people',
  'glossary',
  'research',
];
const WORDS = [
  'refund',
  'window',
  'payments',
  'ledger',
  'retry',
  'budget',
  'onboarding',
  'search',
  'index',
  'cache',
  'billing',
  'gateway',
  'pricing',
  'rollout',
  'audit',
  'schema',
  'webhook',
  'quota',
  'latency',
  'checkout',
  'invoice',
  'fraud',
  'session',
  'tokens',
  'export',
  'sync',
  'review',
  'release',
  'storage',
  'alerts',
];
const CATEGORIES = ['decision', 'fact', 'note', 'risk', 'todo', 'question', 'supersedes'];
const RELATIONS = ['depends_on', 'owned_by', 'part_of', 'relates_to', 'blocks', 'implements'];
const REPOS = ['example.test/acme/payments', 'example.test/acme/ledger', 'example.test/acme/web'];

/** A note as the fixture keeps it: the answer's fields, and when its lines begin. */
interface FixtureNote extends GraphNote {
  /** Index into the world's ticks of its first line. */
  born: number;
}

export interface FixtureWorld {
  ticks: string[];
  vaults: Array<{
    id: string;
    notes: FixtureNote[];
    sources: Array<{ path: string; title: string; born: number }>;
  }>;
  reefs: string[];
  edges: GraphEdge[];
}

function titleCase(words: string[]): string {
  const text = words.join(' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function pick<T>(random: () => number, items: readonly T[]): T {
  return items[Math.floor(random() * items.length)] as T;
}

/** Days from 2025-01-06, a Monday, one tick every `step` days. */
function makeTicks(count: number, random: () => number): string[] {
  const ticks: string[] = [];
  let day = Date.UTC(2025, 0, 6);
  for (let i = 0; i < count; i++) {
    ticks.push(new Date(day).toISOString().slice(0, 10));
    day += (3 + Math.floor(random() * 12)) * 86_400_000;
  }
  return ticks;
}

/**
 * Builds a world of about `notes` notes over `vaultIds`. The same arguments always give
 * the same world.
 */
export function makeFixtureWorld(vaultIds: readonly string[], notes = 1200): FixtureWorld {
  const root = seeded(hashString(`exograph-atlas:${vaultIds.join(',')}:${notes}`));
  const ticks = makeTicks(48, root);
  // Larger vaults first in the weights, so the map has a mix of big and small islands.
  const weights = vaultIds.map((id) => 0.4 + seeded(hashString(id))() * 1.6);
  const total = weights.reduce((a, b) => a + b, 0) || 1;
  const vaults: FixtureWorld['vaults'] = vaultIds.map((id, v) => {
    const random = seeded(hashString(`vault:${id}`));
    const count = Math.max(3, Math.round((notes * (weights[v] ?? 1)) / total));
    const folderCount = 2 + Math.floor(random() * 5);
    const folders = FOLDERS.slice(0, folderCount);
    const used = new Set<string>();
    const list: FixtureNote[] = [];
    for (let i = 0; i < count; i++) {
      const folder = random() < 0.08 ? '' : pick(random, folders);
      let words = [pick(random, WORDS), pick(random, WORDS)];
      let slug = words.join('-');
      for (let n = 2; used.has(`${folder}/${slug}`); n++) {
        words = [...words.slice(0, 2), String(n)];
        slug = words.join('-');
      }
      used.add(`${folder}/${slug}`);
      const lines = random() < 0.06 ? 0 : 1 + Math.floor(random() ** 2 * 38);
      const stated = Math.round(lines * random());
      const inferred = Math.round((lines - stated) * random());
      const hunch = Math.round((lines - stated - inferred) * random());
      const human = Math.round(lines * random());
      const anchored = lines > 0 && random() < 0.3;
      const categories = lines === 0 ? [] : [pick(random, CATEGORIES), pick(random, CATEGORIES)];
      list.push({
        vault: id,
        path: folder ? `${folder}/${slug}.md` : `${slug}.md`,
        title: titleCase(words),
        lines,
        valid_lines: lines,
        cites: lines > 0 && random() < 0.4,
        anchored,
        prov: { stated, inferred, hunch, none: lines - stated - inferred - hunch },
        kinds: { human, ai: lines - human },
        categories: [...new Set(categories)].sort(),
        drifted: anchored && random() < 0.25 ? 1 + Math.floor(random() * 2) : 0,
        superseded: lines > 2 && random() < 0.15 ? 1 : 0,
        born: Math.floor(random() ** 1.5 * (ticks.length - 1)),
      });
    }
    list.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
    const sources = Array.from({ length: 3 + Math.floor(random() * 6) }, (_, i) => {
      const born = Math.floor((i / 8) * (ticks.length - 1));
      return {
        path: `sources/${ticks[born] ?? '2025-01-06'}-${pick(random, WORDS)}-sync.md`,
        title: `${titleCase([pick(random, WORDS)])} sync ${ticks[born] ?? ''}`.trim(),
        born,
      };
    });
    return { id, notes: list, sources };
  });

  const edges: GraphEdge[] = [];
  const reefs = new Set<string>();
  for (const vault of vaults) {
    const random = seeded(hashString(`edges:${vault.id}`));
    for (const note of vault.notes) {
      if (note.lines === 0) continue;
      const relationCount = Math.floor(random() * 3);
      for (let r = 0; r < relationCount; r++) {
        // Mostly within the vault, sometimes across to another readable vault.
        const other = random() < 0.85 ? vault : pick(random, vaults);
        const target = pick(random, other.notes);
        if (target === note) continue;
        edges.push({
          kind: 'relation',
          name: pick(random, RELATIONS),
          from: { vault: vault.id, note: note.path },
          to: { vault: other.id, note: target.path },
        });
      }
      if (note.cites && vault.sources.length > 0) {
        const source = pick(random, vault.sources);
        edges.push({
          kind: 'citation',
          from: { vault: vault.id, note: note.path },
          to: { vault: vault.id, note: source.path },
        });
      }
      if (note.anchored) {
        const repo = pick(random, REPOS);
        reefs.add(repo);
        edges.push({ kind: 'anchor', from: { vault: vault.id, note: note.path }, to: { repo } });
      }
    }
  }
  return { ticks, vaults, reefs: [...reefs].sort(), edges };
}

/** A note as it reads on `day`: its lines that are valid then. */
function noteOn(note: FixtureNote, ticks: string[], day: string | null): GraphNote {
  const { born, ...shown } = note;
  if (day === null) return shown;
  const bornDay = ticks[born] ?? '';
  if (day < bornDay) {
    return {
      ...shown,
      valid_lines: 0,
      prov: { stated: 0, inferred: 0, hunch: 0, none: 0 },
      kinds: { human: 0, ai: 0 },
      categories: [],
      // No line is valid yet, so none cites, anchors, drifts or is replaced (spec 8.1).
      cites: false,
      anchored: false,
      drifted: 0,
      superseded: 0,
    };
  }
  // Lines accrue from the note's first day to the last tick.
  const last = ticks[ticks.length - 1] ?? day;
  const span = Math.max(1, Date.parse(last) - Date.parse(bornDay));
  const share = Math.min(1, 0.35 + (0.65 * (Date.parse(day) - Date.parse(bornDay))) / span);
  const scale = (n: number) => Math.round(n * share);
  const valid = scale(note.lines);
  return {
    ...shown,
    valid_lines: valid,
    prov: {
      stated: scale(note.prov.stated),
      inferred: scale(note.prov.inferred),
      hunch: scale(note.prov.hunch),
      none: scale(note.prov.none),
    },
    kinds: { human: scale(note.kinds.human), ai: scale(note.kinds.ai) },
  };
}

export interface FixtureOptions {
  /** Notes to a page, so paging is exercised. */
  pageSize?: number;
  /** Milliseconds each answer waits, as a network would. */
  delayMs?: number;
}

/** Answers a graph query from `world`, as the server would. */
export function answerFromWorld(
  world: FixtureWorld,
  query: GraphQuery,
  options: FixtureOptions = {},
): Graph {
  const pageSize = options.pageSize ?? 500;
  let day: string | null = null;
  let resolved: Graph['resolved'];
  if (query.as_of !== undefined) {
    day = asOfDay(query.as_of);
    if (day === null) {
      throw new ApiError(
        400,
        'invalid_argument',
        `as_of must be a day (YYYY-MM-DD) or an RFC 3339 time, not "${query.as_of}".`,
        undefined,
        'as_of',
      );
    }
    resolved = { input: query.as_of, date: day };
  }
  const ticks = world.ticks;
  if (query.vault === undefined) {
    if (query.folder !== undefined || query.cursor !== undefined) {
      throw new ApiError(
        400,
        'invalid_argument',
        'folder and cursor need vault.',
        undefined,
        'vault',
      );
    }
    return {
      vaults: world.vaults.map((v) => ({ id: v.id, notes: v.notes.length })),
      reefs: world.reefs.map((repo) => ({ repo })),
      edges: [],
      ticks,
      ...(resolved ? { resolved } : {}),
      more: false,
    };
  }
  const vault = world.vaults.find((v) => v.id === query.vault);
  if (!vault) {
    throw new ApiError(404, 'not_found', `No vault "${query.vault}".`, undefined, 'vault');
  }
  // A folder is the notes at or below it; "" is the notes at the vault's top.
  const inFolder = vault.notes.filter((n) =>
    query.folder === undefined
      ? true
      : query.folder === ''
        ? !n.path.includes('/')
        : n.path.startsWith(`${query.folder}/`),
  );
  const start = query.cursor === undefined ? 0 : Number.parseInt(query.cursor, 10);
  if (!Number.isFinite(start) || start < 0 || start > inFolder.length) {
    throw new ApiError(410, 'cursor_expired', 'The cursor has expired.', undefined, 'cursor');
  }
  const page = inFolder.slice(start, start + pageSize);
  const shown = new Set(page.map((n) => n.path));
  const folders = new Map<string, GraphNote[]>();
  for (const note of page) {
    const slash = note.path.indexOf('/');
    const top = slash < 0 ? '' : note.path.slice(0, slash);
    const list = folders.get(top) ?? [];
    list.push(noteOn(note, world.ticks, day));
    folders.set(top, list);
  }
  const answerVault: GraphVault = {
    id: vault.id,
    notes: inFolder.length,
    folders: [...folders.entries()]
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([path, notes]) => ({ path, notes })),
  };
  // Sources on the first page; later pages carry an empty list, as the server's do.
  answerVault.sources =
    start === 0
      ? vault.sources
          .filter((s) => day === null || (world.ticks[s.born] ?? '') <= day)
          .map(({ path, title }) => ({ path, title }))
      : [];
  // The first page also names every top folder of the whole vault, whatever `folder`
  // says, with its count, as the server's `folder_index` does.
  if (start === 0) {
    const counts = new Map<string, number>();
    for (const note of vault.notes) {
      const slash = note.path.indexOf('/');
      const top = slash < 0 ? '' : note.path.slice(0, slash);
      counts.set(top, (counts.get(top) ?? 0) + 1);
    }
    answerVault.folder_index = [...counts.entries()]
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([path, notes]) => ({ path, notes }));
  }
  // A citation or an anchor is shown only when the line carrying it is valid on the
  // day; here, when its note has a line then.
  const born = new Map(page.map((n) => [n.path, world.ticks[n.born] ?? '']));
  const bornBy = (path: string) => day === null || (born.get(path) ?? '') <= day;
  const edges = world.edges.filter(
    (e) =>
      e.from.vault === vault.id &&
      shown.has(e.from.note) &&
      (e.kind === 'relation' || bornBy(e.from.note)),
  );
  const end = start + page.length;
  return {
    vaults: [answerVault],
    reefs: world.reefs.map((repo) => ({ repo })),
    edges,
    ticks,
    ...(resolved ? { resolved } : {}),
    more: end < inFolder.length,
    ...(end < inFolder.length ? { cursor: String(end) } : {}),
  };
}

/** Invented data over the given vaults, answered as GET /api/graph would. */
export function sampleSource(
  vaultIds: readonly string[],
  options: FixtureOptions & { notes?: number } = {},
): GraphSource {
  // Built on the first question, so making a source costs nothing.
  let world: FixtureWorld | null = null;
  const delay = options.delayMs ?? 0;
  return {
    graph: (query, call) =>
      new Promise<Graph>((resolve, reject) => {
        const answer = () => {
          if (call?.signal?.aborted) {
            reject(new DOMException('Aborted', 'AbortError'));
            return;
          }
          try {
            world ??= makeFixtureWorld(vaultIds, options.notes ?? 1200);
            resolve(answerFromWorld(world, query, options));
          } catch (error) {
            reject(error instanceof Error ? error : new Error(String(error)));
          }
        };
        if (delay > 0) setTimeout(answer, delay);
        else queueMicrotask(answer);
      }),
  };
}
