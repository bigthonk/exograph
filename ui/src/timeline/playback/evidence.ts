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
import { reflect, type Reflections } from '../reflections';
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
  /**
   * True where `backdatedOnDay` would hold, but the line is a replacement and not all of what
   * it replaces was read: it may replace a prediction, and its dates would then be a forecast
   * period. Nothing is claimed of backdating then.
   */
  backdatingUnknown: boolean;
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
 * The reads with each shortened line's list of replacements restored, once for all that
 * follows a replacement: the note's own whole list where the read gives one, as
 * `reflections/model.ts` takes it, and else every replacement that the line's list or the
 * note's shortened one names, each once. `short` holds the lines that have no whole list:
 * one more replacement of them may be unknown. `added` says that a shortened list was used.
 */
function restoreLists(reads: readonly ReadResult[]) {
  const key = (read: ReadResult) =>
    'note' in read.loc ? `${read.loc.vault}\n${read.loc.note}` : '';
  const wholeBy = new Map<string, NoteLoc[]>();
  // A list that the server cut is short, and still names replacements: `readEvidence` read
  // their notes for it.
  const partBy = new Map<string, NoteLoc[]>();
  for (const read of reads) {
    for (const entry of read.superseded ?? []) {
      const at = `${key(read)}\n${String(entry.line)}`;
      if (entry.cut) partBy.set(at, [...(partBy.get(at) ?? []), ...entry.by]);
      else wholeBy.set(at, entry.by);
    }
  }
  const short = new Set<ObsLine>();
  let added = false;
  const restored = reads.map((read): ReadResult => {
    if (!('note' in read.loc) || !read.lines?.some((line) => line.cut)) return read;
    const lines = read.lines.map((line): ObsLine => {
      if (!line.cut) return line;
      const number = line.loc.lines?.[0];
      const at = `${key(read)}\n${String(number)}`;
      const whole = number === undefined ? undefined : wholeBy.get(at);
      if (whole) return { ...line, superseded_by: whole };
      const part = number === undefined ? undefined : partBy.get(at);
      if (!part) {
        short.add(line);
        return line;
      }
      added = true;
      const named = [...(line.superseded_by ?? []), ...part];
      const by = new Map(named.map((loc) => [loc.line_id === undefined ? loc : lineKey(loc), loc]));
      const full = { ...line, superseded_by: [...by.values()] };
      short.add(full);
      return full;
    });
    return { ...read, lines };
  });
  return { reads: restored, short, added };
}

/**
 * Classifies every evidence line of `evidence` against the selected historical `day`: the
 * entries of the cards about the note, any other observation line of the note itself, the
 * lines read that replace one of these at any remove, and what the cards hold on such a
 * replacement (its outcomes and what disputes it), whichever note it is in.
 * `all` is `reflect` over everything read. The cards about the note are chosen here, as
 * `about` chooses them for the screen. Where a shortened list of replacements was restored,
 * the cards are worked out once more over the restored lists, for availability alone: what
 * they hold on a line is looked up by the same links that lead to the line.
 * Uses each line's stamp (`written`) only, never effective or observation dates.
 */
export function evidenceAvailability(
  evidence: Evidence,
  all: Reflections,
  vault: string,
  day: string,
): EvidenceAvailability {
  type Entry = Reflections['unlinked'][number];
  // One set of links for the replacements and for what the cards hold on them. `reflect`
  // leaves a shortened list as it is, so a line that only such a list leads to is a
  // prediction to none of the cards of `all`, and its outcome is on none of them.
  const lists = restoreLists(evidence.reads);
  const linked = lists.added ? reflect({ reads: lists.reads, today: all.today }) : all;
  /** As the screen has them, and then as the restored lists make them. */
  const views = linked === all ? [all] : [all, linked];
  const cards = about(all, vault, evidence.path);
  const cardSets = linked === all ? [cards] : [cards, about(linked, vault, evidence.path)];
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

  for (const set of cardSets) {
    for (const card of set.changes) {
      addEntry(card.before, 'Earlier line');
      addEntry(card.after, 'Replacement');
      for (const dispute of card.disputes) addEntry(dispute.entry, 'Dispute');
    }
    for (const card of set.predictions) {
      addEntry(card.prediction, 'Prediction');
      for (const outcome of card.outcomes) addEntry(outcome.entry, 'Outcome');
      for (const aside of card.aside) addEntry(aside.entry, 'Outcome not counted');
      for (const dispute of card.disputes) addEntry(dispute.entry, 'Dispute');
    }
    for (const card of set.open) {
      addEntry(card.prediction, 'Prediction');
      for (const aside of card.aside) addEntry(aside.entry, 'Outcome not counted');
      for (const dispute of card.disputes) addEntry(dispute.entry, 'Dispute');
    }
    for (const card of set.withheld) {
      addEntry(card.before, 'Earlier line');
      if (card.after) addEntry(card.after, 'Replacement');
      for (const dispute of card.disputes) addEntry(dispute.entry, 'Dispute');
    }
    for (const entry of set.unlinked) {
      addEntry(entry, 'Unlinked outcome');
    }
  }

  // Every read note once, with the lists restored above, so standalone items, transitive
  // downstream replacements, and iterative prediction ancestry all share one consistent
  // representation.
  const groups = new Map<string, ReadResult[]>();
  const starts = new Map<string, string | undefined>();
  for (const read of lists.reads) {
    if (!('note' in read.loc)) continue;
    const gkey = `${read.loc.vault}\n${read.loc.note}`;
    groups.set(gkey, [...(groups.get(gkey) ?? []), read]);
    for (const line of read.lines ?? []) {
      if (line.loc.line_id !== undefined && !starts.has(lineKey(line.loc))) {
        starts.set(lineKey(line.loc), line.valid?.from);
      }
    }
  }
  const startOrNull = (loc: NoteLoc) =>
    starts.has(lineKey(loc)) ? (starts.get(lineKey(loc)) ?? null) : undefined;

  const readDraftByKey = new Map<string, Draft>();
  const allNormalizedLines: ObsLine[] = [];
  const mainKey = `${vault}\n${evidence.path}`;
  let mainViewFound = false;
  /** A shortened line has no whole list of its replacements: one more may be unknown. */
  let shortList = false;

  for (const [gkey, group] of groups) {
    const view = buildNote(group);
    const isMain = gkey === mainKey;
    if (isMain && view) mainViewFound = true;
    const cutAt = new Set(
      group.filter((r) => r.cut).map((r) => Math.max(0, ...textByLine(r).keys())),
    );
    const noteTitle = view
      ? view.text.has(1)
        ? view.title
        : view.path
      : isMain
        ? evidence.path
        : '';

    const registerLine = (
      line: ObsLine,
      raw: string | undefined,
      number: number,
      fallbackIndex: number,
    ) => {
      if (lists.short.has(line)) shortList = true;
      allNormalizedLines.push(line);
      const id = line.loc.line_id;
      const key =
        id !== undefined
          ? lineKey(line.loc)
          : number < Number.MAX_SAFE_INTEGER
            ? `${line.loc.vault}\n${line.loc.note}\n#${String(number)}`
            : `${line.loc.vault}\n${line.loc.note}\nunnumbered:#${String(fallbackIndex)}`;
      const draft: Draft = {
        key,
        loc: line.loc,
        title: noteTitle || line.loc.note,
        roles: [line.category],
        line,
        raw,
        dates: { ...line, raw, startOf: startOrNull },
        shortened: line.cut === true || cutAt.has(number),
        lineNumber: number,
      };
      if (id !== undefined && !readDraftByKey.has(key)) readDraftByKey.set(key, draft);
      // Standalone observations of the selected note itself are included even without cards.
      if (
        isMain &&
        line.loc.vault === vault &&
        line.loc.note === evidence.path &&
        !drafts.has(key)
      ) {
        drafts.set(key, draft);
      }
    };

    if (view) {
      for (const row of view.rows) {
        if (row.kind !== 'observation') continue;
        registerLine(row.line, row.raw, row.number, row.number);
      }
    }
    let unnumbered = 0;
    for (const read of group) {
      for (const line of read.lines ?? []) {
        if (line.loc.lines?.[0] === undefined) {
          unnumbered += 1;
          registerLine(line, undefined, Number.MAX_SAFE_INTEGER, unnumbered);
        }
      }
    }
  }

  /** The line as it was normalized above, for one that a card gave. */
  const normal = (line: ObsLine) =>
    line.loc.line_id !== undefined ? (readDraftByKey.get(lineKey(line.loc))?.line ?? line) : line;

  // What the cards of any note read hold on a line: a prediction's outcomes, counted or not,
  // and what disputes it, them, or either side of a replacement. `about` keeps a card for the
  // screen only when it shows a line of the note, so the card of a replacement in another
  // note is not among `cards`. By the restored lists too: they are the links walked below.
  const heldOn = new Map<string, Array<{ entry: Entry; role: string }>>();
  const unreadOn = new Set<string>();
  const hold = (key: string, entry: Entry, role: string) => {
    const held = heldOn.get(key);
    if (held) held.push({ entry, role });
    else heldOn.set(key, [{ entry, role }]);
  };
  for (const view of views) {
    for (const card of view.predictions) {
      for (const outcome of card.outcomes) hold(card.prediction.key, outcome.entry, 'Outcome');
    }
    for (const card of [...view.predictions, ...view.open]) {
      const { key } = card.prediction;
      hold(key, card.prediction, 'Prediction');
      for (const aside of card.aside) hold(key, aside.entry, 'Outcome not counted');
      for (const dispute of card.disputes) hold(key, dispute.entry, 'Dispute');
      if (card.unread) unreadOn.add(key);
    }
    for (const card of [...view.changes, ...view.withheld]) {
      for (const { entry, against } of card.disputes) {
        const side = against === 'before' ? card.before : card.after;
        if (side) hold(side.key, entry, 'Dispute');
      }
    }
  }

  // Walk all transitively reachable same-vault replacements from every displayed item:
  // add any read downstream replacements (even if `about()` dropped their own card) so a
  // later-recorded replacement is never omitted from availability, with what the cards hold
  // on it, and flag any unread hop.
  let hasUnreadDownstream = false;
  const walked = new Set<string>();
  const reached = new Set<string>();
  const reachQueue: ObsLine[] = [...drafts.values()].map(({ line }) => normal(line));
  for (const current of reachQueue) {
    const currentKey = current.loc.line_id !== undefined ? lineKey(current.loc) : undefined;
    if (currentKey !== undefined) {
      if (walked.has(currentKey)) continue;
      walked.add(currentKey);
    }
    for (const loc of current.superseded_by ?? []) {
      if (loc.vault !== current.loc.vault) continue;
      if (loc.line_id === undefined) {
        hasUnreadDownstream = true;
        continue;
      }
      const nextKey = lineKey(loc);
      const nextDraft = readDraftByKey.get(nextKey);
      if (!nextDraft) {
        hasUnreadDownstream = true;
        continue;
      }
      if (!drafts.has(nextKey)) {
        drafts.set(nextKey, { ...nextDraft, roles: ['Replacement'] });
      }
      if (!walked.has(nextKey)) reachQueue.push(nextDraft.line);
      if (reached.has(nextKey)) continue;
      reached.add(nextKey);
      if (unreadOn.has(nextKey)) hasUnreadDownstream = true;
      for (const { entry, role } of heldOn.get(nextKey) ?? []) {
        // A line that comes in here can have replacements of its own.
        if (!drafts.has(entry.key)) reachQueue.push(normal(entry.line));
        addEntry(entry, role);
      }
    }
  }

  /** `seeds`, and every `supersedes` line read that replaces one of them, at any remove. */
  const withReplacements = (seeds: readonly ObsLine[]): Set<ObsLine> => {
    const met = new Set<ObsLine>();
    const queue = [...seeds];
    // Iterative: a long chain of replacements must not reach the depth limit of recursion.
    for (const current of queue) {
      if (met.has(current)) continue;
      met.add(current);
      for (const loc of current.superseded_by ?? []) {
        if (loc.vault !== current.loc.vault || loc.line_id === undefined) continue;
        const next = readDraftByKey.get(lineKey(loc))?.line;
        if (next && next.category === 'supersedes' && !met.has(next)) queue.push(next);
      }
    }
    return met;
  };

  // Prediction ancestry, once, from every known prediction (including predictions without a
  // `line_id` and cut predictions whose replacements were restored above).
  const predictionKeys = new Set<string>();
  const predicted = withReplacements([
    ...allNormalizedLines.filter((line) => line.category === 'prediction'),
    ...cardSets
      .flatMap((set) => [...set.predictions, ...set.open])
      .map((card) => normal(card.prediction.line)),
  ]);
  for (const line of predicted) {
    if (line.loc.line_id !== undefined) predictionKeys.add(lineKey(line.loc));
  }

  // A replacement is a forecast when a line it replaces is one. That is known of it only when
  // every line it replaces was read: each one its pointers name must be a line read that
  // names it in turn, and a shortened replacement may point at more than it shows. Where it
  // is not known, it is not known of the lines that replace that one either.
  const earlierOf = new Map<string, ObsLine[]>();
  for (const line of allNormalizedLines) {
    for (const loc of line.superseded_by ?? []) {
      if (loc.vault !== line.loc.vault || loc.line_id === undefined) continue;
      const earlier = earlierOf.get(lineKey(loc));
      if (earlier) earlier.push(line);
      else earlierOf.set(lineKey(loc), [line]);
    }
  }
  const unresolved = withReplacements(
    allNormalizedLines
      .filter((line) => {
        if (line.category !== 'supersedes') return false;
        const earlier =
          line.loc.line_id === undefined ? [] : (earlierOf.get(lineKey(line.loc)) ?? []);
        const read = (id: string) =>
          earlier.some((e) => e.loc.line_id === undefined || e.loc.line_id === id);
        return (
          line.cut === true ||
          earlier.length === 0 ||
          line.pointers.some((p) => p.type === 'supersedes' && !read(p.line_id))
        );
      })
      .map(normal),
  );

  const validDay = isDay(day);
  const items: EvidenceItem[] = [...drafts.values()].map((draft) => {
    const status: RecordingAvailability = validDay ? stampedBy(draft.line, day) : 'unclear';
    const isPrediction =
      draft.line.category === 'prediction' ||
      (draft.line.loc.line_id !== undefined && predictionKeys.has(lineKey(draft.line.loc))) ||
      draft.roles.includes('Prediction');
    const daysAfter =
      status === 'after' && validDay && isDay(draft.line.written)
        ? daysBetween(day, draft.line.written)
        : undefined;
    const applies =
      status === 'after' && validDay && !isPrediction && effectOn(draft.dates, day) === 'applies';
    const ancestryUnknown = unresolved.has(normal(draft.line));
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
      backdatedOnDay: applies && !ancestryUnknown,
      backdatingUnknown: applies && ancestryUnknown,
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

  const mainReads = groups.get(mainKey) ?? [];
  const hasUnread =
    hasUnreadDownstream ||
    cardSets.some(
      (set) =>
        set.withheld.some((item) => item.why === 'unread') ||
        set.predictions.some((item) => item.unread) ||
        set.open.some((item) => item.unread),
    );
  const mainIncomplete =
    mainReads.length === 0 ||
    !mainViewFound ||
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
    shortList ||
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
        : item.backdatingUnknown
          ? ' Not marked as backdated: what it replaces was not read whole, so its effective dates may be a forecast period.'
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
