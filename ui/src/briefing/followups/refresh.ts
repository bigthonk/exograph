// A follow-up that was set aside with an answer is read again here. The answer it cited
// can be replaced or end, and its endorsement can too, by a line written down later for a
// day that has passed. So the day asked about (`asOf`) stays, and what counts as written
// down (`recorded`) moves on.
//
// What approves a line is the rule of examples/current-answer: a `#stated` line counts,
// and any other line counts once a person endorsed it in a `#stated` line that holds on
// the day. An endorsement counts for the lines it points at, so it says nothing of a line
// that replaces one of them.

import type { ObsLine } from '../../api/generated';
import { lineKinds, parseLine } from '../../provenance';
import { plainDismissal, readableEndorsement, startsDismissed } from '../dismissal';
import { daysOf, isDay } from '../time';
import {
  fateOf,
  identify,
  indexLines,
  isIncomplete,
  isShortened,
  knownLines,
  passage,
  refKey,
  timing,
  type Entry,
  type Followup,
  type FollowupInput,
  type Passage,
  type Reference,
  type Unfinished,
} from './model';

/** What the host keeps of a follow-up that was set aside: ids, and none of its words. */
export interface Kept {
  original: Reference;
  kind: Unfinished['kind'];
  /** The answer it cited then. */
  answer: Reference;
  /** The endorsements of that answer that held then, if any. */
  approvals: readonly Reference[];
  /**
   * `dismissed` is the person's own choice: it is never judged, and it covers every
   * record of the same question and answer.
   */
  disposition: 'deferred' | 'dismissed';
}

export interface RefreshInput {
  /** A fresh reading with this viewer's access. */
  project: FollowupInput['project'];
  /** The day the answer is asked for. Keep it to read later writing for the same day. */
  asOf: string;
  /** What was written down by this day counts. The day of the reading; `asOf` when left out. */
  recorded?: string;
  kept: readonly Kept[];
}

export type Status = 'answered' | 'replaced' | 'unresolved' | 'inaccessible' | 'dismissed';

export type Reason =
  /** answered, replaced: how the line that holds is approved. */
  | 'stated'
  | 'endorsed'
  /** unresolved: the reading shows that no one approved answer holds. */
  | 'unapproved-replacement'
  | 'replacement-approval-withdrawn'
  | 'competing-replacements'
  | 'ended'
  | 'approval-withdrawn'
  | 'no-approval'
  | 'not-an-answer'
  /** inaccessible: what could not be read or checked. Missing data, and no finding. */
  | 'question'
  | 'answer'
  | 'replacement'
  | 'question-replacement'
  | 'approval'
  /** No approval was found, and not every note of the vault was read. */
  | 'incomplete'
  | 'dismissed';

export interface Trail extends Passage {
  /** `unchecked`: a line said to replace it could not be read or placed, so nothing is known. */
  state: 'holds' | 'replaced' | 'ended' | 'unchecked';
}

export interface Approval extends Passage {
  /** The line it endorses: the cited answer, or the line that replaced it. */
  of: Reference;
  state: 'holds' | 'withdrawn';
  /** The lines that replaced a withdrawn endorsement. None when it ended by its own date. */
  by: Passage[];
}

/** One question and answer as the reading has them. Only lines that were read are in it. */
export interface Refreshed {
  /**
   * The places in `kept` of the records it is for: every record of the question and
   * answer. Nothing else of a record comes back: the passages are of lines that were read
   * now, with their words as the notes have them.
   */
  records: number[];
  kind: Kept['kind'];
  status: Status;
  reason: Reason;
  asOf: string;
  recorded: string;
  /** Left out when the question cannot be read, and for a dismissal. */
  original?: Passage;
  /** Left out when the cited answer cannot be read. */
  answer?: Trail;
  /** The lines on record that replaced the answer, each after every line it replaces. */
  replacements: Trail[];
  /** Endorsements of the answer, and of the one line that holds in its place. */
  approvals: Approval[];
}

/** Lines that ask, propose, want, object or agree. None of them settles a question. */
const NO_ANSWER = new Set(['question', 'proposal', 'goal', 'contradiction', 'endorsed']);

const keptKey = ({ original, answer }: Kept) => `${refKey(original)} ${refKey(answer)}`;

const pick = ({ vault, note, line }: Reference): Reference => ({ vault, note, line });

interface Reading {
  /** The lines with their id and their text. */
  entries: Map<string, Entry>;
  /** Every line whose id the reading has, with or without its text. */
  known: Map<string, ObsLine>;
  /** The paths of the notes a pointer's target can mean, by title or path in lower case. */
  named: Map<string, Set<string>>;
  titles: Map<string, string>;
  /** The notes that may hold a line whose id the reading cannot tell, or does not have. */
  opaque: Set<string>;
  /** The reading is of one folder: the notes outside it, and their titles, are not in it. */
  folder: boolean;
  asOf: string;
  recorded: string;
  /** Not every line was read whole, so a line that was not found may still exist. */
  incomplete: boolean;
}

/** Whether a line of note text reads as an observation that is on record for the day. */
function observes(raw: string, asOf: string, recorded: string): boolean {
  // Most text is no list item with a tag: that much is told without reading the line.
  if (!raw.trimStart().startsWith('- [')) return false;
  const { category, stamp, date, effective } = parseLine(raw);
  if (category === undefined) return false;
  const after = (text: string | undefined, day: string) => {
    const days = text === undefined ? undefined : daysOf(text);
    return days !== undefined && days.first > day;
  };
  // By what the line says of itself, it was written down or starts later. Without an
  // `@effective` it starts on its trailing date, as the server reads it.
  return (
    !after(stamp?.date, recorded) && !after(date, recorded) && !after(effective?.from ?? date, asOf)
  );
}

/**
 * What the reading holds and does not have whole: a line the server shortened, a line
 * without the id or the text to find it by, and note text that reads as an observation
 * and came without one. Any of them may be an endorsement that is not seen, unless its
 * own stamp or day puts it after the day asked about.
 */
function unseenOf(project: RefreshInput['project'], asOf: string, recorded: string) {
  const opaque = new Set<string>();
  let partial = false;
  for (const note of project.notes) {
    const numbered = new Set<number>();
    for (const line of note.lines) {
      const { vault, note: path, line_id: id, lines, cut } = line.loc;
      if (lines) numbered.add(lines[0]);
      if (identify(note, line) && !isShortened(line)) continue;
      if (timing(line, recorded, 'replacement', asOf) === 'future') continue;
      partial = true;
      if (vault !== note.vault || path !== note.path || !id || cut) opaque.add(note.path);
    }
    // Frontmatter and fenced code hold no observations, as the server reads a note. That
    // can be told only of a text read from its first line on without a break.
    const numbers = [...note.text.keys()].sort((a, b) => a - b);
    const whole = numbers.every((number, i) => number === i + 1);
    const kinds = whole ? lineKinds(numbers.map((number) => note.text.get(number) ?? '')) : [];
    for (const [i, number] of numbers.entries()) {
      if (numbered.has(number) || (kinds[i] ?? 'text') !== 'text') continue;
      if (!observes(note.text.get(number) ?? '', asOf, recorded)) continue;
      partial = true;
      opaque.add(note.path);
    }
  }
  // A note that was not read to its end, or that the server shortened, may hold any line
  // in the part that did not come. A shortened answer that names no note may be any of them.
  for (const gap of project.gaps) {
    if (gap.kind !== 'note' && (gap.kind !== 'cut' || gap.what !== 'note')) continue;
    if (gap.note !== undefined) opaque.add(gap.note);
    else for (const note of project.notes) opaque.add(note.path);
  }
  return { partial, opaque };
}

function readingOf({ project, asOf, recorded = asOf }: Omit<RefreshInput, 'kept'>): Reading {
  const named = new Map<string, Set<string>>();
  for (const { path, title } of project.notes) {
    for (const name of [title, path, path.replace(/\.md$/i, '')]) {
      const key = name.toLowerCase();
      named.set(key, (named.get(key) ?? new Set()).add(path));
    }
  }
  const entries = indexLines(project);
  const { partial, opaque } = unseenOf(project, asOf, recorded);
  return {
    entries,
    known: knownLines(project),
    titles: new Map(project.notes.map(({ path, title }) => [path, title])),
    named,
    opaque,
    folder: project.scope.folder !== null,
    asOf,
    recorded,
    // An endorsement can be in any note of the vault, and nothing on the endorsed line
    // names it. So only a whole vault read to its end shows that there is none.
    incomplete: isIncomplete(project.gaps) || project.scope.folder !== null || partial,
  };
}

interface Judged {
  /** A person's endorsements that hold, and ones that ended or were replaced. */
  found: Approval[];
  /** An endorsement that may hold could not be judged. */
  unknown: boolean;
}

function endorsements(reading: Reading, target: Entry, kept: readonly Reference[]): Judged {
  const { entries, known, named, opaque, folder, asOf, recorded } = reading;
  const found: Approval[] = [];
  const judged = new Set<string>();
  let unknown = false;
  // Whether a pointer is at the target: yes, no, or not to be told.
  const aims = (p: ObsLine['pointers'][number]) => {
    if (p.type !== 'endorses' || p.line_id !== target.ref.line) return 'no';
    const notes = [...(named.get(p.target.toLowerCase()) ?? [])];
    if (!notes.includes(target.ref.note)) return 'no';
    // A title that two notes share names neither when the other holds a line with this
    // id, read with its text or not, has a line whose id cannot be told, or was not read
    // to its end.
    const rival = notes.some(
      (path) =>
        path !== target.ref.note &&
        (known.has(refKey({ ...target.ref, note: path })) || opaque.has(path)),
    );
    // Of the notes of a title the server means the first in path order that holds the line,
    // and a reading of one folder has neither the notes outside it nor their titles. So
    // there only a path says which note is meant: the server reads a target as a path
    // before it reads it as a title, and a path is of one note.
    const path = p.target === target.ref.note || `${p.target}.md` === target.ref.note;
    return rival || (folder && !path) || !p.resolved ? 'unsure' : 'yes';
  };
  const names = new Set(kept.map(refKey));
  for (const [key, line] of known) {
    const aimed = line.pointers.map(aims);
    // A line the record names is judged whatever its pointers say: they may have been left
    // out of a shortened line, and the day it was written down still rules it out or not.
    if (!aimed.includes('yes') && !aimed.includes('unsure') && !names.has(key)) continue;
    const when = timing(line, recorded, 'replacement', asOf);
    const whole = !isShortened(line);
    // What is surely no approval on the day, whatever else is not known of it: a line that
    // starts or was written down later, one that is not a person's stated line, and one
    // without a day of its own, which confirms nothing.
    const never =
      when === 'future' ||
      (whole && (line.provenance !== 'stated' || line.author.kind !== 'human' || !line.valid));
    if (never) {
      judged.add(key);
      continue;
    }
    // Without its text it cannot be shown, and with a part left out, a pointer in doubt or
    // no exact day it cannot be judged.
    const entry = entries.get(key);
    if (
      !entry ||
      !readableEndorsement(entry.raw, target.ref.line) ||
      !aimed.includes('yes') ||
      when !== 'visible' ||
      !whole
    ) {
      unknown = true;
      continue;
    }
    if (startsDismissed(entry.raw)) {
      const title = reading.titles.get(target.ref.note);
      if (title && plainDismissal(entry.raw, { title, line: target.ref.line, raw: target.raw })) {
        judged.add(key);
      } else {
        unknown = true;
      }
      continue;
    }
    const fate = fateOf(entries, entry, asOf, reading);
    const shown = { ...passage(entry.ref, entry), of: target.ref };
    if (fate.by.length || fate.ended) {
      found.push({ ...shown, state: 'withdrawn', by: fate.by.map((one) => passage(one.ref, one)) });
    } else if (fate.unchecked) {
      unknown = true;
      continue;
    } else {
      found.push({ ...shown, state: 'holds', by: [] });
    }
    judged.add(key);
  }
  // An endorsement that held then and is not among the lines read now is missing data.
  if (kept.some((ref) => !judged.has(refKey(ref)))) unknown = true;
  return { found, unknown };
}

const holds = ({ found }: Judged) => found.some((one) => one.state === 'holds');

interface Walk {
  /** Every line on record that replaced the start, or replaced one of those. */
  replaced: Trail[];
  /** The lines at the ends that hold on the day. */
  standing: Entry[];
  unchecked: boolean;
  /** How the start itself stands. */
  start: Trail['state'];
}

function walk(reading: Reading, start: Entry): Walk {
  const { entries, asOf } = reading;
  const done: Array<{ entry: Entry; state: Trail['state'] }> = [];
  const seen = new Set<string>();
  let unchecked = false;
  const visit = (entry: Entry) => {
    const key = refKey(entry.ref);
    if (seen.has(key)) return;
    seen.add(key);
    const fate = fateOf(entries, entry, asOf, reading);
    unchecked ||= fate.unchecked;
    for (const next of fate.by) visit(next);
    const state = fate.by.length
      ? 'replaced'
      : fate.ended
        ? 'ended'
        : fate.unchecked
          ? 'unchecked'
          : 'holds';
    // After the lines that replace it. Turned round below, it comes before them all.
    done.push({ entry, state });
  };
  visit(start);
  const [first, ...later] = done.reverse();
  return {
    replaced: later.map(({ entry, state }) => ({ ...passage(entry.ref, entry), state })),
    standing: done.filter(({ state }) => state === 'holds').map(({ entry }) => entry),
    unchecked,
    start: first?.state ?? 'unchecked',
  };
}

interface Group {
  records: number[];
  kept: Kept;
}

function refresh(reading: Reading, { records, kept }: Group): Refreshed {
  const { entries, asOf, recorded } = reading;
  const result = (status: Status, reason: Reason, more: Partial<Refreshed> = {}): Refreshed => ({
    records,
    kind: kept.kind,
    status,
    reason,
    asOf,
    recorded,
    replacements: [],
    approvals: [],
    ...more,
  });
  if (kept.disposition === 'dismissed') return result('dismissed', 'dismissed');

  const readable = (ref: Reference) => {
    const entry = entries.get(refKey(ref));
    if (!entry || timing(entry.line, recorded, 'comparison', asOf) !== 'visible') return undefined;
    // A shortened line may lack what names its replacement.
    return passage(ref, entry).words && !isShortened(entry.line) ? entry : undefined;
  };
  const source = readable(kept.original);
  if (!source) return result('inaccessible', 'question');
  const original = passage(pick(kept.original), source);
  const cited = readable(kept.answer);
  if (!cited) return result('inaccessible', 'answer', { original });

  const { replaced, standing, unchecked, start } = walk(reading, cited);
  const answer: Trail = { ...passage(pick(kept.answer), cited), state: start };
  const own = endorsements(reading, cited, kept.approvals);
  const shown = { original, answer, replacements: replaced, approvals: own.found };
  if (unchecked) return result('inaccessible', 'replacement', shown);
  // A line that replaces the question may answer it, too.
  if (fateOf(entries, source, asOf, reading).unchecked) {
    return result('inaccessible', 'question-replacement', shown);
  }
  const [tip, ...others] = standing;
  if (!tip) return result('unresolved', 'ended', shown);
  if (others.length) return result('unresolved', 'competing-replacements', shown);

  const judged = tip === cited ? own : endorsements(reading, tip, []);
  const approvals = tip === cited ? own.found : [...own.found, ...judged.found];
  const all = { ...shown, approvals };
  if (NO_ANSWER.has(tip.line.category)) return result('unresolved', 'not-an-answer', all);
  const approved =
    tip.line.provenance === 'stated' ? 'stated' : holds(judged) ? 'endorsed' : undefined;
  if (approved) return result(tip === cited ? 'answered' : 'replaced', approved, all);
  // No approval was found. That is a finding only when nothing was left unread.
  if (judged.unknown) return result('inaccessible', 'approval', all);
  if (reading.incomplete) return result('inaccessible', 'incomplete', all);
  const lost = judged.found.length > 0;
  if (tip !== cited) {
    return result(
      'unresolved',
      lost ? 'replacement-approval-withdrawn' : 'unapproved-replacement',
      all,
    );
  }
  return result('unresolved', lost ? 'approval-withdrawn' : 'no-approval', all);
}

const days = ({ asOf, recorded = asOf }: Pick<RefreshInput, 'asOf' | 'recorded'>) =>
  isDay(asOf) && isDay(recorded);

/**
 * Each kept question and answer as this reading has it, in the order first given. Records
 * of the same two lines are read as one, with every endorsement any of them names.
 * Nothing is stored or written, and a dismissal is never opened again.
 */
export function refreshFollowups(input: RefreshInput): Refreshed[] {
  if (!days(input)) return [];
  const reading = readingOf(input);
  const groups = new Map<string, Group>();
  input.kept.forEach((one, index) => {
    const key = keptKey(one);
    const group = groups.get(key);
    if (!group) {
      groups.set(key, { records: [index], kept: one });
      return;
    }
    const known = new Set(group.kept.approvals.map(refKey));
    group.records.push(index);
    group.kept = {
      ...group.kept,
      approvals: [
        ...group.kept.approvals,
        ...one.approvals.filter((ref) => known.size !== known.add(refKey(ref)).size),
      ],
      disposition: one.disposition === 'dismissed' ? 'dismissed' : group.kept.disposition,
    };
  });
  return [...groups.values()].map((group) => refresh(reading, group));
}

/**
 * The records to add for a follow-up, as ids. Set aside: one for each answer it shows as
 * holding, with the endorsements of that answer that hold in this reading, and none when
 * it shows no one answer (open, in conflict, or with a replacement to check). Dismissed:
 * one for every line it shows, and one for every answer of its question among `earlier`,
 * the records the host already holds. So the dismissal covers what was set aside before,
 * whatever the follow-up shows of it now.
 */
export function keepFollowup(
  input: Omit<RefreshInput, 'kept'>,
  item: Pick<Followup, 'original' | 'kind' | 'evidence' | 'status'>,
  disposition: Kept['disposition'] = 'deferred',
  earlier: readonly Kept[] = [],
): Kept[] {
  if (!days(input)) return [];
  const reading = readingOf(input);
  const settled = item.status === 'candidate' || item.status === 'resolution';
  const shown = new Set(item.evidence.map(refKey));
  // What was set aside before for this question. It shows no role now, so only a
  // dismissal takes it up.
  const before = earlier
    .filter(
      (one) =>
        one.disposition === 'deferred' &&
        refKey(one.original) === refKey(item.original) &&
        shown.size !== shown.add(refKey(one.answer)).size,
    )
    .map((one) => ({ ...one.answer, role: undefined }));
  return [...item.evidence, ...before].flatMap((answer): Kept[] => {
    const entry = reading.entries.get(refKey(answer));
    const holding = answer.role === 'candidate' || answer.role === 'resolution';
    const answers = entry !== undefined && !NO_ANSWER.has(entry.line.category);
    if (disposition === 'deferred' && !(settled && holding && answers)) return [];
    const approvals = entry
      ? endorsements(reading, entry, [])
          .found.filter((one) => one.state === 'holds')
          .map(pick)
      : [];
    return [
      {
        original: pick(item.original),
        kind: item.kind,
        answer: pick(answer),
        approvals,
        disposition,
      },
    ];
  });
}
