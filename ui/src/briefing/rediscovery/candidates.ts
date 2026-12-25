// Which older line is worth offering today, and why. Pure functions over what the
// briefing read (`../load.ts`), no React.
//
// Two questions, in this order. Can the line be offered at all (`refusalOf`): it is
// stated, it holds today, nothing replaces or disputes it, it is old, and it cites
// something that can be opened. Then, is there a reason to see it today (`reasonsOf`):
// each reason is a fact of the notes or of the calendar, named on the card. A line with
// no reason is not offered, however good it is. So some days have no line, and the card
// stays away.

import type { NoteLoc, ObsLine } from '../../api/generated';
import { hashString } from '../../atlas/hash';
import { isSuperseded, parseLine, standing, textParts } from '../../provenance';
import type { Loaded } from '../load';
import { sameRef, type LineRef } from '../memory';
import { scopeKey } from '../scope';
import { addDays, daysOf, isDay } from '../time';
import { anniversary, daysBetween } from './day';
import {
  excludesCategory,
  excludesPath,
  excludesTarget,
  excludesText,
  type Rules,
} from './exclusions';
import { anchorLabel } from './words';
import { choicesOf, dueSince, isResting, isSnoozed, type RediscoveryState } from './state';

/** Days a line must be old, by every date it gives for itself, to be a memory. */
export const OLD_DAYS = 30;
/** Days a line counts as recent work, which an older one can matter to. */
export const RECENT_DAYS = 14;
/** Days ahead at which the end of a line is worth a word. */
export const ENDS_WITHIN_DAYS = 14;
/** Days a decision must have been in force for that alone to be a reason. */
export const STANDING_DAYS = 90;

/** One line of a note, with its words. */
export interface LineAt {
  note: string;
  /** The note's title. */
  title: string;
  /** The line id. */
  id: string;
  /** Its number in the file. */
  number: number;
  record: ObsLine;
  /** The line as the file holds it. */
  raw: string;
}

/** The date a memory is from: when it was said or observed, else when it was written down. */
export interface Original {
  date: string;
  kind: 'observed' | 'written';
}

/** A recent line that leads back to an older one. */
export interface Trail {
  note: string;
  title: string;
  line: string;
  /** The day it was written down. */
  written: string;
}

/** Why a line matters today. Each is a fact somebody can check. */
export type Reason =
  /** The person snoozed it until `since`. */
  | { kind: 'snoozed'; since: string }
  | { kind: 'on-this-day'; years: number; leap: boolean }
  /** Its own end is near; `days` is 1 for tomorrow. */
  | { kind: 'ends-soon'; on: string; days: number }
  | { kind: 'endorsed'; by: Trail }
  | { kind: 'linked'; by: Trail }
  | { kind: 'same-source'; by: Trail; source: string }
  /** A decision that has applied for long, and still does. */
  | { kind: 'in-force'; since: string; days: number };

/** The order reasons are weighed in, the strongest first. */
const WEIGHT: ReadonlyArray<Reason['kind']> = [
  'snoozed',
  'on-this-day',
  'ends-soon',
  'endorsed',
  'linked',
  'same-source',
  'in-force',
];

export interface Candidate {
  at: LineAt;
  original: Original;
  /** One or more, the strongest first. */
  reasons: Reason[];
}

/** Why a line cannot be offered. */
export type Refusal =
  | 'cut'
  | 'excluded'
  | 'empty'
  | 'not a claim'
  | 'not stated'
  | 'replaced'
  | 'disputed'
  | 'not in effect'
  | 'no original date'
  | 'too recent'
  | 'nothing to open';

const DECISIONS = ['decision', 'supersedes'];
/** Open ends, which the briefing's Open questions list. */
const OPEN_ENDS = ['question', 'contradiction'];

export function originalOf(line: Pick<ObsLine, 'date' | 'written'>): Original | undefined {
  if (line.date !== undefined) return { date: line.date, kind: 'observed' };
  return line.written === undefined ? undefined : { date: line.written, kind: 'written' };
}

/** The last day a date of a line can mean; undefined when it is no date. */
const lastDay = (date: string | undefined) => (date === undefined ? undefined : daysOf(date)?.last);

/** Whether a record was shortened: it may have lost the very member that speaks against it. */
export function isCut({ cut, valid, sources }: ObsLine): boolean {
  return cut === true || valid?.cut === true || sources.some((source) => source.cut);
}

/** Whether rules exclude a line: by its note, its category, its words or what it cites. */
export function isExcluded(at: LineAt, rules: Rules): boolean {
  return (
    excludesPath(rules, at.note) ||
    excludesCategory(rules, at.record.category) ||
    // As the file has it, and as it is shown: without its tokens, two words can meet.
    (rules.words.length > 0 &&
      excludesText(
        rules,
        at.title,
        at.raw,
        parseLine(at.raw).body,
        ...at.record.anchors.map(({ anchor }) => anchorLabel(anchor)),
      )) ||
    at.record.sources.some((source) => excludesTarget(rules, source.target))
  );
}

/**
 * Why `at` cannot be offered on `day`, or undefined when it can. It is asked twice: of
 * the reading, and of the line as the server gives it right before it is shown.
 */
export function refusalOf(at: LineAt, day: string, rules: Rules): Refusal | undefined {
  const { record } = at;
  if (isCut(record)) return 'cut';
  if (isExcluded(at, rules)) return 'excluded';
  // Nothing but tokens: there would be nothing to show.
  if (parseLine(at.raw).body.trim() === '') return 'empty';
  if (OPEN_ENDS.includes(record.category)) return 'not a claim';
  if (record.provenance !== 'stated') return 'not stated';
  // Also one that is to be replaced on a later day: that is a change, not a memory.
  if (isSuperseded(record)) return 'replaced';
  const { state } = standing(record, day, { raw: at.raw });
  if (state !== 'current' && state !== 'undated') return 'not in effect';
  const original = originalOf(record);
  if (!original || lastDay(original.date) === undefined) return 'no original date';
  // By all its dates: a line about last year that was written down this week is news, and
  // so is one decided last year that starts to apply this week.
  const latest = addDays(day, -OLD_DAYS);
  if (
    [record.date, record.written, record.valid?.from].some((date) => (lastDay(date) ?? '') > latest)
  ) {
    return 'too recent';
  }
  // Code that changed since may have taken the claim with it: that is Stale evidence.
  const drifted = record.anchors.some((a) => a.drift === 'changed' || a.drift === 'gone');
  const openable =
    record.sources.some((source) => source.resolved) ||
    record.anchors.some((anchor) => anchor.drift === 'none');
  return drifted || !openable ? 'nothing to open' : undefined;
}

/** The names of the notes a line links to in its words; what it cites is not among them. */
function linkedNames(raw: string): string[] {
  return textParts(parseLine(raw).body).flatMap((part) =>
    part.kind === 'link'
      ? [(part.target.split('|')[0] ?? '').replace(/#\^[0-9a-f]{12}$/, '').trim()]
      : [],
  );
}

/** Whether a link that says `name` leads to the note at `path`, titled `title`. */
function names(name: string, path: string, title: string, unique: boolean): boolean {
  return name === path || `${name}.md` === path || (unique && name === title);
}

/** A line written down lately. */
export interface Recent {
  at: LineAt;
  trail: Trail;
  /** Whether its words link to a note; `unique` when no other note has that title. */
  linksTo: (note: string, title: string, unique: boolean) => boolean;
}

/** The lines among `others` written down in the last `RECENT_DAYS`, the newest first. */
export function recentOf(others: readonly LineAt[], day: string): Recent[] {
  const oldest = addDays(day, -RECENT_DAYS);
  return others
    .flatMap((at): Recent[] => {
      const { written } = at.record;
      if (written === undefined || !isDay(written) || written < oldest || written > day) return [];
      const links = linkedNames(at.raw);
      return [
        {
          at,
          trail: { note: at.note, title: at.title, line: at.id, written },
          linksTo: (note, title, unique) => links.some((name) => names(name, note, title, unique)),
        },
      ];
    })
    .sort(
      (a, b) =>
        (a.trail.written < b.trail.written ? 1 : a.trail.written > b.trail.written ? -1 : 0) ||
        (a.at.note < b.at.note ? -1 : a.at.note > b.at.note ? 1 : 0) ||
        a.at.number - b.at.number,
    );
}

export interface Ground {
  day: string;
  /** Whether the calendar alone may be a reason. */
  onThisDay: boolean;
  /** The recent lines that may lead back to an older one (`recentOf`). */
  recent: readonly Recent[];
  /** Whether no two notes of the project have this title. */
  uniqueTitle: (title: string) => boolean;
  /** Since when a snoozed line is due, when it is. */
  due?: ((ref: LineRef) => string | undefined) | undefined;
}

/** Every reason to see `at` on `ground.day`, the strongest first. */
export function reasonsOf(at: LineAt, original: Original, ground: Ground): Reason[] {
  const { day } = ground;
  const { record } = at;
  const reasons: Reason[] = [];
  const since = ground.due?.({ note: at.note, line: at.id });
  if (since !== undefined) reasons.push({ kind: 'snoozed', since });
  const kept = ground.onThisDay ? anniversary(original.date, day) : undefined;
  if (kept) reasons.push({ kind: 'on-this-day', ...kept });
  const { from, to } = record.valid ?? {};
  if (to !== undefined && isDay(to) && daysBetween(day, to) <= ENDS_WITHIN_DAYS) {
    reasons.push({ kind: 'ends-soon', on: to, days: daysBetween(day, to) });
  }
  const unique = ground.uniqueTitle(at.title);
  const recent = ground.recent.filter(
    ({ at: other }) => !(other.note === at.note && other.id === at.id),
  );
  const endorsed = recent.find(({ at: other }) =>
    other.record.pointers.some(
      (p) =>
        p.type === 'endorses' &&
        p.resolved &&
        p.line_id === at.id &&
        names(p.target, at.note, at.title, unique),
    ),
  );
  if (endorsed) reasons.push({ kind: 'endorsed', by: endorsed.trail });
  // A link inside a note to itself says nothing new.
  const linked = recent.find(
    ({ at: other, linksTo }) =>
      other !== endorsed?.at && other.note !== at.note && linksTo(at.note, at.title, unique),
  );
  if (linked) reasons.push({ kind: 'linked', by: linked.trail });
  const cited = new Set(record.sources.flatMap((s) => (s.resolved ? [s.target] : [])));
  for (const { at: other, trail } of recent) {
    const source = other.record.sources.find((s) => s.resolved && !s.cut && cited.has(s.target));
    if (!source) continue;
    reasons.push({ kind: 'same-source', by: trail, source: source.target });
    break;
  }
  if (
    DECISIONS.includes(record.category) &&
    from !== undefined &&
    isDay(from) &&
    daysBetween(from, day) >= STANDING_DAYS
  ) {
    reasons.push({ kind: 'in-force', since: from, days: daysBetween(from, day) });
  }
  return reasons.sort((a, b) => WEIGHT.indexOf(a.kind) - WEIGHT.indexOf(b.kind));
}

/** The lines a reason rests on: they are read again before the reason is given. */
export function trailsOf(reasons: readonly Reason[]): Trail[] {
  return reasons.flatMap((reason) => ('by' in reason ? [reason.by] : []));
}

/** Every line that was read whole enough to have an id and its words. */
export function linesOf(loaded: Loaded): LineAt[] {
  return loaded.notes.flatMap((note) => {
    const met = new Set<string>();
    return note.lines.flatMap((record) => {
      const id = record.loc.line_id;
      const number = record.loc.lines?.[0];
      const raw = number === undefined ? undefined : note.text.get(number);
      // Identical lines of one note share an id (contract 4.4): the first stands for them.
      if (id === undefined || number === undefined || raw === undefined || met.has(id)) return [];
      met.add(id);
      return [{ note: note.path, title: note.title, id, number, record, raw }];
    });
  });
}

/** Whether no two notes of the reading share a title, by title. */
export function titlesOf(loaded: Loaded): (title: string) => boolean {
  const times = new Map<string, number>();
  for (const { title } of loaded.listed) times.set(title, (times.get(title) ?? 0) + 1);
  return (title) => times.get(title) === 1;
}

/**
 * The ids of lines a contradiction disputes that is open on `day`, or will be from a later
 * day on, whichever note of the project it is in. By id alone: a line with the same words
 * in another note is disputed with it. It is closed once it has ended, or a line that is
 * known to apply by then replaced it. A replacement that was not read closes nothing
 * before the contradiction's own end, which the server sets to the day it is replaced.
 */
function disputedIds(lines: readonly LineAt[], day: string): Set<string> {
  const starts = new Map(
    lines.map(({ note, id, record }) => [`${note}\n${id}`, record.valid?.from]),
  );
  const applies = ({ note, line_id = '' }: NoteLoc) => {
    const from = starts.get(`${note}\n${line_id}`);
    return from !== undefined && from <= day;
  };
  const isClosed = ({ valid, superseded_by = [] }: ObsLine) =>
    (valid?.to !== undefined && valid.to <= day) || superseded_by.some(applies);
  return new Set(
    lines.flatMap(({ record }) =>
      isClosed(record)
        ? []
        : record.pointers.flatMap((p) => (p.type === 'contradicts' ? [p.line_id] : [])),
    ),
  );
}

export interface Asked {
  viewer: string;
  day: string;
  state: RediscoveryState;
  /** The caller's exclusions and the person's own. */
  rules: Rules;
}

/**
 * The lines of a reading that may be offered to `viewer` on `day`, the best first. Lines
 * the person dismissed or snoozed are not among them; those offered lately are, because
 * the line of the day is one of them once it was shown (`nextOf` leaves them out).
 *
 * The order is the same for the same reading, viewer and day. Among equals a hash of the
 * day decides, so the notes that come first in the alphabet do not come first every day.
 */
export function candidatesOf(loaded: Loaded, { viewer, day, state, rules }: Asked): Candidate[] {
  const project = scopeKey(loaded.scope);
  const { vault } = loaded.scope;
  const lines = linesOf(loaded);
  // From every line, before anything is excluded: an excluded dispute is a dispute.
  const disputed = disputedIds(lines, day);
  const { dismissed } = choicesOf(state, vault);
  const ground: Ground = {
    day,
    onThisDay: state.onThisDay,
    recent: recentOf(
      lines.filter((at) => !isCut(at.record) && !isSuperseded(at.record) && !isExcluded(at, rules)),
      day,
    ),
    uniqueTitle: titlesOf(loaded),
    due: (ref) => dueSince(state, vault, project, day, ref),
  };
  const place = (at: LineAt) => hashString(JSON.stringify([day, viewer, project, at.note, at.id]));
  return lines
    .flatMap((at): Array<{ candidate: Candidate; weight: number; place: number }> => {
      const ref = { note: at.note, line: at.id };
      if (dismissed.some((other) => sameRef(other, ref)) || isSnoozed(state, vault, day, ref)) {
        return [];
      }
      if (disputed.has(at.id) || refusalOf(at, day, rules) !== undefined) return [];
      const original = originalOf(at.record);
      if (!original) return [];
      const reasons = reasonsOf(at, original, ground);
      const [best] = reasons;
      return best
        ? [
            {
              candidate: { at, original, reasons },
              weight: WEIGHT.indexOf(best.kind),
              place: place(at),
            },
          ]
        : [];
    })
    .sort(
      (a, b) =>
        a.weight - b.weight ||
        b.candidate.reasons.length - a.candidate.reasons.length ||
        a.place - b.place ||
        (a.candidate.at.note < b.candidate.at.note ? -1 : 1),
    )
    .map(({ candidate }) => candidate);
}

/** The candidates for a day that has no line yet: without those that still have to rest. */
export function nextOf(
  candidates: readonly Candidate[],
  state: RediscoveryState,
  project: string,
  day: string,
): Candidate[] {
  return candidates.filter(
    ({ at, reasons }) =>
      reasons[0]?.kind === 'snoozed' ||
      !isResting(state, project, day, { note: at.note, line: at.id }),
  );
}
