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
  indexOf,
  isBackfill,
  isDated,
  isNote,
  isUnread,
  noteKey,
  utcDay,
  type Dated,
  type Index,
  type Line,
} from './records';
import { disputes, type Dispute } from './current';
import {
  refKey,
  type ConflictStatus,
  refOf,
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

/** What the claim does not cover, in words. `since` is where each record begins. */
function boundsText(
  complete: boolean,
  since: ReadonlyArray<[string, string | undefined]>,
  undated = false,
): string {
  const said = [
    complete
      ? 'This covers the notes you can read here now. Lines edited or removed since are not counted, so earlier ones may have existed.'
      : 'Not everything here was read, so something earlier may be missing.',
  ];
  if (undated) said.push('Others have no recorded day, and one of them may have come first.');
  for (const [what, day] of since) {
    if (day !== undefined) said.push(`${what} reach back to ${day} and no further.`);
  }
  return said.join(' ');
}

interface First {
  current?: ConflictStatus;
  /** The day, or the instant where one is known: they order the candidates of a kind. */
  when: string;
  day: string;
  key: string;
  explanation: string;
  evidence: Evidence[];
}

/**
 * A record that may be a first and cannot be judged: a day it needs is not recorded, or a note
 * the viewer reads was not given. `when` is the earliest it could count, if that is known.
 */
interface Doubt {
  doubt: 'undated' | 'unread';
  when?: string | undefined;
}

/** What a record comes to: a dated candidate, a doubt, or nothing to count. */
type Candidate = First | Doubt | undefined;

const HOUR = 3_600_000;

const isDoubt = (c: Candidate): c is Doubt => c !== undefined && 'doubt' in c;
const isFirst = (c: Candidate): c is First => c !== undefined && !('doubt' in c);

function firstOf(
  kind: 'handoff' | 'connection' | 'conflict',
  name: string,
  candidates: Candidate[],
  wholly: boolean,
  since: ReadonlyArray<[string, string | undefined]>,
): Milestone[] {
  const [first] = candidates
    .filter(isFirst)
    .sort((a, b) => byDay({ day: a.when, key: a.key }, { day: b.when, key: b.key }));
  if (!first) return [];
  // One that could only count later takes nothing from this one.
  const rivals = candidates
    .filter(isDoubt)
    .filter((c) => c.when === undefined || c.when <= first.when)
    .map((c) => c.doubt);
  const complete = wholly && !rivals.includes('unread');
  const undated = rivals.includes('undated');
  return [
    {
      id: kind,
      kind,
      level: 0,
      day: first.day,
      title: !complete
        ? `Earliest ${name} found so far`
        : undated
          ? `First ${name} with a recorded day`
          : `First ${name} on record`,
      ...(first.current && { current: first.current }),
      explanation: first.explanation,
      bounds: boundsText(complete, since, undated),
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
function handoffFirst(index: Index, history: History, handoff: Handoff, now: Date): Candidate {
  const at = Date.parse(handoff.at);
  if (handoff.evidence === 'read' || Number.isNaN(at) || at > now.getTime()) return undefined;
  const ends = [handoff.source, handoff.destination];
  if (!inScope(history.scope, handoff.destination.vault, handoff.destination.note)) {
    return undefined;
  }
  if (!ends.every((end) => index.readable.includes(end.vault))) return undefined;
  const when = new Date(at).toISOString();
  if (ends.some((end) => isUnread(index, end))) return { doubt: 'unread', when };
  const source = index.lines.get(refKey(handoff.source));
  const destination = index.lines.get(refKey(handoff.destination));
  if (!source || !destination || source.key === destination.key) return undefined;
  // What the detector says must be what the lines say of themselves.
  const { from, to } = handoff;
  if (from === to || source.record.author.actor !== from) return undefined;
  if (destination.record.author.actor !== to) return undefined;
  if (!isNamed(source.record.author) || !isNamed(destination.record.author)) return undefined;
  if (source.day === undefined || destination.day === undefined) return { doubt: 'undated', when };
  // Neither line may be younger than the use, and a citation is made by writing the line.
  // A stamp is a day in the server's zone, which is from 12 hours behind UTC to 14 ahead.
  const least = utcDay(new Date(at - 12 * HOUR));
  const most = utcDay(new Date(at + 14 * HOUR));
  if (source.day > most || destination.day > most) return undefined;
  if (handoff.evidence === 'citation') {
    if (destination.day < least || destination.day < source.day) return undefined;
  }
  const how =
    handoff.evidence === 'citation' ? 'cited it in a line of their own' : 'acted on it by name';
  return {
    when,
    day: utcDay(new Date(at)),
    key: JSON.stringify([source.key, destination.key, handoff.evidence]),
    explanation: `${identityName(from)} wrote a line, and ${identityName(to)} ${how}.`,
    evidence: [evidence(source, 'Written first'), evidence(destination, 'Built on it')],
  };
}

// ---- first connection across distant periods ----

/**
 * The line a link's far end stands for. A link to a whole note stands for the last line
 * written there before the link was made, which nobody can tell while the note holds lines
 * with no recorded day.
 */
function farEnd(index: Index, to: NoteLoc, before: string): Dated | 'undated' | undefined {
  const lines =
    index.within
      .get(noteKey(to))
      ?.filter((line) => to.line_id === undefined || line.ref.line === to.line_id) ?? [];
  if (!lines.every(isDated)) return 'undated';
  return lines.sort(byDay).findLast((line) => to.line_id !== undefined || line.day <= before);
}

function connectionFirst(index: Index, history: History, link: Link): Candidate {
  const { from, to } = link;
  if (link.kind !== 'relation' || !isNote(from) || !isNote(to)) return undefined;
  // A source is what a line rests on, not a line of this memory.
  if (noteKey(from) === noteKey(to) || to.note.startsWith('sources/')) return undefined;
  if (!inScope(history.scope, from.vault, from.note)) return undefined;
  if (![from, to].every((end) => index.readable.includes(end.vault))) return undefined;
  if (isUnread(index, from)) return { doubt: 'unread' };
  const ref = refOf(from);
  const near = ref && index.lines.get(refKey(ref));
  // A line under Relations has no id and no stamp. One with an id that is not here is gone.
  if (ref && !near) return undefined;
  // An archive that comes with its own links connects nothing by arriving.
  if (near && isBackfill(near)) return undefined;
  if (near?.day === undefined) return { doubt: 'undated' };
  if (isUnread(index, to)) return { doubt: 'unread', when: near.day };
  const far = farEnd(index, to, near.day);
  if (far === 'undated') return { doubt: 'undated', when: near.day };
  if (!far || far.day > addDays(near.day, -DISTANT_DAYS)) return undefined;
  const target =
    to.line_id === undefined
      ? `links to another note, whose last line before then was written down on ${far.day}`
      : `links to a line in another note, written down on ${far.day}`;
  return {
    when: near.day,
    day: near.day,
    // A link to the line comes before one to its whole note, whichever was read first.
    key: JSON.stringify([near.key, far.key, to.line_id === undefined]),
    explanation: `A line written down on ${near.day} ${target}. Both days come from the server’s own record of the writes.`,
    evidence: [
      evidence(near, 'The later line'),
      evidence(
        far,
        to.line_id === undefined ? 'The last line before it in that note' : 'The earlier line',
      ),
    ],
  };
}

/** A conflict is of the scope its objection was raised in, wherever it was settled. */
function conflictFirsts(history: History, dispute: Dispute): Candidate[] {
  const { objection, settlements, unread } = dispute;
  if (!inScope(history.scope, objection.ref.vault, objection.ref.note)) return [];
  // What settles an objection is written after it.
  const when = objection.day;
  const found = settlements.map(({ claim, by, day }): Candidate => {
    if (day === undefined) return { doubt: 'undated', when };
    return {
      when: day,
      day,
      key: JSON.stringify([by.key, objection.key, claim.key]),
      ...(dispute.current && { current: dispute.current }),
      explanation: 'One line was objected to by another, and a stated line then replaced both.',
      evidence: [
        evidence(claim, 'The line in question'),
        evidence(objection, 'The objection'),
        evidence(by, 'What settled it'),
      ],
    };
  });
  return unread ? [...found, { doubt: 'unread', when }] : found;
}

// ---- years and sizes ----

function years(index: Index, own: readonly Dated[], bounds: string): Milestone[] {
  const oldest = own.at(0);
  if (!oldest) return [];
  const levels = Array.from({ length: fullYears(oldest.day, index.today) }, (_, i) => i + 1);
  const active = new Set(own.map((line) => line.day.slice(0, 4))).size;
  const last = [index.today, ...own.map((line) => line.day)].reduce((a, b) => (a > b ? a : b));
  const spanned = Number(last.slice(0, 4)) - Number(oldest.day.slice(0, 4)) + 1;
  return levels.map((level) => ({
    id: `years:${String(level)}`,
    kind: 'years',
    level,
    day: addYears(oldest.day, level),
    title: `${plural(level, 'year')} of history kept`,
    explanation: `The oldest line still here with a server record was written down on ${oldest.day}. Lines still here come from ${String(active)} of the ${plural(spanned, 'calendar year')} since. Quiet years count neither for nor against.`,
    bounds,
    complete: index.complete,
    evidence: [evidence(oldest, 'The oldest line')],
  }));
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
  const reached = [...firsts.values()];
  return [...new Set(sizes)].flatMap((level) => {
    const line = reached[level - 1];
    if (!line) return [];
    return [
      {
        id: `size:${String(level)}`,
        kind: 'size',
        level,
        day: line.day,
        title: `${plural(level, 'note')} kept`,
        explanation: `Counting the notes still here by the day each got its first new line, number ${String(level)} came on ${line.day}. A line about something 30 days or more before it was written down is material brought in, not a new line. Lines with no server record are not counted.`,
        bounds,
        complete: index.complete,
        evidence: [evidence(line, `First new line of note ${String(level)}`)],
      },
    ];
  });
}

// ---- the report ----

const UNDATED = {
  handoff:
    'Some handoffs rest on a line with no server record of when it was written down, so they are not placed in time.',
  connection:
    'Some links between notes lead from or to lines with no server record of when they were written down, so they are not placed in time.',
  conflict: 'Some conflicts were settled by a line with no server record of when it was written.',
};

export function milestonesOf(history: History, options: Options): Report {
  const index = indexOf(history, options);
  const { notes, links, handoffs, scope } = history;
  const all = [...index.lines.values()].filter((l) => inScope(scope, l.ref.vault, l.ref.note));
  const own = all.filter(isDated).sort(byDay);
  const limits: string[] = [];
  const notesFrom: [string, string | undefined] = ['The notes read', notes.since];

  const undated = all.length - own.length;
  if (undated > 0) {
    limits.push(
      `${plural(undated, 'line has', 'lines have')} no server record of when they were written down, such as lines typed by hand or copied in. They date nothing here.`,
    );
  }
  if (!index.complete) limits.push('Not all of the notes here were read.');

  const milestones: Milestone[] = [];
  let unread = false as boolean;
  const add = (
    kind: 'handoff' | 'connection' | 'conflict',
    name: string,
    candidates: Candidate[],
    feed: { complete: boolean; since?: string },
    what: string,
  ) => {
    const doubts = candidates.filter(isDoubt).map((c) => c.doubt);
    unread ||= doubts.includes('unread');
    if (doubts.includes('undated')) limits.push(UNDATED[kind]);
    milestones.push(
      ...firstOf(kind, name, candidates, index.complete && feed.complete, [
        notesFrom,
        [what, feed.since],
      ]),
    );
  };

  if (handoffs === undefined) {
    limits.push('Handoffs between agents were not looked at.');
  } else {
    if (!handoffs.complete) limits.push('Not all of the handoff records were read.');
    const found = handoffs.records.map((h) => handoffFirst(index, history, h, options.now));
    add('handoff', 'verified handoff', found, handoffs, 'The handoff records');
  }

  if (links === undefined) {
    limits.push(
      'Links between notes were not looked at, and connections and resolved conflicts are found through them.',
    );
  } else {
    if (!links.complete) limits.push('Not all of the links between notes were read.');
    const connections = links.records.map((link) => connectionFirst(index, history, link));
    add('connection', 'connection across distant periods', connections, links, 'The links read');
    const conflicts = disputes(index).flatMap((dispute) => conflictFirsts(history, dispute));
    add('conflict', 'resolved conflict', conflicts, links, 'The links read');
  }
  if (unread) limits.push('Some notes that these records name were not read.');

  const bounds = boundsText(index.complete, [notesFrom]);
  milestones.push(...years(index, own, bounds), ...size(index, own, options.sizes ?? [], bounds));

  return {
    milestones: milestones.sort((a, b) => byDay({ ...a, key: a.id }, { ...b, key: b.id })),
    limits,
  };
}
