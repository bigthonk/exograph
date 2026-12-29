// What a note's reversals and predictions rest on: a `read` of the note, its `links`, and a
// `read` of the few notes that can hold the other half of one (a replacement, an objection, an
// outcome), for the cards of ../reflections. Asked for only when the reader opens it.

import { ApiError, type ApiClient } from '../../api/client';
import type { Link, NoteLoc, ObsLine, ReadResult } from '../../api/generated';
import { plainText } from '../../compose/plain';
import { buildNote, isSource, textByLine } from '../../provenance';
import {
  dayCount,
  daysBetween,
  effectOn,
  isDay,
  span,
  stampedBy,
  type Dates,
  type Stamped,
} from '../model';
import type { Reflections } from '../reflections';
import { count } from './words';

/** The most lines one `read` gives. */
const MAX_LINES = 2000;
/** What the server answers for a vault or a note that the viewer cannot read. */
const REFUSED: ReadonlySet<number> = new Set([403, 404]);
/** The most links asked for. */
const MAX_LINKS = 200;
/** The most other notes read for one note. */
export const MAX_LINKED = 8;

export interface EvidenceNote {
  vault: string;
  path: string;
  title: string;
}

export interface Evidence {
  /** The note first, then the notes linked with it that could be read. */
  reads: ReadResult[];
  /** The note's own path, as the server names it. */
  path: string;
  /** Linked notes that were not asked for, to keep to `MAX_LINKED`. */
  skipped: number;
  /** Linked notes that could not be read. */
  failed: number;
  /** Not every note linked with it is known. */
  unsure: boolean;
}

function pathOf(read: ReadResult): string | undefined {
  return 'note' in read.loc ? read.loc.note : undefined;
}

/**
 * Reads `note`, then the notes that replace a line of it, and those linked with it either way
 * as the vault is now: an outcome points at its prediction, and not the other way round.
 * Rejects when the note itself cannot be read, when `signal` stops, and when the viewer is
 * signed out. Another call that fails is counted. `onRefused` hears of each refusal at once,
 * also when nobody waits for the rest: it may be the first sign that the vault closed.
 */
export async function readEvidence(
  api: Pick<ApiClient, 'call'>,
  note: EvidenceNote,
  signal: AbortSignal,
  onRefused: () => void,
): Promise<Evidence> {
  const { vault } = note;
  const heard = (error: unknown) => {
    if (error instanceof ApiError && REFUSED.has(error.status)) onRefused();
    throw error;
  };
  /** Null for a call the evidence can do without. */
  const spare = (error: unknown) => {
    signal.throwIfAborted();
    if (error instanceof ApiError && error.unauthorized) throw error;
    return null;
  };
  const read = (path: string) =>
    api
      .call('read', { vault, note: path, verbosity: 'detailed', max_lines: MAX_LINES }, { signal })
      .catch(heard);
  const [main, links] = await Promise.all([
    read(note.path),
    api
      .call(
        'links',
        { vault, note: note.path, direction: 'both', kind: ['relation'], limit: MAX_LINKS },
        { signal },
      )
      .catch(heard)
      .catch(spare),
  ]);
  signal.throwIfAborted();
  const path = pathOf(main) ?? note.path;
  const here = (end: Link['from']) => ('note' in end && end.vault === vault ? end.note : null);
  // Whatever replaced a line first: without it there is no card at all. Then what points at
  // the note, such as an outcome, and last what the note points at. Paths, never titles.
  const by = [
    ...(main.lines ?? []).flatMap((line) => line.superseded_by ?? []),
    ...(main.superseded ?? []).flatMap((entry) => entry.by),
  ].map(here);
  const edges = links?.edges ?? [];
  const inward = edges.filter(({ to }) => here(to) === path).map(({ from }) => here(from));
  const outward = edges.filter(({ from }) => here(from) === path).map(({ to }) => here(to));
  const others = [...new Set([...by, ...inward, ...outward])].flatMap((other) =>
    other === null || other === path || isSource(other) ? [] : [other],
  );
  const answers = await Promise.all(
    others.slice(0, MAX_LINKED).map((other) => read(other).catch(spare)),
  );
  signal.throwIfAborted();
  return {
    reads: [main, ...answers.flatMap((answer) => answer ?? [])],
    path,
    skipped: Math.max(0, others.length - MAX_LINKED),
    failed: answers.filter((answer) => answer === null).length,
    unsure: links === null || links.more || links.cut === true,
  };
}

/** The cards that show a line of the note: the linked notes have changes of their own. */
export function about(all: Reflections, vault: string, path: string): Reflections {
  type Entry = Reflections['unlinked'][number];
  const of = (...entries: ReadonlyArray<Entry | undefined>) =>
    entries.some((entry) => entry?.line.loc.vault === vault && entry.line.loc.note === path);
  const objects = (disputes: ReadonlyArray<{ entry: Entry }>) => disputes.map((d) => d.entry);
  return {
    ...all,
    changes: all.changes.filter((c) => of(c.before, c.after, ...objects(c.disputes))),
    predictions: all.predictions.filter((c) =>
      of(
        c.prediction,
        ...c.outcomes.map((o) => o.entry),
        ...c.aside.map((a) => a.entry),
        ...objects(c.disputes),
      ),
    ),
    open: all.open.filter((c) =>
      of(c.prediction, ...c.aside.map((a) => a.entry), ...objects(c.disputes)),
    ),
    withheld: all.withheld.filter((c) => of(c.before, c.after, ...objects(c.disputes))),
    unlinked: all.unlinked.filter((entry) => of(entry)),
  };
}

/** Whether there is no card, and no outcome without its prediction, to show. */
export function isEmpty(r: Reflections): boolean {
  const cards = [r.changes, r.predictions, r.open, r.withheld, r.unlinked];
  return cards.every((list) => list.length === 0);
}

/**
 * How an evidence line's stamp compares with the selected historical day.
 * Never inferred from effective (`valid`) or observation (`date`) dates.
 */
export type RecordingAvailability = Stamped;

export interface EvidenceItem {
  key: string;
  loc: NoteLoc;
  /** The note's title, or its path when its first line was not read. */
  title: string;
  /** Roles in the reflection cards (e.g. Earlier line, Replacement, Dispute), or the line's category. */
  roles: string[];
  line: ObsLine;
  raw: string | undefined;
  /** Plain words of the line when read; undefined when unread. */
  words: string | undefined;
  dates: Dates;
  shortened: boolean;
  status: RecordingAvailability;
  /** True when the line is a prediction or replaces one, so `@effective` is a forecast period. */
  isPrediction: boolean;
  /** Whole days after the selected day when `status === 'after'` and both dates are exact days. */
  daysAfter: number | undefined;
  /** True when the line applies on the selected day by effective dates even though its stamp is later. */
  backdatedOnDay: boolean;
  /** 1-based line number in the note when known, for deterministic ordering. */
  lineNumber: number;
}

export interface EvidenceAvailability {
  day: string;
  validDay: boolean;
  /** Items whose stamp is strictly after `day`. */
  after: EvidenceItem[];
  /** Items with no stamp, an unparseable stamp, or a coarse stamp spanning `day`. */
  unknown: EvidenceItem[];
  /** Items whose stamp is on or before `day`. */
  by: EvidenceItem[];
  /** Whether any part of the note or its linked evidence was not read whole. */
  incomplete: boolean;
  /** Whether a card references an unread replacement line. */
  hasUnread: boolean;
  total: number;
}

const lineKey = (loc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>) =>
  `${loc.vault}\n${loc.note}\n${loc.line_id ?? ''}`;

/**
 * Classifies every evidence line shown for `evidence` (reflection card entries about the note
 * plus any other observation lines of the note itself) against the selected historical `day`.
 * Uses each line's stamp (`written`) only, never effective or observation dates.
 */
export function evidenceAvailability(
  evidence: Evidence,
  cards: Reflections,
  vault: string,
  day: string,
): EvidenceAvailability {
  type Entry = Reflections['unlinked'][number];
  interface Draft {
    key: string;
    loc: NoteLoc;
    title: string;
    roles: string[];
    line: ObsLine;
    raw: string | undefined;
    dates: Dates;
    shortened: boolean;
    lineNumber: number;
  }

  const drafts = new Map<string, Draft>();
  const addEntry = (entry: Entry, role: string) => {
    const existing = drafts.get(entry.key);
    if (existing) {
      if (!existing.roles.includes(role)) existing.roles.push(role);
      return;
    }
    drafts.set(entry.key, {
      key: entry.key,
      loc: entry.line.loc,
      title: entry.title,
      roles: [role],
      line: entry.line,
      raw: entry.raw,
      dates: entry.dates,
      shortened: entry.shortened,
      lineNumber: entry.line.loc.lines?.[0] ?? Number.MAX_SAFE_INTEGER,
    });
  };

  for (const card of cards.changes) {
    addEntry(card.before, 'Earlier line');
    addEntry(card.after, 'Replacement');
    for (const dispute of card.disputes) addEntry(dispute.entry, 'Dispute');
  }
  for (const card of cards.predictions) {
    addEntry(card.prediction, 'Prediction');
    for (const outcome of card.outcomes) addEntry(outcome.entry, 'Outcome');
    for (const aside of card.aside) addEntry(aside.entry, 'Outcome not counted');
    for (const dispute of card.disputes) addEntry(dispute.entry, 'Dispute');
  }
  for (const card of cards.open) {
    addEntry(card.prediction, 'Prediction');
    for (const aside of card.aside) addEntry(aside.entry, 'Outcome not counted');
    for (const dispute of card.disputes) addEntry(dispute.entry, 'Dispute');
  }
  for (const card of cards.withheld) {
    addEntry(card.before, 'Earlier line');
    if (card.after) addEntry(card.after, 'Replacement');
    for (const dispute of card.disputes) addEntry(dispute.entry, 'Dispute');
  }
  for (const entry of cards.unlinked) {
    addEntry(entry, 'Unlinked outcome');
  }

  // Track all read lines (with cut replacement lists restored from `read.superseded`, as
  // `reflections/model.ts` does) and their replacement graph across `evidence.reads`,
  // independent of `about()` card filtering, so prediction replacements and transitive unread
  // replacements are classified consistently from any starting note.
  const starts = new Map<string, string | undefined>();
  const readByKey = new Map<string, ObsLine>();
  const replacedBy = new Map<string, ObsLine[]>();
  for (const read of evidence.reads) {
    const completeBy = new Map(
      (read.superseded ?? []).filter((s) => !s.cut).map((s) => [s.line, s.by]),
    );
    for (const rawLine of read.lines ?? []) {
      const lineNum = rawLine.loc.lines?.[0];
      const restored = rawLine.cut && lineNum !== undefined ? completeBy.get(lineNum) : undefined;
      const line = restored ? { ...rawLine, superseded_by: restored } : rawLine;
      if (line.loc.line_id === undefined) continue;
      const key = lineKey(line.loc);
      if (readByKey.has(key)) continue;
      readByKey.set(key, line);
      starts.set(key, line.valid?.from);
    }
  }
  for (const before of readByKey.values()) {
    for (const loc of before.superseded_by ?? []) {
      if (loc.vault !== before.loc.vault || loc.line_id === undefined) continue;
      const byKey = lineKey(loc);
      const list = replacedBy.get(byKey) ?? [];
      if (!list.includes(before)) replacedBy.set(byKey, [...list, before]);
    }
  }
  const isPredictionLine = (line: ObsLine, seen = new Set<string>()): boolean => {
    if (line.category === 'prediction') return true;
    if (line.category !== 'supersedes' || line.loc.line_id === undefined) return false;
    const key = lineKey(line.loc);
    if (seen.has(key)) return false;
    seen.add(key);
    return (replacedBy.get(key) ?? []).some((earlier) => isPredictionLine(earlier, seen));
  };
  const mainReads = evidence.reads.filter(
    (read) => 'note' in read.loc && read.loc.vault === vault && read.loc.note === evidence.path,
  );
  const startOrNull = (loc: NoteLoc) =>
    starts.has(lineKey(loc)) ? (starts.get(lineKey(loc)) ?? null) : undefined;

  const view = buildNote(mainReads);
  const cutAt = new Set(
    mainReads.filter((r) => r.cut).map((r) => Math.max(0, ...textByLine(r).keys())),
  );
  const complete = new Map(
    mainReads.flatMap((r) => (r.superseded ?? []).filter((s) => !s.cut).map((s) => [s.line, s.by])),
  );
  const title = view?.text.has(1) ? view.title : evidence.path;
  const addStandalone = (
    rawLine: ObsLine,
    raw: string | undefined,
    number: number,
    fallbackIndex: number,
  ) => {
    if (rawLine.loc.vault !== vault || rawLine.loc.note !== evidence.path) return;
    const key =
      rawLine.loc.line_id !== undefined
        ? lineKey(rawLine.loc)
        : number < Number.MAX_SAFE_INTEGER
          ? `${vault}\n${evidence.path}\n#${String(number)}`
          : `${vault}\n${evidence.path}\nunnumbered:#${String(fallbackIndex)}`;
    if (drafts.has(key)) return;
    const by = rawLine.cut && number < Number.MAX_SAFE_INTEGER ? complete.get(number) : undefined;
    const line = by ? { ...rawLine, superseded_by: by } : rawLine;
    drafts.set(key, {
      key,
      loc: line.loc,
      title,
      roles: [line.category],
      line,
      raw,
      dates: { ...line, raw, startOf: startOrNull },
      shortened: line.cut === true || cutAt.has(number),
      lineNumber: number,
    });
  };
  if (view) {
    for (const row of view.rows) {
      if (row.kind !== 'observation') continue;
      addStandalone(row.line, row.raw, row.number, row.number);
    }
  }
  let unnumbered = 0;
  for (const read of mainReads) {
    for (const line of read.lines ?? []) {
      if (line.loc.lines?.[0] === undefined) {
        unnumbered += 1;
        addStandalone(line, undefined, Number.MAX_SAFE_INTEGER, unnumbered);
      }
    }
  }

  const validDay = isDay(day);
  const items: EvidenceItem[] = [...drafts.values()].map((draft) => {
    const status: RecordingAvailability = validDay ? stampedBy(draft.line, day) : 'unclear';
    const isPrediction = isPredictionLine(draft.line) || draft.roles.includes('Prediction');
    const daysAfter =
      status === 'after' && validDay && isDay(draft.line.written)
        ? daysBetween(day, draft.line.written)
        : undefined;
    const backdatedOnDay =
      status === 'after' && validDay && !isPrediction && effectOn(draft.dates, day) === 'applies';
    return {
      key: draft.key,
      loc: draft.loc,
      title: draft.title,
      roles: draft.roles,
      line: draft.line,
      raw: draft.raw,
      words: draft.raw === undefined ? undefined : plainText(draft.raw),
      dates: draft.dates,
      shortened: draft.shortened,
      status,
      isPrediction,
      daysAfter,
      backdatedOnDay,
      lineNumber: draft.lineNumber,
    };
  });

  const placeOrder = (a: EvidenceItem, b: EvidenceItem) => {
    const aMain = a.loc.note === evidence.path ? 0 : 1;
    const bMain = b.loc.note === evidence.path ? 0 : 1;
    if (aMain !== bMain) return aMain - bMain;
    if (a.loc.note !== b.loc.note) return a.loc.note < b.loc.note ? -1 : 1;
    if (a.lineNumber !== b.lineNumber) return a.lineNumber - b.lineNumber;
    return a.key < b.key ? -1 : a.key > b.key ? 1 : 0;
  };
  const byStampThenPlace = (a: EvidenceItem, b: EvidenceItem) => {
    const aSpan = span(a.line.written);
    const bSpan = span(b.line.written);
    const aFirst = aSpan?.first ?? a.line.written ?? '';
    const bFirst = bSpan?.first ?? b.line.written ?? '';
    if (aFirst !== bFirst) return aFirst < bFirst ? -1 : 1;
    const aLast = aSpan?.last ?? a.line.written ?? '';
    const bLast = bSpan?.last ?? b.line.written ?? '';
    if (aLast !== bLast) return aLast < bLast ? -1 : 1;
    return placeOrder(a, b);
  };

  const after = items.filter((item) => item.status === 'after').sort(byStampThenPlace);
  const unknown = items
    .filter((item) => item.status === 'unknown' || item.status === 'unclear')
    .sort(placeOrder);
  const by = items.filter((item) => item.status === 'by').sort(byStampThenPlace);

  // Walk all transitively reachable same-vault replacements from every displayed item,
  // using the normalized `readByKey` entries, so an unread replacement two or more hops away
  // still marks the evidence incomplete.
  const hasUnreadDownstream = (() => {
    const seen = new Set<string>();
    const queue: ObsLine[] = [...drafts.values()].map(({ line }) =>
      line.loc.line_id !== undefined ? (readByKey.get(lineKey(line.loc)) ?? line) : line,
    );
    for (const current of queue) {
      const currentKey = current.loc.line_id !== undefined ? lineKey(current.loc) : undefined;
      if (currentKey !== undefined) {
        if (seen.has(currentKey)) continue;
        seen.add(currentKey);
      }
      for (const loc of current.superseded_by ?? []) {
        if (loc.vault !== current.loc.vault) continue;
        if (loc.line_id === undefined) return true;
        const nextKey = lineKey(loc);
        const next = readByKey.get(nextKey);
        if (!next) return true;
        if (!seen.has(nextKey)) queue.push(next);
      }
    }
    return false;
  })();
  const hasUnread =
    hasUnreadDownstream ||
    cards.withheld.some((item) => item.why === 'unread') ||
    cards.predictions.some((item) => item.unread) ||
    cards.open.some((item) => item.unread);
  const mainIncomplete =
    mainReads.length === 0 ||
    view === undefined ||
    mainReads.some(
      (read) => !read.lines || read.cut === true || read.lines.some((line) => line.cut === true),
    ) ||
    !mainReads.some((read) => !read.truncated);
  const incomplete =
    cards.incomplete.length > 0 ||
    mainIncomplete ||
    evidence.unsure ||
    evidence.skipped > 0 ||
    evidence.failed > 0 ||
    hasUnread;

  return {
    day,
    validDay,
    after,
    unknown,
    by,
    incomplete,
    hasUnread,
    total: items.length,
  };
}

/** Plain-language explanation of one item's stamp relative to the selected historical day. */
export function itemRecordingText(item: EvidenceItem, day: string): string {
  const { written } = item.line;
  // `isDay` narrows `day` to `never` in the false branch since `day` is typed `string`.
  const selected: string = day;
  if (!isDay(day)) {
    return written === undefined
      ? 'No stamp on this line; recording time is unknown.'
      : `Stamp ${written}; cannot be compared with ${selected}.`;
  }
  switch (item.status) {
    case 'after': {
      const gap =
        item.daysAfter === undefined ? `after ${day}` : `${dayCount(item.daysAfter)} after ${day}`;
      const backdated = item.backdatedOnDay
        ? ` Applies on ${day} by effective dates (backdated).`
        : '';
      return `Stamped ${written ?? ''} (${gap}).${backdated}`;
    }
    case 'by':
      return `Stamped ${written ?? ''} (on or before ${day}).`;
    case 'unknown':
      return `No stamp on this line: unknown whether recorded by ${day}. Effective and observation dates do not establish recording time.`;
    case 'unclear':
      return span(written) !== undefined
        ? `Stamp ${written ?? ''} spans ${day}: unknown whether recorded on or before ${day} or after.`
        : `Stamp ${written ?? ''} cannot be placed against ${day}: recording time is unknown.`;
  }
}

/**
 * One-paragraph summary of evidence availability for `day`, explicitly distinguishing missing
 * or incomplete data and unknown recording times from a negative result.
 */
export function availabilitySummary({
  day,
  validDay,
  after,
  unknown,
  by,
  incomplete,
  total,
}: EvidenceAvailability): string {
  if (!validDay) {
    return `Selected day ${day} is not a calendar day, so recording times cannot be compared against it.`;
  }
  if (total === 0) {
    return incomplete
      ? `No observation lines were read, and this evidence is incomplete. Missing data does not show whether evidence became available after ${day}.`
      : `No observation lines were found in what was read of this note.`;
  }
  if (after.length > 0) {
    const parts = [
      `${count(after.length, 'item')} stamped after ${day}`,
      ...(unknown.length > 0
        ? [`${count(unknown.length, 'item')} with unknown recording time`]
        : []),
      ...(by.length > 0 ? [`${count(by.length, 'item')} stamped on or before ${day}`] : []),
    ];
    const missing = incomplete
      ? ` Some evidence was not read whole, so more items from after ${day} or with unknown recording time may be missing.`
      : '';
    return `${parts.join('; ')}.${missing}`;
  }
  if (unknown.length > 0 && incomplete) {
    return `No read item is stamped after ${day}, but recording time is unknown for ${count(unknown.length, 'item')} and some evidence was not read whole. This does not rule out evidence from after ${day}.`;
  }
  if (unknown.length > 0) {
    return `No read item is stamped after ${day}, but recording time is unknown for ${count(unknown.length, 'item')}, so whether ${unknown.length === 1 ? 'it' : 'they'} became available after ${day} is not known.`;
  }
  if (incomplete) {
    return by.length === 1
      ? `The 1 read item is not stamped after ${day}, but some evidence was not read whole, so later-recorded items or items with unknown recording time may be missing.`
      : `None of the ${count(by.length, 'read item')} is stamped after ${day}, but some evidence was not read whole, so later-recorded items or items with unknown recording time may be missing.`;
  }
  return by.length === 1
    ? `The 1 read item carries a stamp on or before ${day}; none is stamped after ${day}.`
    : `All ${count(by.length, 'read item')} carry stamps on or before ${day}; none is stamped after ${day}.`;
}
