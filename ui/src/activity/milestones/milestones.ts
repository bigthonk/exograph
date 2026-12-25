// The dated milestones of one scope, worked out from what the viewer could read. Pure: the
// same records and the same day give the same report, in any order and any time zone.
//
// Each is a statement about the records at hand. A first is the first *on record*; when
// part of the history was not read, it is only the earliest found so far. Nothing here
// counts days in a row, compares people, or scores anyone, and a quiet year takes nothing
// away (README.md).

import type { Link, NoteLoc } from '../../api/generated';
import { addDays, isDay } from '../../briefing/time';
import { inScope } from '../../briefing/scope';
import { identityName } from '../../provenance';
import { isNamed } from '../../provenance/plain';
import {
  byDay,
  disputes,
  indexOf,
  isBackfill,
  isDated,
  noteKey,
  utcDay,
  type Dated,
  type Index,
  type Line,
} from './records';
import {
  refKey,
  type Evidence,
  type Handoff,
  type History,
  type Milestone,
  type Options,
  type Report,
} from './types';

/** How far apart two lines were written before a link between them spans distant periods. */
export const DISTANT_DAYS = 180;

/** The numbers of notes offered to a viewer who asks for size landmarks. */
export const SIZES: readonly number[] = [25, 50, 100, 250, 500, 1000];

const plural = (n: number, one: string, many = `${one}s`) => `${String(n)} ${n === 1 ? one : many}`;

const evidence = (line: Line, role: string): Evidence => ({ ...line.ref, role });

/** `day` moved by whole years; 29 February becomes 1 March in a year without one. */
function addYears(day: string, years: number): string {
  const year = String(Number(day.slice(0, 4)) + years).padStart(4, '0');
  const moved = `${year}${day.slice(4)}`;
  return isDay(moved) ? moved : `${year}-03-01`;
}

function fullYears(from: string, to: string): number {
  const years = Number(to.slice(0, 4)) - Number(from.slice(0, 4));
  return addYears(from, years) <= to ? years : years - 1;
}

/** What the claim does not cover, in words. */
function boundsText(complete: boolean, since: string | undefined, what: string): string {
  const reach = since === undefined ? '' : ` ${what} reach back to ${since} and no further.`;
  return complete
    ? `This covers the notes you can read here now. Lines edited or removed since are not counted, so earlier ones may have existed.${reach}`
    : `Not everything here was read, so something earlier may be missing.${reach}`;
}

interface First {
  day: string;
  key: string;
  explanation: string;
  evidence: Evidence[];
}

function firstOf(
  kind: 'handoff' | 'connection' | 'conflict',
  name: string,
  candidates: First[],
  complete: boolean,
  bounds: string,
): Milestone[] {
  const first = candidates.sort(byDay).at(0);
  if (!first) return [];
  return [
    {
      id: kind,
      kind,
      level: 0,
      day: first.day,
      title: complete ? `First ${name} on record` : `Earliest ${name} found so far`,
      explanation: first.explanation,
      bounds,
      complete,
      evidence: first.evidence,
    },
  ];
}

// ---- first verified handoff ----

/**
 * A handoff counts when the receiver's own line cites, or their later act names, a line by
 * another actor, and both lines are here to be opened and say who wrote them. A read alone
 * shows that something was served, not that it was used.
 */
function handoffFirst(index: Index, history: History, handoff: Handoff, now: Date): First[] {
  const at = Date.parse(handoff.at);
  if (handoff.evidence === 'read' || Number.isNaN(at) || at > now.getTime()) return [];
  const source = index.lines.get(refKey(handoff.source));
  const destination = index.lines.get(refKey(handoff.destination));
  if (!source || !destination || source.key === destination.key) return [];
  if (!inScope(history.scope, destination.ref.vault, destination.ref.note)) return [];
  // What the detector says must be what the lines say of themselves.
  const { from, to } = handoff;
  if (from === to || source.record.author.actor !== from) return [];
  if (destination.record.author.actor !== to) return [];
  if (!isNamed(source.record.author) || !isNamed(destination.record.author)) return [];
  const day = utcDay(new Date(at));
  // Neither line may be younger than the use, and a citation is made by writing the line.
  // A stamp is a day in the server's zone, which can be one off the UTC day.
  const [least, most] = [addDays(day, -1), addDays(day, 1)];
  if (source.day === undefined || source.day > most) return [];
  if (destination.day === undefined || destination.day > most) return [];
  if (handoff.evidence === 'citation' && destination.day < least) return [];
  const how =
    handoff.evidence === 'citation' ? 'cited it in a line of their own' : 'acted on it by name';
  return [
    {
      day,
      // By the instant first: several can fall on one day.
      key: JSON.stringify([
        new Date(at).toISOString(),
        source.key,
        destination.key,
        handoff.evidence,
      ]),
      explanation: `${identityName(from)} wrote a line, and ${identityName(to)} ${how}.`,
      evidence: [evidence(source, 'Written first'), evidence(destination, 'Built on it')],
    },
  ];
}

// ---- first connection across distant periods ----

const isNote = (end: Link['to']): end is NoteLoc => 'note' in end;

/**
 * The line a link's far end stands for. A link to a whole note stands for the last line
 * recorded there before the link was made, so the gap is never made longer than it was.
 */
function farEnd(index: Index, to: NoteLoc, before: string): Line | undefined {
  if (to.line_id !== undefined) {
    return index.lines.get(refKey({ vault: to.vault, note: to.note, line: to.line_id }));
  }
  return index.dated.get(noteKey(to))?.findLast((line) => line.day <= before);
}

function connectionFirst(index: Index, history: History, link: Link): First[] {
  const { from, to } = link;
  if (link.kind !== 'relation' || !isNote(from) || !isNote(to)) return [];
  if (from.line_id === undefined || (from.vault === to.vault && from.note === to.note)) return [];
  if (!inScope(history.scope, from.vault, from.note)) return [];
  const near = index.lines.get(refKey({ vault: from.vault, note: from.note, line: from.line_id }));
  if (near?.day === undefined) return [];
  const far = farEnd(index, to, near.day);
  if (far?.day === undefined || far.day > addDays(near.day, -DISTANT_DAYS)) return [];
  return [
    {
      day: near.day,
      key: JSON.stringify([near.key, far.key]),
      explanation: `A line written down on ${near.day} links to one in another note, written down on ${far.day}. Both days come from the server’s own record of the writes.`,
      evidence: [evidence(near, 'The later line'), evidence(far, 'The earlier line')],
    },
  ];
}

/** Whether a link between notes the viewer reads has an end no record dates. */
function isUndated(index: Index, history: History, { kind, from, to }: Link): boolean {
  if (kind !== 'relation' || !isNote(from) || !isNote(to)) return false;
  if (!inScope(history.scope, from.vault, from.note)) return false;
  const read = [from, to].every((end) => index.notes.has(noteKey(end)));
  const ends = [from, to].map((end) =>
    end.line_id === undefined
      ? end === to && index.dated.has(noteKey(end))
      : index.lines.get(refKey({ vault: end.vault, note: end.note, line: end.line_id }))?.day !==
        undefined,
  );
  return read && ends.includes(false);
}

// ---- years and sizes ----

function years(index: Index, own: readonly Dated[], bounds: string): Milestone[] {
  const oldest = own.at(0);
  if (!oldest) return [];
  const level = fullYears(oldest.day, index.today);
  if (level < 1) return [];
  const active = new Set(own.map((line) => line.day.slice(0, 4))).size;
  const last = [index.today, ...own.map((line) => line.day)].reduce((a, b) => (a > b ? a : b));
  const spanned = Number(last.slice(0, 4)) - Number(oldest.day.slice(0, 4)) + 1;
  return [
    {
      id: `years:${String(level)}`,
      kind: 'years',
      level,
      day: addYears(oldest.day, level),
      title: `${plural(level, 'year')} of history kept`,
      explanation: `The oldest line still here with a server record was written down on ${oldest.day}. Lines still here come from ${String(active)} of the ${plural(spanned, 'calendar year')} since. Quiet years count neither for nor against.`,
      bounds,
      complete: index.complete,
      evidence: [evidence(oldest, 'The oldest line')],
    },
  ];
}

function size(
  index: Index,
  own: readonly Dated[],
  sizes: readonly number[],
  bounds: string,
): Milestone[] {
  const firsts = new Map<string, Dated>();
  for (const line of own) {
    const note = noteKey(line.ref);
    if (!isBackfill(line) && !firsts.has(note)) firsts.set(note, line);
  }
  const level = Math.max(0, ...sizes.filter((n) => Number.isInteger(n) && n <= firsts.size));
  const reached = [...firsts.values()][level - 1];
  if (!reached) return [];
  return [
    {
      id: `size:${String(level)}`,
      kind: 'size',
      level,
      day: reached.day,
      title: `${plural(level, 'note')} kept`,
      explanation: `Counting the notes still here by the day each got its first new line, number ${String(level)} came on ${reached.day}. A line about something a month or more older than its writing is material brought in, not a new line. Lines with no server record are not counted.`,
      bounds,
      complete: index.complete,
      evidence: [evidence(reached, `First new line of note ${String(level)}`)],
    },
  ];
}

// ---- the report ----

export function milestonesOf(history: History, options: Options): Report {
  const index = indexOf(history, options);
  const { notes, links, handoffs, scope } = history;
  const all = [...index.lines.values()].filter((l) => inScope(scope, l.ref.vault, l.ref.note));
  const own = all.filter(isDated).sort(byDay);
  const limits: string[] = [];
  const bounds = boundsText(index.complete, notes.since, 'The notes read');

  const undated = all.length - own.length;
  if (undated > 0) {
    limits.push(
      `${plural(undated, 'line has', 'lines have')} no server record of when they were written down, such as lines typed by hand or copied in. They date nothing here.`,
    );
  }
  if (!index.complete) limits.push('Not all of the notes here were read.');

  const milestones: Milestone[] = [];

  if (handoffs === undefined) {
    limits.push('Handoffs between agents were not looked at.');
  } else {
    const complete = index.complete && handoffs.complete;
    if (!handoffs.complete) limits.push('Not all of the handoff records were read.');
    milestones.push(
      ...firstOf(
        'handoff',
        'verified handoff',
        handoffs.records.flatMap((h) => handoffFirst(index, history, h, options.now)),
        complete,
        boundsText(complete, handoffs.since, 'The handoff records'),
      ),
    );
  }

  if (links === undefined) {
    limits.push('Links between notes were not looked at.');
  } else {
    const complete = index.complete && links.complete;
    if (!links.complete) limits.push('Not all of the links between notes were read.');
    if (links.records.some((link) => isUndated(index, history, link))) {
      limits.push(
        'Some links between notes have a line at one end with no server record of when it was written down, so they cannot be placed in time.',
      );
    }
    milestones.push(
      ...firstOf(
        'connection',
        'connection across distant periods',
        links.records.flatMap((link) => connectionFirst(index, history, link)),
        complete,
        boundsText(complete, links.since, 'The links read'),
      ),
    );
  }

  const settled = disputes(index).flatMap(({ claim, objection, settled: end }) =>
    end && inScope(scope, end.by.ref.vault, end.by.ref.note) ? [{ claim, objection, ...end }] : [],
  );
  const unknown = settled.filter(({ day }) => day === null).length;
  if (unknown > 0) {
    limits.push(
      `${plural(unknown, 'settled conflict has', 'settled conflicts have')} no server record of when it was settled.`,
    );
  }
  milestones.push(
    ...firstOf(
      'conflict',
      'resolved conflict',
      settled.flatMap(({ claim, objection, by, day }) =>
        day === null
          ? []
          : [
              {
                day,
                key: JSON.stringify([by.key, objection.key, claim.key]),
                explanation:
                  'One line was objected to by another, and a stated line then replaced both.',
                evidence: [
                  evidence(claim, 'The line in question'),
                  evidence(objection, 'The objection'),
                  evidence(by, 'What settled it'),
                ],
              },
            ],
      ),
      index.complete,
      unknown > 0 ? `${bounds} Some conflicts here were settled on a day no record gives.` : bounds,
    ),
    ...years(index, own, bounds),
    ...size(index, own, options.sizes ?? [], bounds),
  );

  return {
    milestones: milestones.sort((a, b) => byDay({ ...a, key: a.id }, { ...b, key: b.id })),
    limits,
  };
}
