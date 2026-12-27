// Which lines of the notes read show a change of position, and which predictions have an
// outcome beside them. Pure functions, no React. The dates are read by the comparison's
// rules (../model): nothing here fills one date from another, and nothing is concluded
// from what the words of a line mean. README.md says what each rule is for.

import type { NoteLoc, ObsLine, ReadResult } from '../../api/generated';
import {
  buildNote,
  isPerson,
  parseLine,
  standing,
  textByLine,
  textParts,
  type Standing,
} from '../../provenance';
import { plainText } from '../../compose/plain';
import { daysBetween, span, stampedBy, type Dates, type Side } from '../model';

/** What stands behind a line, by what the server could find of it. */
export type Support =
  /** A source or code that is there to open. */
  | 'cited'
  /** The marker of an owner's own call, in place of a source. */
  | 'owner'
  /** Everything it cites is out of reach: taken out, renamed, or never there. */
  | 'withdrawn'
  /** It cites nothing. */
  | 'none'
  /** The server cut the line's details, so what it cites may be missing. */
  | 'cut';

/** A line as a card shows it: its record, its text and its note. */
export interface Entry extends Side {
  /** Unique among the lines read: its vault, its note and its line id. */
  key: string;
  /** The note's title, or its path when its first line was not read. */
  title: string;
  dates: Dates;
  /** Whether it is current today, replaced, over or still to come. */
  standing: Standing;
  support: Support;
  /** The cited sources that are not there to open. */
  missing: string[];
  /** The server shortened its text or details: a qualification may be missing. */
  shortened: boolean;
}

/**
 * Whose change it is. `person`: one person stated both lines. `people`: two persons did,
 * one each. `record`: at least one line is not a person's own statement on record, so the
 * change is one of the record and nobody's mind is spoken for.
 */
export type Claim = 'person' | 'people' | 'record';

/** A line that contradicts one of a card's lines, and that no stated line has replaced. */
export interface Dispute {
  entry: Entry;
  /** `earlier-outcome`: one that the outcome on the card has replaced. */
  against: 'before' | 'after' | 'prediction' | 'outcome' | 'earlier-outcome';
}

export interface ChangeCard {
  key: string;
  claim: Claim;
  before: Entry;
  after: Entry;
  /** The place of the replacement, for the comparison's address. */
  afterLoc: NoteLoc;
  disputes: Dispute[];
  /** How many other lines replace the earlier one too, whatever became of them. */
  rivals: number;
}

/** Why a replacement is not shown as a change of position. */
export type WithheldWhy =
  | 'after-not-stated'
  | 'before-not-stated'
  | 'same-words'
  | 'after-unsupported'
  | 'before-unsupported'
  | 'unread';

export interface Withheld {
  key: string;
  before: Entry;
  /** Missing when the replacement was not read. */
  after: Entry | undefined;
  why: WithheldWhy;
  disputes: Dispute[];
}

/** What an outcome line itself says came of a prediction. */
export type Verdict = 'fulfilled' | 'partly' | 'not' | 'unclear';

export interface Outcome {
  entry: Entry;
  /** Null when the line gives none in the form README.md describes. */
  verdict: Verdict | null;
  /** Observed before the period that the prediction names was over. */
  early: boolean;
  /** The dates do not say that the prediction came first. */
  orderUnclear: boolean;
  /** The prediction's stamp is later than the day of the outcome. */
  hindsight: boolean;
}

/** The time a prediction names for itself. `none`: it names none. `unread`: no text. */
export type Period = { from: string; to?: string } | 'none' | 'unread';

export interface PredictionCard {
  key: string;
  prediction: Entry;
  period: Period;
  outcomes: Outcome[];
  /** The one verdict given; `disagree` when two differ, null when none is given. */
  result: Verdict | 'disagree' | null;
  /** A line that replaces a recorded outcome, counted or not, was not read. */
  unread: boolean;
  /** Outcome lines that are not counted. */
  aside: Aside[];
  disputes: Dispute[];
}

/** Why an outcome line is not held against its prediction. */
export type AsideWhy =
  | 'not-stated'
  | 'unsupported'
  | 'undated'
  | 'future'
  | 'recorded-later'
  | 'recording-unknown'
  | 'conditions-unknown'
  | { different: Condition[] }
  | 'before'
  | 'replaced'
  /** The prediction itself has no date to hold it against. */
  | 'no-order';

export interface Aside {
  entry: Entry;
  why: AsideWhy;
}

export interface OpenPrediction {
  key: string;
  prediction: Entry;
  period: Period;
  /** `undated`: nothing says when it was made, so no outcome can be held against it. */
  why: 'no-outcome' | 'none-qualifies' | 'undated';
  /** As for a prediction with an outcome. */
  unread: boolean;
  aside: Aside[];
  disputes: Dispute[];
}

export interface Reflections {
  today: string;
  changes: ChangeCard[];
  predictions: PredictionCard[];
  /** Predictions whose outcome is not known. */
  open: OpenPrediction[];
  /** Replacements that do not show a change of position, and why. */
  withheld: Withheld[];
  /** Outcome lines that name no prediction among the lines read. */
  unlinked: Entry[];
  /** Notes not read whole, as `<vault>/<path>`: something of them can be missing here. */
  incomplete: string[];
}

export interface ReflectionInput {
  /** `read` answers at `detailed`, of any notes, in one or more spans each. */
  reads: readonly ReadResult[];
  /** Inclusive recording cutoff for outcomes, as `YYYY-MM-DD` (`currentDay`). */
  today: string;
}

// ---- the lines read ----

interface Note {
  vault: string;
  path: string;
  /** Undefined when the note's first line was not read: its title is then not known. */
  title: string | undefined;
  /** By line id; identical lines of a note share one, and are one entry. */
  entries: Map<string, Entry>;
}

const keyOf = (loc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>) =>
  `${loc.vault}\n${loc.note}\n${loc.line_id ?? ''}`;

function supportOf(line: ObsLine): Support {
  if (line.sources.some((s) => s.resolved)) return 'cited';
  if (line.anchors.some((a) => a.drift !== 'unresolved')) return 'cited';
  if (line.unsourced !== undefined) return 'owner';
  if (line.cut) return 'cut';
  return line.sources.length + line.anchors.length > 0 ? 'withdrawn' : 'none';
}

/** Whether the spans hold the whole of one version of a note, details included. */
function isWhole(reads: readonly ReadResult[], numbers: Iterable<number>): boolean {
  const sums = new Set(reads.map((r) => ('note' in r.loc ? r.loc.checksum : '')));
  if (sums.size > 1 || reads.some((r) => r.cut || !r.lines || r.lines.some((l) => l.cut)))
    return false;
  const sorted = [...numbers].sort((a, b) => a - b);
  // Without a gap from the first line on, and the span that reaches furthest is the last.
  if (sorted.some((n, i) => n !== i + 1)) return false;
  const lastOf = (r: ReadResult) => Math.max(0, ...textByLine(r).keys());
  return reads.some((r) => !r.truncated && lastOf(r) === sorted.length);
}

/** The notes of `reads`, in path order, and those not read whole. */
function load(reads: readonly ReadResult[], today: string) {
  const groups = new Map<string, ReadResult[]>();
  for (const read of reads) {
    if (!('note' in read.loc)) continue;
    const key = `${read.loc.vault}\n${read.loc.note}`;
    groups.set(key, [...(groups.get(key) ?? []), read]);
  }
  const notes: Note[] = [];
  const incomplete: string[] = [];
  const starts = new Map<string, string | undefined>();
  const startOf = (loc: NoteLoc) => starts.get(keyOf(loc));
  // The comparison tells a replacement with no date from one that was not read.
  const startOrNull = (loc: NoteLoc) =>
    starts.has(keyOf(loc)) ? (startOf(loc) ?? null) : undefined;

  const views = [...groups.values()].flatMap((group) => {
    const view = buildNote(group);
    if (!view?.vault) return [];
    if (!isWhole(group, view.text.keys())) incomplete.push(`${view.vault}/${view.path}`);
    // A text cut to the answer's size ends inside its last line.
    const cutAt = new Set(group.filter((r) => r.cut).map((r) => Math.max(...textByLine(r).keys())));
    const complete = new Map(
      group.flatMap((r) => (r.superseded ?? []).filter((s) => !s.cut).map((s) => [s.line, s.by])),
    );
    return [{ vault: view.vault, view, cutAt, complete }];
  });
  for (const { view } of views) {
    for (const row of view.rows) {
      if (row.kind === 'observation') starts.set(keyOf(row.line.loc), row.line.valid?.from);
    }
  }
  for (const { vault, view, cutAt, complete } of views) {
    const title = view.text.has(1) ? view.title : undefined;
    const entries = new Map<string, Entry>();
    for (const row of view.rows) {
      if (row.kind !== 'observation') continue;
      const id = row.line.loc.line_id;
      if (id === undefined || entries.has(id)) continue;
      // A cut line's list of replacements can be short; the note's own list is whole.
      const by = row.line.cut ? complete.get(row.number) : undefined;
      const line = by ? { ...row.line, superseded_by: by } : row.line;
      const { raw } = row;
      entries.set(id, {
        key: keyOf(line.loc),
        line,
        raw,
        title: title ?? view.path,
        dates: { ...line, raw, startOf: startOrNull },
        standing: standing(line, today, { raw, startOf }),
        support: supportOf(line),
        missing: [...new Set(line.sources.filter((s) => !s.resolved).map((s) => s.target))],
        shortened: line.cut === true || cutAt.has(row.number),
      });
    }
    notes.push({ vault, path: view.path, title, entries });
  }
  notes.sort((a, b) => (keyOf({ ...a, note: a.path }) < keyOf({ ...b, note: b.path }) ? -1 : 1));
  return { notes, incomplete: incomplete.sort() };
}

/**
 * The line a pointer means, as the server resolves one: the note by path, by path without
 * `.md`, by title, then by file name; and of several notes with that name, the first in
 * path order that holds the line. A note whose title is not known, since its first line was
 * not read, is a last resort for older lines. A measurement needs the name too.
 */
function resolve(notes: readonly Note[], vault: string, name: string, id: string, outcome?: Entry) {
  const holding = notes.filter((n) => n.vault === vault && n.entries.has(id));
  const bare = (path: string) => path.replace(/\.md$/, '');
  const found =
    holding.find((n) => n.path === name) ??
    holding.find((n) => bare(n.path) === name) ??
    holding.find((n) => n.title === name) ??
    holding.find((n) => bare(n.path).split('/').pop() === name) ??
    holding.find((n) => {
      if (n.title !== undefined) return false;
      if (!outcome) return true;
      const target = n.entries.get(id);
      return target && [outcome, target].every((e) => Object.keys(conditionsOf(e)).length === 0);
    });
  return found?.entries.get(id);
}

/** The lines the text of `entry` points at, outside its citations and its code. */
function pointed(notes: readonly Note[], entry: Entry): Entry[] {
  if (entry.raw === undefined) return [];
  const found = textParts(parseLine(entry.raw).body).flatMap((part) => {
    if (part.kind !== 'link') return [];
    const link = /^(.*)#\^([0-9a-f]{12})$/.exec((part.target.split('|')[0] ?? '').trim());
    if (!link?.[2]) return [];
    return resolve(notes, entry.line.loc.vault, (link[1] ?? '').trim(), link[2], entry) ?? [];
  });
  return [...new Set(found)];
}

// ---- changes of position ----

/** A person's own statement: they wrote the line, an author record says so, and it is `#stated`. */
function isOwnStatement({ line: { author, provenance } }: Entry): boolean {
  return (
    provenance === 'stated' &&
    author.kind === 'human' &&
    author.origin === 'record' &&
    isPerson(author.actor)
  );
}

function claimOf(before: Entry, after: Entry): Claim {
  if (!isOwnStatement(before) || !isOwnStatement(after)) return 'record';
  return before.line.author.actor === after.line.author.actor ? 'person' : 'people';
}

/** Nothing known to stand behind it can be opened; what the server cut is not known. */
const unsupported = ({ support }: Entry) => support !== 'cited' && support !== 'owner';

/** Whether both lines say the same, and only their dates, author or evidence differ. */
function sameWords(a: Entry, b: Entry): boolean {
  if (a.raw === undefined || b.raw === undefined || a.shortened || b.shortened) return false;
  return plainText(a.raw) === plainText(b.raw);
}

/** A stated line with something behind it: the person whose own it is, or evidence. */
function isStatement(entry: Entry): boolean {
  return entry.line.provenance === 'stated' && (isOwnStatement(entry) || !unsupported(entry));
}

function whyWithheld(before: Entry, after: Entry): WithheldWhy | undefined {
  if (after.line.provenance !== 'stated') return 'after-not-stated';
  if (before.line.provenance !== 'stated') return 'before-not-stated';
  if (sameWords(before, after)) return 'same-words';
  // A person's own statement is evidence of what that person holds, whatever became of
  // the source it cites. Any other line has only its source.
  if (!isOwnStatement(after) && unsupported(after)) return 'after-unsupported';
  if (!isOwnStatement(before) && unsupported(before)) return 'before-unsupported';
  return undefined;
}

// ---- predictions ----

const FIELDS = ['operation', 'scope', 'revision'] as const;
type Condition = (typeof FIELDS)[number];
/** Absent when not given. Null when the line gives no single usable value. */
type Conditions = Partial<Record<Condition, string | null>>;

/** Only explicit fields in the words of this line, never names in links or citations. */
export function conditionsOf({ raw, shortened }: Entry): Conditions {
  const fields: Conditions = {};
  if (!raw?.includes('=')) return fields;
  for (const part of textParts(parseLine(raw).body)) {
    if (part.kind !== 'text') continue;
    for (const word of part.text.split(' ')) {
      const field = FIELDS.find((key) => word.startsWith(`${key}=`));
      if (!field) continue;
      const value = word.slice(field.length + 1).replace(/,$/, '');
      const valid = /^[\w./:-]+$/.test(value) && !/^unknown$/i.test(value);
      fields[field] = !shortened && valid && !(field in fields) ? value : null;
    }
  }
  return fields;
}

function compareConditions(expected: Conditions, measured: Conditions): AsideWhy | undefined {
  const different = FIELDS.filter(
    (key) => expected[key] && measured[key] && expected[key] !== measured[key],
  );
  if (different.length) return { different };
  for (const key of FIELDS) {
    if (expected[key] === null || expected[key] !== measured[key]) return 'conditions-unknown';
  }
  return undefined;
}

const VERDICTS: ReadonlyMap<string, Verdict> = new Map([
  ['fulfilled', 'fulfilled'],
  ['partly fulfilled', 'partly'],
  ['partially fulfilled', 'partly'],
  ['not fulfilled', 'not'],
  ['unclear', 'unclear'],
]);

/** The verdict a line begins with: `partly fulfilled: 31 crates`. Never read from more. */
export function verdictOf(raw: string | undefined): Verdict | null {
  const word = /^([a-z]+(?: [a-z]+)?)\s*:/i.exec(raw === undefined ? '' : parseLine(raw).body)?.[1];
  return VERDICTS.get(word?.toLowerCase() ?? '') ?? null;
}

function periodOf(entry: Entry): Period {
  if (entry.raw === undefined) return 'unread';
  return parseLine(entry.raw).effective ?? 'none';
}

/** The day a prediction was made: when it was said, else when it was written down. */
function madeOn({ line }: Entry) {
  return span(line.date) ?? span(line.written);
}

/** The day of an outcome: when it was observed, else from when it holds, else its stamp. */
function outcomeDay({ line }: Entry) {
  return span(line.date) ?? span(line.valid?.from) ?? span(line.written);
}

function isEarly(period: Period, last: string): boolean {
  if (typeof period === 'string') return false;
  const from = span(period.from)?.first ?? period.from;
  if (period.to === undefined) return last < from;
  // The end is the first day after the period: its last day is not early.
  return (daysBetween(last, span(period.to)?.first) ?? 0) > 1;
}

function whyAside(
  entry: Entry,
  made: { first: string },
  today: string,
  expected: Conditions | undefined,
): AsideWhy | undefined {
  if (!expected) return 'conditions-unknown';
  const conditions = compareConditions(expected, conditionsOf(entry));
  if (conditions) return conditions;
  const day = outcomeDay(entry);
  if (entry.line.provenance !== 'stated') return 'not-stated';
  if (unsupported(entry)) return 'unsupported';
  if (!day) return 'undated';
  if (day.first > today) return 'future';
  if (day.last < made.first) return 'before';
  const stamp = stampedBy(entry.line, today);
  if (stamp === 'after') return 'recorded-later';
  // An unread correction can still be listed by its effective date. It gives no verdict.
  if (stamp !== 'by' && entry.raw !== undefined) return 'recording-unknown';
  return undefined;
}

// ---- all of it ----

/** The first day a line is about, for the order of the cards; '' when it names none. */
function dayOf({ line }: Entry): string {
  return (span(line.valid?.from) ?? span(line.date) ?? span(line.written))?.first ?? '';
}

function newestFirst<T extends { key: string }>(cards: T[], day: (card: T) => string): T[] {
  return cards.sort((a, b) => {
    const [x, y] = [day(a), day(b)];
    if (x !== y) return x > y ? -1 : 1;
    return a.key < b.key ? -1 : 1;
  });
}

export function reflect({ reads, today }: ReflectionInput): Reflections {
  const { notes, incomplete } = load(reads, today);
  const all = notes.flatMap((n) => [...n.entries.values()]);
  const byKey = new Map(all.map((entry) => [entry.key, entry]));

  /** The replacements of a line, each once. A pointer resolves only within its vault. */
  const replacements = ({ line }: Entry) => {
    const named = (line.superseded_by ?? []).filter(
      (by) => by.vault === line.loc.vault && by.line_id !== undefined,
    );
    return [...new Map(named.map((loc) => [keyOf(loc), loc])).values()];
  };

  // What contradicts a line and still stands: its own dates are not over, and no line that
  // counts has replaced it. An inference settles no disagreement, nor does a line without
  // evidence or one that was not read.
  const settled = (entry: Entry) =>
    entry.standing.state === 'ended' ||
    (entry.standing.state === 'replaced' &&
      replacements(entry).some((loc) => {
        const by = byKey.get(keyOf(loc));
        return by !== undefined && isStatement(by) && by.standing.state !== 'later';
      }));
  const against = new Map<string, Entry[]>();
  for (const entry of all) {
    if (settled(entry)) continue;
    for (const p of entry.line.pointers) {
      if (p.type !== 'contradicts' || !p.resolved) continue;
      const { vault } = entry.line.loc;
      // The server resolved it, so a line read with this id is meant even when the name
      // is not one that can be matched here.
      const target = resolve(notes, vault, p.target.trim(), p.line_id);
      const targets = target
        ? [target]
        : all.filter((e) => e.line.loc.vault === vault && e.line.loc.line_id === p.line_id);
      for (const { key } of targets) {
        const known = against.get(key) ?? [];
        if (!known.includes(entry)) against.set(key, [...known, entry]);
      }
    }
  }
  const disputesOf = (entry: Entry, side: Dispute['against']): Dispute[] =>
    (against.get(entry.key) ?? []).map((e) => ({ entry: e, against: side }));

  const changes: ChangeCard[] = [];
  const withheld: Withheld[] = [];
  /** The lines each line replaces. */
  const replaced = new Map<string, Entry[]>();
  for (const before of all) {
    const locs = replacements(before);
    for (const afterLoc of locs) {
      const after = byKey.get(keyOf(afterLoc));
      const key = `${before.key}\n${keyOf(afterLoc)}`;
      if (!after) {
        // One card for all of them: there is nothing to tell them apart by.
        if (!withheld.some((w) => w.before === before && w.why === 'unread')) {
          const disputes = disputesOf(before, 'before');
          withheld.push({ key, before, after, why: 'unread', disputes });
        }
        continue;
      }
      replaced.set(after.key, [...(replaced.get(after.key) ?? []), before]);
      const why = whyWithheld(before, after);
      const disputes = [...disputesOf(before, 'before'), ...disputesOf(after, 'after')];
      if (why) {
        withheld.push({ key, before, after, why, disputes });
        continue;
      }
      changes.push({
        key,
        claim: claimOf(before, after),
        before,
        after,
        afterLoc,
        disputes,
        rivals: locs.length - 1,
      });
    }
  }

  /** A prediction, or a line that replaced one: the only lines an outcome can be about. */
  const isPrediction = (entry: Entry, met = new Set<Entry>()): boolean => {
    if (entry.line.category === 'prediction') return true;
    if (entry.line.category !== 'supersedes' || met.has(entry)) return false;
    met.add(entry);
    return (replaced.get(entry.key) ?? []).some((earlier) => isPrediction(earlier, met));
  };

  /** What stands today in place of a line, with every line on the way there. */
  const current = (entry: Entry, trail: Entry[] = []): { entry: Entry; trail: Entry[] }[] => {
    if (trail.includes(entry)) return [];
    const way = [...trail, entry];
    // A later link cannot count yet. An imprecise or missing stamp on an earlier
    // line does not prevent a dated correction from supplying its own verdict.
    if (entry.standing.state !== 'replaced' || stampedBy(entry.line, today) === 'after')
      return [{ entry, trail: way }];
    // Validity alone can backdate a correction. Until its stamp, keep the earlier
    // measurement. An unread replacement still prevents us from assuming it stands.
    const locs = replacements(entry);
    if (locs.length === 0) return [];
    const next = locs
      .map((loc) => byKey.get(keyOf(loc)))
      .filter(
        (by) => !by || (by.standing.state !== 'later' && stampedBy(by.line, today) !== 'after'),
      );
    if (next.length === 0) return [{ entry, trail: way }];
    return next.flatMap((by) => (by ? current(by, way) : []));
  };

  /** Whether a line that replaces one of `entries`, at any remove, was not read. */
  const hasUnread = (entries: readonly Entry[]): boolean => {
    const met = new Set(entries);
    // The set grows while it is walked, so each line reached is looked at once.
    for (const entry of met) {
      for (const loc of replacements(entry)) {
        const by = byKey.get(keyOf(loc));
        if (!by) return true;
        if (by.standing.state !== 'later') met.add(by);
      }
    }
    return false;
  };

  const about = new Map<string, Entry[]>();
  const unlinked: Entry[] = [];
  for (const entry of all) {
    if (entry.line.category !== 'outcome') continue;
    const targets = pointed(notes, entry).filter((e) => isPrediction(e));
    if (targets.length === 0) unlinked.push(entry);
    for (const { key } of targets) about.set(key, [...(about.get(key) ?? []), entry]);
  }

  const predictions: PredictionCard[] = [];
  const open: OpenPrediction[] = [];
  for (const prediction of all) {
    const told = about.get(prediction.key) ?? [];
    if (prediction.line.category !== 'prediction' && told.length === 0) continue;
    const { key } = prediction;
    const made = madeOn(prediction);
    const period = periodOf(prediction);
    const expected =
      prediction.shortened || prediction.raw === undefined ? undefined : conditionsOf(prediction);
    const outcomes = new Map<string, Outcome>();
    const unread = hasUnread(told);
    const aside: Aside[] = [];
    const disputes = disputesOf(prediction, 'prediction');
    for (const first of told) {
      const heads = current(first);
      if (heads.length === 0) aside.push({ entry: first, why: 'replaced' });
      for (const { entry, trail } of heads) {
        const why = made ? whyAside(entry, made, today, expected) : 'no-order';
        const day = outcomeDay(entry);
        if (why && !aside.some((a) => a.entry === entry)) aside.push({ entry, why });
        if (!made || !day || why) continue;
        for (const line of trail) {
          // Only the last line of the way is on the card.
          const side = line === entry ? 'outcome' : 'earlier-outcome';
          for (const dispute of disputesOf(line, side)) {
            const { entry: by } = dispute;
            if (disputes.some((d) => d.entry === by && d.against === side)) continue;
            disputes.push(dispute);
          }
        }
        const stamp = span(prediction.line.written);
        outcomes.set(entry.key, {
          entry,
          verdict: entry.shortened ? null : verdictOf(entry.raw),
          early: isEarly(period, day.last),
          orderUnclear: day.first <= made.last,
          hindsight: stamp !== undefined && stamp.first > day.last,
        });
      }
    }
    if (outcomes.size === 0) {
      const why = !made ? 'undated' : told.length > 0 ? 'none-qualifies' : 'no-outcome';
      open.push({ key, prediction, period, why, unread, aside, disputes });
      continue;
    }
    const list = [...outcomes.values()];
    const verdicts = new Set(list.flatMap((o) => o.verdict ?? []));
    const [only = null] = verdicts;
    predictions.push({
      key,
      prediction,
      period,
      outcomes: list,
      result: verdicts.size > 1 ? 'disagree' : only,
      unread,
      aside,
      disputes,
    });
  }

  return {
    today,
    changes: newestFirst(changes, (c) => dayOf(c.after)),
    predictions: newestFirst(predictions, (c) =>
      c.outcomes.map((o) => outcomeDay(o.entry)?.first ?? '').reduce((a, b) => (a > b ? a : b)),
    ),
    open: newestFirst(open, (c) => madeOn(c.prediction)?.first ?? ''),
    withheld: newestFirst(withheld, (w) => dayOf(w.after ?? w.before)),
    unlinked,
    incomplete,
  };
}
