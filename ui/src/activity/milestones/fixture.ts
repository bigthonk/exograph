// An invented project, Harbor Works, for the tests and the example. Everybody and everything
// in it is made up. Not exported from index.ts, so none of it reaches the bundle.

import type { Author, Link, NoteLoc, ObsLine, Session } from '../../api/generated';
import type { Feed, Handoff, History, NoteRecord, Options, Topic } from './types';

export const VAULT = 'team/harbor';
export const NOW = new Date('2026-12-25T09:00:00Z');
export const OPTIONS: Options = { readable: [VAULT], now: NOW };

export const SESSION: Pick<Session, 'mode' | 'caller' | 'vaults'> = {
  mode: 'local',
  caller: { actor: 'person:alice', chain: ['person:alice'], identity_trust: 'local' },
  vaults: { read: [VAULT], write: [VAULT] },
};

export function author(name: string): Author {
  const kind = name === 'alice' ? 'human' : 'ai';
  const actor = kind === 'human' ? `person:${name}` : `agent:${name}`;
  return {
    id: '1a2b3c4d',
    kind,
    actor,
    chain: kind === 'human' ? [actor] : ['person:alice', actor],
    owners: kind === 'human' ? {} : { [actor]: 'person:alice' },
    identity_trust: 'local',
    origin: 'record',
  };
}

type Extra = Partial<Omit<ObsLine, 'loc' | 'author'>> & { by?: string };

/** A line the server wrote down on `day`. `typed` makes one that nobody but its text dates. */
export function line(id: string, day: string, extra: Extra = {}): ObsLine {
  const { by = 'alice', ...rest } = extra;
  return {
    loc: { vault: '', note: '', checksum: `sha256:${'0'.repeat(64)}`, line_id: id },
    category: 'fact',
    provenance: 'stated',
    author: author(by),
    written: day,
    date: day,
    valid: { from: day },
    sources: [],
    pointers: [],
    anchors: [],
    write_id: `write-${id}`,
    ...rest,
  };
}

/** The same line as somebody would have typed or copied it into the file. */
export function typed(record: ObsLine): ObsLine {
  const copy = { ...record };
  delete copy.write_id;
  return copy;
}

export function note(path: string, lines: ObsLine[], vault = VAULT): NoteRecord {
  const title = path.replace(/^.*\//, '').replace(/\.md$/, '');
  return {
    vault,
    path,
    title,
    lines: lines.map((l) => ({ ...l, loc: { ...l.loc, vault, note: path } })),
  };
}

export const all = <T>(...records: T[]): Feed<T> => ({ records, complete: true });

const loc = (path: string, id?: string, vault = VAULT) => ({
  vault,
  note: path,
  checksum: `sha256:${'0'.repeat(64)}`,
  ...(id === undefined ? {} : { line_id: id }),
});

/** `[path, line]` to `[path, line]`; a path alone is the whole note. */
export function link(
  from: [string, string?],
  to: [string, string?],
  { name = 'mentions', vault = VAULT } = {},
): Link {
  return {
    kind: 'relation',
    name,
    depth: 1,
    from: loc(...from),
    to: loc(to[0], to[1], vault),
  };
}

export function replacedBy(path: string, id: string): { superseded_by: NoteLoc[] } {
  return { superseded_by: [loc(path, id)] };
}

export function pointer(
  type: 'supersedes' | 'contradicts',
  target: string,
  id: string,
): ObsLine['pointers'][number] {
  return { type, target, line_id: id, resolved: true };
}

export function handoff(
  source: [string, string],
  destination: [string, string],
  at: string,
  extra: Partial<Handoff> = {},
): Handoff {
  return {
    from: 'agent:scout',
    to: 'agent:juno',
    at,
    evidence: 'citation',
    source: { vault: VAULT, note: source[0], line: source[1] },
    destination: { vault: VAULT, note: destination[0], line: destination[1] },
    ...extra,
  };
}

// ---- the example: one project over three years, with a quiet one ----

const COURIER = 'decisions/Courier.md';
const REFUNDS = 'decisions/Refunds.md';
const TIDES = 'research/Tides.md';

export const HARBOR: History = {
  scope: { vault: VAULT, folder: null },
  notes: all(
    note(COURIER, [
      line('c1', '2023-03-06', {
        category: 'decision',
        sources: [{ target: 'Call with Swift', resolved: true }],
        ...replacedBy(COURIER, 'c3'),
      }),
      line('c2', '2025-02-10', {
        by: 'scout',
        category: 'contradiction',
        pointers: [pointer('contradicts', 'Courier', 'c1')],
        ...replacedBy(COURIER, 'c3'),
      }),
      line('c3', '2025-02-12', {
        category: 'supersedes',
        sources: [{ target: 'sources/swift.md', resolved: true }],
        pointers: [pointer('supersedes', 'Courier', 'c1'), pointer('supersedes', 'Courier', 'c2')],
      }),
    ]),
    note(REFUNDS, [
      line('r1', '2025-03-03', { category: 'question' }),
      line('r2', '2026-06-01', { by: 'juno' }),
    ]),
    note(TIDES, [line('t1', '2026-05-20', { by: 'scout' })]),
  ),
  links: all(
    link([REFUNDS, 'r2'], [COURIER, 'c1']),
    link([COURIER, 'c2'], [COURIER, 'c1'], { name: 'contradicts' }),
    link([COURIER, 'c1'], ['sources/swift.md'], { name: 'src' }),
    link([COURIER, 'c3'], ['sources/swift.md'], { name: 'src' }),
  ),
  handoffs: all(handoff([TIDES, 't1'], [REFUNDS, 'r2'], '2026-06-01T15:30:00Z')),
};

export const TOPICS: Topic[] = [
  { id: 'decisions', label: 'decisions', vault: VAULT, notes: [COURIER, REFUNDS] },
  { id: 'research', label: 'research', vault: VAULT, notes: [TIDES] },
];
