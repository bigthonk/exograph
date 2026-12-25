// An invented memory of a payments team, for the example page and the tests. Nobody and
// nothing in it is real.

import type { GraphNote, Loc, NoteLoc } from '../../../api/generated';
import { hashString } from '../../hash';
import { noteKey } from '../../layout';
import { buildScene, buildWorld, type LoadedVault } from '../../model';
import { mapOf } from '../places';
import type { Access, DatedNote, JourneyEdge, JourneyPlace, NotePlace, Suggestion } from '../types';

const ORG = 'org';
const TEAM = 'team/payments';
/** A vault the viewer cannot read. */
export const HIDDEN = 'person/bob';

function graphNote(vault: string, path: string, title: string, lines: number): GraphNote {
  return {
    vault,
    path,
    title,
    lines,
    valid_lines: lines,
    cites: false,
    anchored: false,
    prov: { stated: lines, inferred: 0, hunch: 0, none: 0 },
    kinds: { human: lines, ai: 0 },
    categories: ['decision'],
    drifted: 0,
    superseded: 0,
  };
}

const DAYS = 14;
const titles: ReadonlyArray<readonly [vault: string, path: string, title: string]> = [
  [ORG, 'decisions/retry-budget.md', 'Retry budget'],
  [ORG, 'decisions/queue-limits.md', 'Queue limits'],
  [ORG, 'decisions/release-calendar.md', 'Release calendar'],
  [ORG, 'research/load-test.md', 'Load test, spring'],
  [TEAM, 'projects/checkout-timeouts.md', 'Checkout timeouts'],
  [TEAM, 'projects/refund-emails.md', 'Refund emails'],
  ...Array.from(
    { length: DAYS },
    (_, i) => [TEAM, `log/day-${String(i + 1).padStart(2, '0')}.md`, `Day ${i + 1}`] as const,
  ),
];

const vaults: LoadedVault[] = [ORG, TEAM].map((id) => {
  const folders = new Map<string, GraphNote[]>();
  titles.forEach(([vault, path, title], i) => {
    if (vault !== id) return;
    const folder = path.split('/')[0] ?? '';
    folders.set(folder, [
      ...(folders.get(folder) ?? []),
      graphNote(vault, path, title, 2 + (i % 5) * 3),
    ]);
  });
  return {
    id,
    folders: [...folders].map(([path, notes]) => ({ path, notes })),
    sources: id === ORG ? [{ path: 'sources/incident-review.md', title: 'Incident review' }] : [],
    edges: [],
  };
});

export const scene = buildScene(
  buildWorld(
    vaults.map(({ id }) => ({ id, notes: titles.filter(([vault]) => vault === id).length })),
    ['example.test/shop'],
  ),
  vaults,
);
export const map = mapOf(scene);

/** The checksum of a note when the suggestions were made. */
export function checksum(path: string): string {
  return `sha256:${hashString(path).toString(16).padStart(8, '0').repeat(8)}`;
}

function loc(vault: string, note: string, line_id: string): NoteLoc {
  return { vault, note, line_id, checksum: checksum(note) };
}

function place(vault: string, note: string): NotePlace {
  const title = titles.find(([v, p]) => v === vault && p === note)?.[2] ?? 'Private plan';
  return { vault, note, title };
}

const RETRY = 'decisions/retry-budget.md';
const QUEUE = 'decisions/queue-limits.md';
const LOAD = 'research/load-test.md';
const REVIEW = 'sources/incident-review.md';
const CHECKOUT = 'projects/checkout-timeouts.md';

const older: DatedNote = {
  loc: loc(ORG, RETRY, 'a1b2c3d4e5f6'),
  title: 'Retry budget',
  date: '2025-12-09',
  dateOf: 'written',
  text: 'A client retries a call at most three times.',
};
const newer: DatedNote = {
  loc: loc(TEAM, CHECKOUT, 'f6e5d4c3b2a1'),
  title: 'Checkout timeouts',
  date: '2026-12-02',
  dateOf: 'written',
  text: 'Payments time out when the card service is slow.',
};
const about = {
  from: older,
  to: newer,
  explanation: 'Both notes are about what a client does when a service answers late.',
  uncertainty: {
    level: 'high' as const,
    reason: 'The two share a subject, but no note says that one led to the other.',
  },
};

export function edge(
  from: NotePlace,
  to: JourneyPlace,
  over: Partial<Omit<JourneyEdge, 'from' | 'to'>> = {},
): JourneyEdge {
  const at: Loc = loc(from.vault, from.note, '0a1b2c3d4e5f');
  return {
    kind: 'relation',
    name: 'relates_to',
    from,
    to,
    provenance: 'stated',
    evidence: [{ loc: at, title: from.title, quote: `${from.title} names ${to.title}.` }],
    ...over,
  };
}

const retry = place(ORG, RETRY);
const checkout = place(TEAM, CHECKOUT);
const queue = place(ORG, QUEUE);
const load = place(ORG, LOAD);
const review: NotePlace = { vault: ORG, note: REVIEW, title: 'Incident review' };
const secret: NotePlace = { vault: HIDDEN, note: 'plans/leaving.md', title: 'Private plan' };

/** Every step is a link somebody stated, one of them walked against its direction. */
export const linked: Suggestion = {
  ...about,
  id: 'linked',
  edges: [
    edge(queue, retry, { name: 'depends_on' }),
    edge(queue, review, { kind: 'citation' }),
    edge(checkout, review, { kind: 'citation' }),
  ],
  explanation: 'Both decisions go back to the same incident review.',
  uncertainty: { level: 'low', reason: 'Every step is written down in a note.' },
};

/** One link that is stated, one that is only inferred, then nothing. */
export const mixed: Suggestion = {
  ...about,
  id: 'mixed',
  edges: [
    edge(queue, retry, { name: 'depends_on' }),
    edge(load, queue, { name: 'explains', provenance: 'inferred' }),
  ],
  evidence: [
    { loc: newer.loc, title: 'Checkout timeouts', quote: 'when the card service is slow' },
  ],
};

export const noPath: Suggestion = { ...about, id: 'no-path' };

/** The way between the two goes through a note the viewer cannot read. */
export const throughHidden: Suggestion = {
  ...about,
  id: 'hidden',
  edges: [edge(retry, secret), edge(secret, checkout)],
};

const days = titles.filter(([, path]) => path.startsWith('log/')).map(([v, p]) => place(v, p));
export const long: Suggestion = {
  ...about,
  id: 'long',
  edges: [retry, ...days].map((from, i) => edge(from, days[i] ?? checkout)),
};

export const checksums = new Map<string, string | null>(
  [...titles.map(([vault, path]) => [vault, path] as const), [ORG, REVIEW] as const].map(
    ([vault, path]) => [noteKey(vault, path), checksum(path)],
  ),
);
export const access: Access = { vaults: new Set([ORG, TEAM]), checksums };

/** The same reader after `path` was edited, or with null, closed to them. */
export function accessAfter(vault: string, path: string, now: string | null): Access {
  return { ...access, checksums: new Map([...checksums, [noteKey(vault, path), now]]) };
}

/** `mixed` after the note that carries its stated link was edited. */
export const afterEdit = accessAfter(ORG, QUEUE, checksum('edited'));
