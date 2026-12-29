// The records of a reading, made ready to count: cut to the vaults the viewer reads,
// each line once, and each with the span of time it can have been written in. A line of
// a person's has only a day, in the server's time zone; what a day cannot settle stays
// undecided instead of being guessed.

import type { CodeLoc, CommitLoc, LinkEnd, NoteLoc, ObsLine } from '../../api/generated';
import type {
  Cited,
  FeedName,
  NoteRef,
  PlaceRef,
  Reason,
  Role,
  Snapshot,
  Span,
  Unread,
  ValueInput,
} from './types';

export type Answer = 'yes' | 'no' | 'unsure';

const SEP = '\u0000';

export function noteKey(place: NoteRef): string {
  return `${place.vault}${SEP}${place.note}`;
}

export function placeKey(place: PlaceRef): string {
  return `${noteKey(place)}${SEP}${place.line_id ?? ''}`;
}

export function isNote(end: LinkEnd): end is NoteLoc {
  return 'note' in end;
}

export function isCode(end: LinkEnd): end is CodeLoc | CommitLoc {
  return 'commit' in end;
}

// ---- time ----

/** When something happened: at some moment from `from` to `to`, in milliseconds. */
export interface Moment {
  from: number;
  to: number;
}

const HOUR = 3_600_000;
const RFC3339 = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;

/** The time an RFC 3339 text names, or undefined. */
export function timeOf(text: string): number | undefined {
  if (!RFC3339.test(text)) return undefined;
  const t = Date.parse(text);
  return Number.isNaN(t) ? undefined : t;
}

/**
 * The span of a stamp's `YYYY`, `YYYY-MM` or `YYYY-MM-DD`. The server writes its local
 * day, so the span reaches from the day's start in UTC+14 to its end in UTC-12.
 */
export function momentOfDay(text: string | undefined): Moment | undefined {
  const m = /^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$/.exec(text ?? '');
  if (!m) return undefined;
  const year = Number(m[1]);
  const month = m[2] === undefined ? undefined : Number(m[2]) - 1;
  const day = m[3] === undefined ? undefined : Number(m[3]);
  const start = Date.UTC(year, month ?? 0, day ?? 1);
  const end =
    month === undefined
      ? Date.UTC(year + 1, 0, 1)
      : day === undefined
        ? Date.UTC(year, month + 1, 1)
        : Date.UTC(year, month, day + 1);
  return { from: start - 14 * HOUR, to: end + 12 * HOUR - 1 };
}

export function isBefore(a: Moment, b: Moment): Answer {
  if (a.to < b.from) return 'yes';
  return a.from >= b.to ? 'no' : 'unsure';
}

export interface Window {
  since: number;
  until: number;
}

export function isWithin(when: Moment, window: Window): Answer {
  if (when.to <= window.since || when.from > window.until) return 'no';
  // A line with no date was still written before it was read.
  const begun = when.from > window.since || window.since === -Infinity;
  return begun && when.to <= window.until ? 'yes' : 'unsure';
}

// ---- coverage ----

/** What a feed can say about the window: nothing, or something with these reservations. */
export interface Coverage {
  usable: boolean;
  reasons: Reason[];
}

export function coverageOf(
  name: FeedName,
  feed: Span<unknown> | Snapshot<unknown> | Unread | undefined,
  window: Window,
): Coverage {
  if (feed === undefined || feed.state === 'unread') {
    const why = feed?.why ?? 'not-asked';
    return { usable: false, reasons: [{ kind: 'unread', feed: name, why }] };
  }
  const reasons: Reason[] = (feed.gaps ?? []).map((gap) => ({ kind: 'gap', feed: name, gap }));
  const start = 'since' in feed ? feed.since : undefined;
  const end = 'until' in feed ? feed.until : feed.at;
  const from = start === undefined ? -Infinity : timeOf(start);
  const to = timeOf(end);
  // A bounded first page can end before we get to the requested day. Older calls
  // remain unchecked, so the reading is incomplete and the figure is unknown.
  if (
    name === 'calls' &&
    from !== undefined &&
    to !== undefined &&
    from <= to &&
    from > window.until &&
    feed.gaps?.includes('more')
  ) {
    return { usable: true, reasons: [...reasons, { kind: 'outside', feed: name }] };
  }
  if (
    from === undefined ||
    to === undefined ||
    from >= window.until ||
    to <= window.since ||
    from > to
  ) {
    return { usable: false, reasons: [{ kind: 'outside', feed: name }] };
  }
  if (start !== undefined && from > window.since) {
    reasons.push({ kind: 'starts', feed: name, at: start });
  }
  if (to < window.until) reasons.push({ kind: 'ends', feed: name, at: end });
  return { usable: true, reasons };
}

// ---- lines ----

/** One observation line, once, however often it was read or written again. */
export interface Line {
  key: string;
  place: Required<PlaceRef>;
  obs: ObsLine;
  /** The session that wrote it; undefined for a line no recorded write made. */
  session: string | undefined;
  when: Moment;
  /** Activity gives the time of its write; else only the day of its stamp is known. */
  exact: boolean;
}

/** `8c41d2e09a7b.3` → `8c41d2e09a7b`. */
export function sessionOf(writeId: string | undefined): string | undefined {
  const dot = writeId?.lastIndexOf('.') ?? -1;
  return dot > 0 ? writeId?.slice(0, dot) : undefined;
}

function orderInSession(writeId: string | undefined): number {
  return Number(writeId?.slice(writeId.lastIndexOf('.') + 1));
}

/** Whether `a` was written before `b`; the writes of one session are numbered. */
export function precedesWrite(
  a: { session?: string | undefined; write_id?: string | undefined; when: Moment },
  b: { session?: string | undefined; write_id?: string | undefined; when: Moment },
): Answer {
  if (a.session !== undefined && a.session === b.session) {
    const ao = orderInSession(a.write_id);
    const bo = orderInSession(b.write_id);
    if (Number.isFinite(ao) && Number.isFinite(bo)) return ao < bo ? 'yes' : 'no';
  }
  return isBefore(a.when, b.when);
}

/** Whether `a` was written before `b`; the writes of one session are numbered. */
export function precedes(a: Line, b: Line): Answer {
  return precedesWrite(
    { session: a.session, write_id: a.obs.write_id, when: a.when },
    { session: b.session, write_id: b.obs.write_id, when: b.when },
  );
}

/** One visible session write to a note, preserved before line deduplication. */
export interface NoteWrite {
  session: string;
  write_id: string;
  when: Moment;
  cut?: boolean;
}

export interface Lines {
  get: (place: PlaceRef) => Line | undefined;
  /** All distinct observations at `place` that could be its first writing (none is known to precede them), conditioned on `min(to)` and sorted deterministically. */
  earliestOf: (place: PlaceRef) => readonly Line[];
  /** All distinct observations at `place` matching any `write_id` in `writeIds`, conditioned on their minimum upper bound and sorted deterministically. */
  matchingWritesOf: (place: PlaceRef, writeIds: ReadonlySet<string>) => readonly Line[];
  of: (note: NoteRef) => readonly Line[];
  /** Every visible session write to `note`, including repeated observations and lines without `line_id`. */
  writesOf: (note: NoteRef) => readonly NoteWrite[];
  /** Visible session-stamped observations on `note` lacking `loc.line_id`. */
  noteOnlyObsOf: (note: NoteRef) => readonly NoteWrite[];
  /** Non-human or cut observations on `note` with missing `write_id`, including lines without `line_id`. */
  unidentifiedOf: (note: NoteRef) => readonly Moment[];
  all: readonly Line[];
}

/** The viewer's vaults, as a test. */
export function reads(input: ValueInput): (vault: string | undefined) => boolean {
  const vaults = new Set(input.readable);
  return (vault) => vault !== undefined && vaults.has(vault);
}

/** The time a reading covers, when it left nothing out. */
function wholeSpan(feed: Span<unknown>): Window | undefined {
  const since = timeOf(feed.since);
  const until = timeOf(feed.until);
  if (since === undefined || until === undefined || (feed.gaps ?? []).length > 0) return undefined;
  return { since, until };
}

function lineSignature(line: Line): string {
  return [
    line.obs.write_id ?? '',
    String(line.when.from),
    String(line.when.to),
    line.obs.author.kind,
    line.obs.author.actor,
    line.obs.cut || line.obs.loc.cut ? '1' : '0',
    line.obs.category,
  ].join(SEP);
}

/** What is known of when one write was made, and by which session. */
export interface WriteView {
  session?: string | undefined;
  write_id?: string | undefined;
  when: Moment;
}

/**
 * Those of `all` that can be the first: no other is known to precede them, by the numbers
 * of one session's writes or else by time.
 */
export function firstWrites<T extends WriteView>(all: readonly T[]): T[] {
  const firsts = all.filter((w) => !all.some((o) => precedesWrite(o, w) === 'yes'));
  if (firsts.length > 0 || all.length === 0) return firsts;
  // Numbers and times that contradict each other can rule every write out. Time alone
  // always leaves one.
  const minTo = Math.min(...all.map((w) => w.when.to));
  return all.filter((w) => w.when.from <= minTo);
}

function possibleFirst(all: readonly Line[]): Line[] {
  if (all.length === 0) return [];
  let minTo = Infinity;
  for (const line of all) {
    if (line.when.to < minTo) minTo = line.when.to;
  }
  // An observation can be the first writing iff none is known to precede it: within one
  // session by the numbers of its writes, across sessions iff `when.from <= minTo`.
  // Conditioned on being the first writing, its moment cannot exceed `minTo`.
  const firsts = firstWrites(
    all.map((line) => ({
      line,
      session: line.session,
      write_id: line.obs.write_id,
      when: line.when,
    })),
  );
  const candidates: Line[] = [];
  for (const { line } of firsts) {
    const to = Math.min(line.when.to, minTo);
    const conditioned: Line =
      to === line.when.to
        ? line
        : { ...line, when: { from: line.when.from, to: Math.max(line.when.from, to) } };
    candidates.push(conditioned);
  }
  return candidates.sort((a, b) =>
    lineSignature(a) < lineSignature(b) ? -1 : lineSignature(a) > lineSignature(b) ? 1 : 0,
  );
}

export function linesOf(input: ValueInput): Lines {
  const byKey = new Map<string, Line>();
  const allByKey = new Map<string, Map<string, Line>>();
  const byNote = new Map<string, Line[]>();
  const writesByNote = new Map<string, Map<string, NoteWrite>>();
  const noteOnlyObsByNote = new Map<string, Map<string, NoteWrite>>();
  const unidentifiedByNote = new Map<string, Moment[]>();
  const addWriteTo = (
    target: Map<string, Map<string, NoteWrite>>,
    note: NoteRef,
    entry: NoteWrite,
  ) => {
    const key = noteKey(note);
    const map = target.get(key) ?? new Map<string, NoteWrite>();
    const existing = map.get(entry.write_id);
    if (!existing || entry.when.to < existing.when.to) {
      map.set(entry.write_id, {
        ...entry,
        ...(existing?.cut || entry.cut ? { cut: true } : {}),
      });
    } else if (entry.cut && !existing.cut) {
      map.set(entry.write_id, { ...existing, cut: true });
    }
    target.set(key, map);
  };
  const can = reads(input);
  if (input.writes.state === 'read') {
    for (const write of input.writes.records) {
      if (!can(write.vault)) continue;
      const session = sessionOf(write.write_id);
      const t = timeOf(write.t);
      if (session !== undefined && t !== undefined) {
        addWriteTo(
          writesByNote,
          { vault: write.vault, note: write.note },
          { session, write_id: write.write_id, when: { from: t, to: t + 999 } },
        );
      }
    }
  }
  if (input.lines.state === 'read') {
    const at = timeOf(input.lines.at) ?? Infinity;
    const times = new Map<string, number>();
    if (input.writes.state === 'read') {
      for (const write of input.writes.records) {
        const t = timeOf(write.t);
        if (t !== undefined) times.set(`${write.vault}${SEP}${write.write_id}`, t);
      }
    }
    // Activity lists every agent's write of the time it covers. An agent's line that a
    // whole reading does not list was written before it.
    const listed = input.writes.state === 'read' ? wholeSpan(input.writes) : undefined;
    for (const obs of input.lines.records) {
      const { vault, note, line_id } = obs.loc;
      if (!can(vault)) continue;
      const exact = times.get(`${vault}${SEP}${obs.write_id ?? ''}`);
      // The write log keeps whole seconds.
      const span =
        exact === undefined
          ? (momentOfDay(obs.written) ?? { from: -Infinity, to: Infinity })
          : { from: exact, to: exact + 999 };
      // What was read had been written.
      const agents = obs.author.kind === 'ai' || obs.author.kind === 'mixed';
      let to = Math.min(span.to, at);
      if (exact === undefined && agents && obs.write_id !== undefined && listed !== undefined) {
        if (span.from < listed.since && to <= listed.until) to = Math.min(to, listed.since);
      }
      const when = { from: span.from, to: Math.max(span.from, to) };
      const session = sessionOf(obs.write_id);
      const cut = Boolean(obs.cut || obs.loc.cut);
      // Record note-level ownership BEFORE filtering out observations without `line_id`.
      if (session !== undefined && obs.write_id !== undefined) {
        const entry: NoteWrite = {
          session,
          write_id: obs.write_id,
          when,
          ...(cut ? { cut: true } : {}),
        };
        addWriteTo(writesByNote, { vault, note }, entry);
        if (line_id === undefined) addWriteTo(noteOnlyObsByNote, { vault, note }, entry);
      } else if (obs.author.kind !== 'human' || cut) {
        const nKey = noteKey({ vault, note });
        const list = unidentifiedByNote.get(nKey) ?? [];
        list.push(when);
        unidentifiedByNote.set(nKey, list);
      }
      if (line_id === undefined) continue;
      const place = { vault, note, line_id };
      const line: Line = {
        key: placeKey(place),
        place,
        obs,
        session,
        when,
        exact: exact !== undefined,
      };
      const bucket = allByKey.get(line.key) ?? new Map<string, Line>();
      bucket.set(lineSignature(line), line);
      allByKey.set(line.key, bucket);
      // The same words written again to a note share an id: the first writing stands, by
      // the latest moment each can have been made. Overlapping possible first writings are
      // all kept in `allByKey` / `earliestOf` so eligibility checks stay permutation-invariant.
      const known = byKey.get(line.key);
      if (
        !known ||
        when.to < known.when.to ||
        (when.to === known.when.to && lineSignature(line) < lineSignature(known))
      ) {
        byKey.set(line.key, line);
      }
    }
    for (const line of byKey.values()) {
      const key = noteKey(line.place);
      const list = byNote.get(key);
      if (list) list.push(line);
      else byNote.set(key, [line]);
    }
  }
  return {
    get: (place) => byKey.get(placeKey(place)),
    earliestOf: (place) => possibleFirst([...(allByKey.get(placeKey(place))?.values() ?? [])]),
    matchingWritesOf: (place, writeIds) =>
      possibleFirst(
        [...(allByKey.get(placeKey(place))?.values() ?? [])].filter(
          (l) => l.obs.write_id !== undefined && writeIds.has(l.obs.write_id),
        ),
      ),
    of: (note) => byNote.get(noteKey(note)) ?? [],
    writesOf: (note) => [...(writesByNote.get(noteKey(note))?.values() ?? [])],
    noteOnlyObsOf: (note) => [...(noteOnlyObsByNote.get(noteKey(note))?.values() ?? [])],
    unidentifiedOf: (note) => unidentifiedByNote.get(noteKey(note)) ?? [],
    all: [...byKey.values()],
  };
}

export function citeLine(role: Role, line: Line): Cited {
  const { write_id, written } = line.obs;
  const t = line.exact ? new Date(line.when.from).toISOString() : written;
  return {
    kind: 'place',
    role,
    ...line.place,
    ...(t === undefined ? {} : { t }),
    ...(write_id === undefined ? {} : { write_id }),
  };
}

// ---- edges out of lines ----

/** What one writing of a line shows by itself. */
export interface OwnEdges {
  /** The notes the writer of this writing had been served. */
  served: ReadonlySet<string>;
  /** The ends of the relation edges out of this writing. */
  relations: ReadonlyArray<{ name: string; to: PlaceRef }>;
}

export interface Edges {
  /** The ends of the relation edges out of a line id, in whichever writing of the line. */
  relations: (line: Line) => ReadonlyArray<{ name: string; to: PlaceRef }>;
  /**
   * The notes the writer of any writing of the line had been served. Not what this
   * writing was served: `ofWrite` says that.
   */
  served: (line: Line) => ReadonlySet<string>;
  /**
   * The edges out of this writing of the line alone. The same words written again share a
   * `line_id`, and what one of the writes was served or names says nothing of another:
   * whoever judges one write reads its edges here.
   */
  ofWrite: (line: Line) => OwnEdges;
  /** The code the line is anchored to. */
  code: (line: Line) => ReadonlyArray<CodeLoc | CommitLoc>;
  /** Every relation edge of this name whose two ends are lines. */
  between: (name: string) => ReadonlyArray<{ from: PlaceRef; to: PlaceRef }>;
}

function placeOf(loc: NoteLoc): PlaceRef {
  const { vault, note, line_id } = loc;
  return line_id === undefined ? { vault, note } : { vault, note, line_id };
}

/**
 * Whether an edge out of a line id leaves this writing of it. `links` and `read` both say
 * at which lines of the note they found a line, so within one version of the note the
 * lines decide. An edge or a line that gives none, or two versions of the note, leave the
 * `line_id` alone to go by: the edge is then taken as said of every writing of the line.
 */
function leaves(from: NoteLoc, line: Line): boolean {
  const at = line.obs.loc;
  if (from.lines === undefined || at.lines === undefined) return true;
  if (from.checksum && at.checksum && from.checksum !== at.checksum) return true;
  return from.lines[0] === at.lines[0] && from.lines[1] === at.lines[1];
}

interface PlacedEdge {
  from: NoteLoc;
  /** An evidence edge: the note that was served. */
  served?: string;
  relation?: { name: string; to: PlaceRef };
}

export function edgesOf(input: ValueInput): Edges {
  const relations = new Map<string, Map<string, { name: string; to: PlaceRef }>>();
  const served = new Map<string, Set<string>>();
  /** Each relation and evidence edge out of a line id, with where `links` found its line. */
  const placed = new Map<string, PlacedEdge[]>();
  const place = (key: string, edge: PlacedEdge) => {
    const list = placed.get(key);
    if (list) list.push(edge);
    else placed.set(key, [edge]);
  };
  const code = new Map<string, Map<string, CodeLoc | CommitLoc>>();
  const between = new Map<string, Map<string, { from: PlaceRef; to: PlaceRef }>>();
  if (input.links.state === 'read') {
    const can = reads(input);
    for (const link of input.links.records) {
      if (!isNote(link.from) || !can(link.from.vault) || link.from.line_id === undefined) continue;
      const from = placeOf(link.from);
      const key = placeKey(from);
      if (isNote(link.to)) {
        if (!can(link.to.vault)) continue;
        const to = placeOf(link.to);
        if (link.kind === 'evidence') {
          const set = served.get(key) ?? new Set();
          served.set(key, set.add(noteKey(to)));
          place(key, { from: link.from, served: noteKey(to) });
        } else if (link.kind === 'relation' && link.name !== undefined) {
          const map = relations.get(key) ?? new Map<string, { name: string; to: PlaceRef }>();
          relations.set(key, map.set(`${link.name}${SEP}${placeKey(to)}`, { name: link.name, to }));
          place(key, { from: link.from, relation: { name: link.name, to } });
          if (to.line_id !== undefined) {
            const pairs =
              between.get(link.name) ?? new Map<string, { from: PlaceRef; to: PlaceRef }>();
            between.set(link.name, pairs.set(`${key}${SEP}${placeKey(to)}`, { from, to }));
          }
        }
      } else if (link.kind === 'anchor' && isCode(link.to)) {
        const map = code.get(key) ?? new Map<string, CodeLoc | CommitLoc>();
        code.set(key, map.set(JSON.stringify(link.to), link.to));
      }
    }
  }
  return {
    relations: (line) => [...(relations.get(line.key)?.values() ?? [])],
    served: (line) => served.get(line.key) ?? new Set(),
    ofWrite: (line) => {
      const notes = new Set<string>();
      const named = new Map<string, { name: string; to: PlaceRef }>();
      for (const edge of placed.get(line.key) ?? []) {
        if (!leaves(edge.from, line)) continue;
        if (edge.served !== undefined) notes.add(edge.served);
        if (edge.relation) {
          named.set(`${edge.relation.name}${SEP}${placeKey(edge.relation.to)}`, edge.relation);
        }
      }
      return { served: notes, relations: [...named.values()] };
    },
    code: (line) => [...(code.get(line.key)?.values() ?? [])],
    between: (name) => [...(between.get(name)?.values() ?? [])],
  };
}
