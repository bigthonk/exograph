// An invented harbour project, for the tests and the example. No record here comes from
// a real memory. Two agents, Scout and Relay, work in sessions of their own:
//
// - Scout writes the berth rule (session aaaaaaaaaaaa). Relay is served it, and points at
//   it from the crane plan (session bbbbbbbbbbbb).
// - Relay endorses Scout's tide claim from a source of its own.
// - Relay disputes the old fee, and replaces it a day later.
// - The crane plan now depends on the berth rule. Before the window it did not.

import type { Author, GraphEdge, Link, LinkEnd, NoteLoc, ObsLine } from '../../api/generated';
import type { LiveEvent } from '../../live/types';
import type { ActivityWrite } from '../data';
import type { PlaceRef, SourceTrace, ValueInput } from './types';

export const VAULT = 'team/harbor';
export const HIDDEN = 'person/bo';
export const SINCE = '2026-03-02T00:00:00Z';
export const UNTIL = '2026-03-09T00:00:00Z';
export const S1 = 'aaaaaaaaaaaa';
export const S2 = 'bbbbbbbbbbbb';
export const S3 = 'cccccccccccc';

const CHECKSUM = `sha256:${'0'.repeat(64)}`;

function author(name: string, kind: Author['kind'] = 'ai'): Author {
  const actor = kind === 'human' ? `person:${name}` : `agent:${name}`;
  return {
    id: '00000000',
    kind,
    actor,
    chain: kind === 'human' ? [actor] : ['person:ada', actor],
    owners: {},
    identity_trust: 'local',
    origin: 'record',
  };
}

/** Where a line stands in its note: `read` and `links` both say, and it tells two writings apart. */
export function loc(place: PlaceRef): NoteLoc {
  if (place.line_id === undefined) return { ...place, checksum: CHECKSUM };
  const row = 10 + (Number.parseInt(place.line_id, 16) % 90);
  return { ...place, checksum: CHECKSUM, lines: [row, row] };
}

/** A line and the write that made it. */
export interface Written {
  obs: ObsLine;
  write: ActivityWrite;
}

export function written(
  place: PlaceRef & { line_id: string },
  writeId: string,
  t: string,
  more: Partial<ObsLine> = {},
): Written {
  const by = more.author ?? author(writeId.startsWith(S1) ? 'scout' : 'relay');
  const obs: ObsLine = {
    loc: loc(place),
    category: 'fact',
    provenance: 'stated',
    author: by,
    written: t.slice(0, 10),
    sources: [],
    pointers: [],
    anchors: [],
    write_id: writeId,
    ...more,
  };
  const { vault, note, line_id } = place;
  return {
    obs,
    write: {
      t,
      write_id: writeId,
      author: by,
      vault,
      note,
      lines: [{ line_id, category: obs.category, provenance: obs.provenance, text: '' }],
    },
  };
}

/** The same line by a person at a keyboard: Activity does not list it, so only its day is known. */
export function byPerson({ obs }: Written): ObsLine {
  return { ...obs, author: author('ada', 'human') };
}

export function at(note: string, line_id: string, vault = VAULT): PlaceRef & { line_id: string } {
  return { vault, note, line_id };
}

export function link(kind: Link['kind'], from: PlaceRef, to: PlaceRef, name?: string): Link {
  return { kind, from: loc(from), to: loc(to), depth: 1, ...(name ? { name } : {}) };
}

export function anchor(from: PlaceRef, to: LinkEnd): Link {
  return { kind: 'anchor', from: loc(from), to, depth: 1 };
}

export function source(note: string, cites: string[] = [], complete = true): SourceTrace {
  return { vault: VAULT, note, cites: cites.map((n) => ({ vault: VAULT, note: n })), complete };
}

export function cites(...targets: string[]): Partial<ObsLine> {
  return { sources: targets.map((target) => ({ target, resolved: true })) };
}

export function relation(from: string, to: string, name = 'depends_on', vault = VAULT): GraphEdge {
  return { kind: 'relation', name, from: { vault, note: from }, to: { vault, note: to } };
}

export function call(seq: number, more: Partial<LiveEvent>): LiveEvent {
  return {
    seq,
    t: '2026-03-04T09:00:00.000Z',
    session: S2,
    tool: 'read',
    ok: true,
    ms: 5,
    transport: 'stdio',
    chain: ['person:ada', 'agent:relay'],
    ...more,
  };
}

export function readCall(seq: number, note: string, more: Partial<LiveEvent> = {}): LiveEvent {
  return call(seq, { subject: { kind: 'note', vault: VAULT, note }, ...more });
}

export function searchCall(seq: number, notes: string[], more: Partial<LiveEvent> = {}): LiveEvent {
  const touched = notes.map((note, i) => ({ kind: 'note', vault: VAULT, note, rank: i + 1 }));
  return call(seq, { tool: 'search', touched, counts: { hits: notes.length }, ...more });
}

/** Everything was read, to its end, for the whole window; and nothing was found. */
export function emptyInput(): ValueInput {
  const span = { state: 'read', records: [], since: SINCE, until: UNTIL } as const;
  const snapshot = { state: 'read', records: [], at: UNTIL } as const;
  return {
    window: { since: SINCE, until: UNTIL },
    readable: [VAULT],
    calls: span,
    writes: span,
    lines: snapshot,
    links: snapshot,
    origins: snapshot,
    relations: snapshot,
    baseline: { state: 'read', records: [], at: SINCE, vaults: [VAULT] },
  };
}

/** The records a test or the example gives. Whatever is left out stays read and empty. */
export function inputOf(records: {
  calls?: LiveEvent[];
  lines?: ReadonlyArray<Written | ObsLine>;
  links?: Link[];
  origins?: SourceTrace[];
  relations?: GraphEdge[];
  baseline?: GraphEdge[];
}): ValueInput {
  const base = emptyInput();
  const span = { state: 'read', since: SINCE, until: UNTIL } as const;
  const snapshot = { state: 'read', at: UNTIL } as const;
  const lines = records.lines ?? [];
  // Activity was asked for the window, so it lists the writes made in it.
  const writes = lines
    .flatMap((line) => ('write' in line ? [line.write] : []))
    .filter(({ t }) => t > SINCE && t <= UNTIL);
  return {
    ...base,
    calls: { ...span, records: records.calls ?? [] },
    writes: { ...span, records: writes },
    lines: { ...snapshot, records: lines.map((line) => ('obs' in line ? line.obs : line)) },
    links: { ...snapshot, records: records.links ?? [] },
    origins: { ...snapshot, records: records.origins ?? [] },
    relations: { ...snapshot, records: records.relations ?? [] },
    baseline: {
      state: 'read',
      at: SINCE,
      vaults: [VAULT],
      records: records.baseline ?? [],
    },
  };
}

export const BERTH = at('rules/berths.md', '111111111111');
export const TIDE = at('facts/tides.md', '222222222222');
export const FEE = at('rules/fees.md', '333333333333');
export const PLAN = at('plans/crane.md', '444444444444');
export const ENDORSED = at('facts/tides.md', '555555555555');
export const DISPUTE = at('rules/fees.md', '666666666666');
export const NEW_FEE = at('rules/fees.md', '777777777777');

/** The story at the top of this file, read whole. */
export const HARBOR: ValueInput = inputOf({
  calls: [
    searchCall(1, [BERTH.note, TIDE.note, 'facts/cranes.md']),
    readCall(2, BERTH.note, { t: '2026-03-04T09:01:00.000Z' }),
    readCall(3, TIDE.note, { t: '2026-03-04T09:02:00.000Z' }),
  ],
  lines: [
    written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z', { category: 'rule' }),
    written(TIDE, `${S1}.2`, '2026-02-20T10:05:00Z', cites('Tide table')),
    written(FEE, `${S1}.3`, '2026-02-20T10:10:00Z', { superseded_by: [loc(NEW_FEE)] }),
    written(PLAN, `${S2}.1`, '2026-03-04T09:10:00Z', { category: 'decision' }),
    written(ENDORSED, `${S2}.2`, '2026-03-04T09:20:00Z', {
      category: 'endorsed',
      ...cites('Pilot log'),
    }),
    written(DISPUTE, `${S2}.3`, '2026-03-04T09:30:00Z', { category: 'contradiction' }),
    written(NEW_FEE, `${S2}.4`, '2026-03-05T09:00:00Z', { category: 'supersedes' }),
  ],
  links: [
    link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
    link('evidence', PLAN, { vault: VAULT, note: TIDE.note }),
    link('relation', PLAN, BERTH, 'mentions'),
    link('relation', TIDE, { vault: VAULT, note: 'sources/tide-table.md' }, 'src'),
    link('relation', ENDORSED, TIDE, 'endorses'),
    link('relation', ENDORSED, { vault: VAULT, note: 'sources/pilot-log.md' }, 'src'),
    link('evidence', ENDORSED, { vault: VAULT, note: TIDE.note }),
    link('relation', DISPUTE, FEE, 'contradicts'),
    link('evidence', DISPUTE, { vault: VAULT, note: FEE.note }),
    link('relation', NEW_FEE, FEE, 'supersedes'),
    link('evidence', NEW_FEE, { vault: VAULT, note: FEE.note }),
  ],
  origins: [source('sources/tide-table.md'), source('sources/pilot-log.md')],
  relations: [relation(PLAN.note, BERTH.note)],
});
