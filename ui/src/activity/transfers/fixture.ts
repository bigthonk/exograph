// Made-up records in the shapes of the contract, for the tests and for whoever builds on the
// detector. The story is the public Juniper case of eval/handoff: an assistant leaves notes
// about a launch, and another one takes over.

import type { Author, Event, Link, NoteLoc, ObsLine, ReadResult } from '../../api/generated';
import type { LineRef, TransferInput } from './types';

export const VAULT = 'team/juniper';
export const LAUNCH = 'decisions/juniper-launch.md';
export const LOG = 'work/log.md';

const checksum = (text: string) => {
  let hash = 0;
  for (const char of text) hash = (hash * 31 + (char.codePointAt(0) ?? 0)) >>> 0;
  return `sha256:${hash.toString(16).padStart(8, '0').repeat(8)}`;
};

/** An agent working for Alice, or a person, as the server records an author. */
export function author(actor: string, extra: Partial<Author> = {}): Author {
  const agent = actor.startsWith('agent:');
  return {
    id: checksum(actor + JSON.stringify(extra)).slice(7, 15),
    kind: agent ? 'ai' : 'human',
    actor,
    chain: agent ? ['person:alice', actor] : [actor],
    owners: agent ? { [actor]: 'person:alice' } : {},
    identity_trust: 'local',
    origin: 'record',
    ...extra,
  };
}

export interface StoryLine {
  id: string;
  by: Author;
  text: string;
  category?: string;
  /** To the second, as the write log has it. Without it only the stamp is known. */
  t?: string;
  stamp?: string;
  session?: string;
  vault?: string;
  note?: string;
  /** What the line points at: a relation name and a line by its id, or a note or a line of it. */
  points?: Array<{ name: string; to: string | { note: string; line_id?: string } }>;
  /** Notes the write log says were served to the session before the line. */
  served?: string[];
}

export interface StoryRead {
  by: string;
  t: string;
  session?: string;
  note?: string;
  vault?: string;
  /** The ids a `detailed` read names. */
  names?: string[];
  /** The lines of text sent. Default: the whole note. */
  lines?: number;
  over?: Partial<Event>;
}

/**
 * The answers a server would give for `lines` and `calls`. Observation lines start at line 5
 * of their note, in the order given.
 */
export function story(lines: StoryLine[], calls: StoryRead[] = []): Required<TransferInput> {
  const FIRST = 5;
  const place = (line: StoryLine) => ({ vault: line.vault ?? VAULT, note: line.note ?? LAUNCH });
  const same = (a: { vault: string; note: string }, b: typeof a) =>
    a.vault === b.vault && a.note === b.note;
  const inNote = (at: { vault: string; note: string }) => lines.filter((l) => same(place(l), at));
  const stampOf = (line: StoryLine) => line.stamp ?? line.t?.slice(0, 10) ?? '2026-12-01';
  const raw = (line: StoryLine) =>
    `- [${line.category ?? 'fact'}] ${line.text} #stated (by:${line.by.actor.split(':')[1] ?? ''}@${line.by.id} ${stampOf(line)}) (${stampOf(line)})`;
  const textOf = (at: { vault: string; note: string }) =>
    ['---', `title: ${at.note}`, '---', '', ...inNote(at).map(raw)].join('\n') + '\n';
  const locOf = (line: StoryLine): NoteLoc & LineRef => {
    const at = place(line);
    const number = FIRST + inNote(at).indexOf(line);
    return { ...at, checksum: checksum(textOf(at)), lines: [number, number], line_id: line.id };
  };
  const writeId = (line: StoryLine) => `${line.session ?? `s-${line.by.actor}`}.1`;

  const notes = lines.map(place).filter((at, i, all) => all.findIndex((b) => same(at, b)) === i);
  const reads = notes.map((at): ReadResult => {
    const text = textOf(at);
    return {
      loc: { ...at, checksum: checksum(text) },
      text,
      truncated: false,
      lines: inNote(at).map((line): ObsLine => {
        const by = lines.filter((l) =>
          l.points?.some((p) => p.name === 'supersedes' && p.to === line.id),
        );
        return {
          loc: locOf(line),
          category: line.category ?? 'fact',
          provenance: 'stated',
          author: line.by,
          written: stampOf(line),
          sources: [],
          pointers: [],
          anchors: [],
          ...(line.t ? { write_id: writeId(line) } : {}),
          ...(by.length > 0 ? { superseded_by: by.map(locOf) } : {}),
        };
      }),
    };
  });

  const links = lines.flatMap((line): Link[] => {
    const from = locOf(line);
    const by = { actor: line.by.actor, kind: line.by.kind };
    const whole = (note: string): NoteLoc => {
      const at = { vault: from.vault, note };
      return { ...at, checksum: checksum(textOf(at)) };
    };
    return [
      ...(line.points ?? []).flatMap(({ name, to }): Link[] => {
        const line_id = typeof to === 'string' ? to : to.line_id;
        if (typeof to !== 'string' && line_id === undefined) {
          return [{ kind: 'relation', name, from, to: whole(to.note), depth: 1, by }];
        }
        const target = lines.find(
          (l) => l.id === line_id && (typeof to === 'string' || (l.note ?? LAUNCH) === to.note),
        );
        if (!target) return []; // a pointer that finds no line
        return [{ kind: 'relation', name, from, to: locOf(target), depth: 1, by }];
      }),
      ...(line.served ?? []).map((note): Link => ({
        kind: 'evidence',
        from,
        to: whole(note),
        depth: 1,
        by,
      })),
    ];
  });

  return {
    readable: [VAULT, 'org'],
    // One write for each line that has a time, as the route gives agents' writes.
    writes: lines
      .filter((line) => line.t !== undefined && line.by.kind !== 'human')
      .map((line) => ({
        t: line.t ?? '',
        write_id: writeId(line),
        author: line.by,
        ...place(line),
        lines: [
          {
            line_id: line.id,
            category: line.category ?? 'fact',
            provenance: 'stated',
            text: raw(line),
          },
        ],
      })),
    reads,
    links,
    calls: calls.map((read, i): Event => {
      const at = { vault: read.vault ?? VAULT, note: read.note ?? LAUNCH };
      return {
        seq: i + 1,
        t: read.t,
        session: read.session ?? `s-${read.by}`,
        tool: 'read',
        ok: true,
        ms: 2,
        transport: 'stdio',
        chain: ['person:alice', read.by],
        counts: { lines: read.lines ?? textOf(at).trimEnd().split('\n').length },
        subject: { kind: 'note', ...at },
        ...(read.names
          ? { touched: read.names.map((line_id) => ({ kind: 'note' as const, ...at, line_id })) }
          : {}),
        ...read.over,
      };
    }),
    notAsked: [],
    missing: [],
  };
}

export const FIRST_AGENT = author('agent:first-assistant');
export const SECOND_AGENT = author('agent:second-assistant');

/** The ids of the example's lines. */
export const IDS = {
  thursday: 'aaaaaaaaaaa1',
  rehearse: 'aaaaaaaaaaa2',
  friday: 'aaaaaaaaaaa3',
  rehearsed: 'bbbbbbbbbbb1',
  endorsed: 'bbbbbbbbbbb2',
  unrelated: 'bbbbbbbbbbb3',
} as const;

/**
 * A handoff: the first assistant writes two lines and replaces one of them. The second reads
 * the note, cites the task it carried out, endorses the new day, and writes one line more
 * that names nothing.
 */
export const HANDOFF: TransferInput = story(
  [
    {
      id: IDS.thursday,
      by: FIRST_AGENT,
      category: 'decision',
      text: 'The Juniper launch day is Thursday',
      t: '2026-12-01T09:00:00Z',
    },
    {
      id: IDS.rehearse,
      by: FIRST_AGENT,
      category: 'next',
      text: 'Rehearse the rollback with the engineer on call',
      t: '2026-12-01T09:00:00Z',
    },
    {
      id: IDS.friday,
      by: FIRST_AGENT,
      category: 'supersedes',
      text: `The launch day is Friday; replaces [[Juniper launch#^${IDS.thursday}]]`,
      t: '2026-12-02T09:00:00Z',
      points: [{ name: 'supersedes', to: IDS.thursday }],
    },
    {
      id: IDS.rehearsed,
      by: SECOND_AGENT,
      note: LOG,
      category: 'done',
      text: `Rehearsed the rollback, as in [[Juniper launch#^${IDS.rehearse}]]`,
      t: '2026-12-03T10:05:00Z',
      points: [{ name: 'mentions', to: IDS.rehearse }],
      served: [LAUNCH],
    },
    {
      id: IDS.endorsed,
      by: SECOND_AGENT,
      note: LOG,
      category: 'endorsed',
      text: `Support confirms the day [[Juniper launch#^${IDS.friday}]]`,
      t: '2026-12-03T10:06:00Z',
      points: [{ name: 'endorses', to: IDS.friday }],
      served: [LAUNCH],
    },
    {
      id: IDS.unrelated,
      by: SECOND_AGENT,
      note: LOG,
      text: 'The Spruce budget page has moved',
      t: '2026-12-03T10:07:00Z',
      served: [LAUNCH],
    },
  ],
  [{ by: SECOND_AGENT.actor, t: '2026-12-03T10:00:00.000Z' }],
);
