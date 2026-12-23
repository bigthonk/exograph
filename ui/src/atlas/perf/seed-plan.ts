// The synthetic roots the Atlas benchmark runs on (issue 423): an invented organisation
// with one person, `ada`, who reads four vaults, written as plain Markdown the way a
// person or `exograph init` would, so the real server indexes it as it indexes anyone's
// root. A root is named by its count of derived notes; the same count always gives the
// same files. Nothing here is real data.
//
// Pure: harness.mjs writes what this plans, and the tests read the plan without a disk.

/** The person the benchmark's pages are signed in as. */
export const PERSON = 'person:ada';
/** The assistant that writes while the pages are open. */
export const AGENT = 'agent:ada-assistant';

export const CONFIG = `schema = 2
organisation = "juniper"

[people.ada]
teams = ["platform", "payments"]

[agents.ada-assistant]
owner = "person:ada"
`;

/** The vaults ada reads and each one's share of the notes, in percent. */
export const VAULTS: ReadonlyArray<readonly [id: string, percent: number]> = [
  ['org', 10],
  ['person/ada', 10],
  ['team/payments', 20],
  ['team/platform', 60],
];
/** The vault the benchmark focuses: the largest. */
export const BIG_VAULT = 'team/platform';
/** The vault the benchmark switches to and back from. */
export const OTHER_VAULT = 'team/payments';

/**
 * Top folders and their share of a vault, in percent: a few large folders and a tail,
 * as a year of notes tends to pile up. "" is the vault's top.
 */
export const FOLDERS: ReadonlyArray<readonly [path: string, percent: number]> = [
  ['decisions', 30],
  ['services', 20],
  ['incidents', 15],
  ['runbooks', 10],
  ['projects', 10],
  ['people', 6],
  ['glossary', 5],
  ['research', 3],
  ['', 1],
];
/** Source notes on each vault's shelf. */
export const SOURCES_PER_VAULT = 12;
/** Observation lines per derived note. */
export const LINES_PER_NOTE = 4;
/** The year of memory: every line is dated from this day, for DAYS days. */
export const FIRST_DAY = '2026-01-01';
export const DAYS = 356;

const CATEGORIES = ['fact', 'decision', 'rule', 'plan'];
const RELATIONS = ['relates_to', 'depends_on', 'part_of'];
const WORDS = [
  'cache',
  'queue',
  'ledger',
  'retry',
  'shard',
  'replica',
  'deploy',
  'budget',
  'alert',
  'quota',
  'schema',
  'gateway',
  'refund',
  'invoice',
  'rollout',
  'webhook',
];

export interface SeedFile {
  vault: string;
  /** The path under the vault, with forward slashes. */
  path: string;
  body: string;
}

/** A small deterministic generator, so every run plans the same root. */
function rng(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 2 ** 32;
  };
}

const pad = (n: number, width = 6) => String(n).padStart(width, '0');

function pick<T>(random: () => number, items: readonly T[]): T {
  return items[Math.floor(random() * items.length)] as T;
}

/** Splits `total` by percentages into whole numbers that sum to `total`. */
export function split(total: number, percents: readonly number[]): number[] {
  const exact = percents.map((p) => (total * p) / 100);
  const counts = exact.map(Math.floor);
  let left = total - counts.reduce((a, b) => a + b, 0);
  // The largest remainders take what flooring left over; ties go to the earlier share.
  const order = exact
    .map((x, i) => ({ i, rest: x - Math.floor(x) }))
    .sort((a, b) => b.rest - a.rest || a.i - b.i);
  for (const { i } of order) {
    if (left <= 0) break;
    counts[i] = (counts[i] ?? 0) + 1;
    left -= 1;
  }
  return counts;
}

/** How many derived notes each vault of a root of `notes` notes holds. */
export function vaultCounts(notes: number): Array<{ id: string; notes: number }> {
  const counts = split(
    notes,
    VAULTS.map(([, percent]) => percent),
  );
  return VAULTS.map(([id], i) => ({ id, notes: counts[i] ?? 0 }));
}

/** How many notes each top folder of a vault of `notes` notes holds. */
export function folderCounts(notes: number): Array<{ path: string; notes: number }> {
  const counts = split(
    notes,
    FOLDERS.map(([, percent]) => percent),
  );
  return FOLDERS.map(([path], i) => ({ path, notes: counts[i] ?? 0 }));
}

/** The day `offset` days after FIRST_DAY, as YYYY-MM-DD. */
export function dayAt(offset: number): string {
  const first = Date.parse(`${FIRST_DAY}T00:00:00Z`);
  return new Date(first + offset * 86_400_000).toISOString().slice(0, 10);
}

function label(vault: string): string {
  const name = vault.split('/').pop() ?? vault;
  return name.charAt(0).toUpperCase() + name.slice(1);
}

/** The title of note `i` of a vault: unique in the vault, so `[[title]]` names one note. */
export function noteTitle(vault: string, i: number): string {
  return `${label(vault)} note ${pad(i)}`;
}

function sourceTitle(vault: string, s: number): string {
  return `${label(vault)} review ${pad(s, 2)}`;
}

/** The path of note `i` of a vault whose `n`-th note of `folder` it is. */
function notePath(folder: string, i: number): string {
  return folder === '' ? `note-${pad(i)}.md` : `${folder}/note-${pad(i)}.md`;
}

function noteBody(title: string, observations: string[], relations: string[]): string {
  const rel = relations.length ? `\n## Relations\n\n${relations.join('\n')}\n` : '';
  return `---\ntitle: ${title}\ntype: note\n---\n# ${title}\n\n## Observations\n\n${observations.join('\n')}\n${rel}`;
}

function sourceBody(title: string, text: string): string {
  return `---\ntitle: ${title}\ntype: source\n---\n# ${title}\n\n${text}\n`;
}

/** The derived notes of one vault, in the order they were written over the year. */
export function* vaultFiles(vault: string, notes: number, seed: number): Generator<SeedFile> {
  for (let s = 0; s < SOURCES_PER_VAULT; s++) {
    yield {
      vault,
      path: `sources/review-${pad(s, 2)}.md`,
      body: sourceBody(sourceTitle(vault, s), `Minutes of ${label(vault)} review ${s}.`),
    };
  }
  const random = rng(seed);
  // Folders fill at their share all year: note i goes to the folder furthest behind.
  const shares = folderCounts(notes);
  const filled = shares.map(() => 0);
  for (let i = 0; i < notes; i++) {
    let at = 0;
    let behind = -Infinity;
    shares.forEach((share, f) => {
      if ((filled[f] ?? 0) >= share.notes) return;
      const lag = (share.notes * (i + 1)) / notes - (filled[f] ?? 0);
      if (lag > behind) {
        behind = lag;
        at = f;
      }
    });
    filled[at] = (filled[at] ?? 0) + 1;
    const folder = shares[at]?.path ?? '';
    const written = Math.floor((i * DAYS) / Math.max(1, notes));
    const observations: string[] = [];
    for (let l = 0; l < LINES_PER_NOTE; l++) {
      const word = pick(random, WORDS);
      const category = CATEGORIES[(i + l) % CATEGORIES.length] ?? 'fact';
      const day = dayAt(Math.min(DAYS - 1, written + l * 3));
      const source = sourceTitle(vault, Math.floor(random() * SOURCES_PER_VAULT));
      observations.push(
        `- [${category}] The ${word} of ${label(vault)} item ${i} holds rule ${l} #stated src:[[${source}]] (${day})`,
      );
    }
    // Up to two relations, to notes written earlier: a year of notes points backwards.
    const relations: string[] = [];
    for (let r = 0; r < 2 && i > 0; r++) {
      const target = Math.floor(random() * i);
      relations.push(`- ${pick(random, RELATIONS)} [[${noteTitle(vault, target)}]]`);
    }
    yield {
      vault,
      path: notePath(folder, i),
      body: noteBody(noteTitle(vault, i), observations, [...new Set(relations)]),
    };
  }
}

/** Every file of a root of `notes` derived notes, except `exograph.toml` (CONFIG). */
export function* seedFiles(notes: number): Generator<SeedFile> {
  let seed = 423;
  for (const vault of vaultCounts(notes)) {
    yield* vaultFiles(vault.id, vault.notes, seed);
    seed += 1;
  }
}

/** What a root of `notes` notes holds, without planning its files. */
export function seedSize(notes: number) {
  const vaults = vaultCounts(notes);
  return {
    notes,
    lines: notes * LINES_PER_NOTE,
    sources: vaults.length * SOURCES_PER_VAULT,
    vaults,
    bigVault: {
      id: BIG_VAULT,
      notes: vaults.find((v) => v.id === BIG_VAULT)?.notes ?? 0,
      folders: folderCounts(vaults.find((v) => v.id === BIG_VAULT)?.notes ?? 0),
    },
  };
}

/**
 * The `note_append` arguments of a write the benchmark's assistant makes: a new note
 * `<folder>/<tag>-write-<k>.md` of `vault` with one line, stated and sourced as the
 * seeded lines are. `bench-…` sorts before the seeded `note-…` of its folder, and
 * `zz-…` after them.
 */
export function newNoteArgs(
  vault: string,
  k: number,
  options: { tag?: string; folder?: string } = {},
) {
  const { tag = 'bench', folder = 'decisions' } = options;
  return {
    vault,
    note: `${folder}/${tag}-write-${pad(k, 4)}.md`,
    title: `${label(vault)} ${tag} write ${pad(k, 4)}`,
    observations: [
      {
        category: 'decision',
        text: `The ${tag} write ${String(k)} of ${label(vault)} is recorded`,
        provenance: 'stated',
        sources: [{ title: sourceTitle(vault, k % SOURCES_PER_VAULT) }],
      },
    ],
  };
}

/** The path of the first note of a vault's folder, in path order: note ids ascend. */
export function firstNoteOf(vault: string, notes: number, folder: string): string | null {
  for (const file of vaultFiles(vault, notes, 0)) {
    if (file.path.startsWith('sources/')) continue;
    const top = file.path.includes('/') ? (file.path.split('/')[0] ?? '') : '';
    if (top === folder) return file.path;
  }
  return null;
}

/** The title of the seeded note at `path` of a vault (`…/note-<i>.md`). */
export function titleOfPath(vault: string, path: string): string {
  const i = /note-(\d+)\.md$/.exec(path)?.[1];
  if (i === undefined) throw new Error(`${path} is not a seeded note`);
  return noteTitle(vault, Number(i));
}
