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

/** What is known of when one write was made, and by which session. */
export interface WriteView {
  session?: string | undefined;
  write_id?: string | undefined;
  when: Moment;
}

/** Whether `a` was written before `b`; the writes of one session are numbered. */
export function precedesWrite(a: WriteView, b: WriteView): Answer {
  if (a.session !== undefined && a.session === b.session) {
    const ao = orderInSession(a.write_id);
    const bo = orderInSession(b.write_id);
    if (Number.isFinite(ao) && Number.isFinite(bo)) return ao < bo ? 'yes' : 'no';
  }
  return isBefore(a.when, b.when);
}

export function precedes(a: Line, b: Line): Answer {
  return precedesWrite(viewOf(a), viewOf(b));
}

function viewOf(line: Line): WriteView {
  return { session: line.session, write_id: line.obs.write_id, when: line.when };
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

/**
 * One writing of a line. The same words written again to a note share a `line_id`, so a
 * line can have several, and what one of them was served or names says nothing of another.
 */
export interface Writing extends WriteView {
  place: Required<PlaceRef>;
  /** What `read` returned for it. Without it only the write log lists the write. */
  line?: Line;
  /**
   * Where `read` found it, in which version of the note. Absent when the read gave no
   * lines or no checksum, or when two writes stand at the same lines: then nothing says
   * which writing an edge out of the line id leaves.
   */
  at?: { checksum: string; lines: readonly [number, number] };
}

/** Something written to a note: an observation `read` returned, or a write the log lists. */
export interface NoteEntry extends WriteView {
  /** `read` returned it. Else only the log lists the write, and its lines may be gone. */
  read: boolean;
  /** The server shortened it: it can rule a use out, and confirms none. */
  cut: boolean;
  /**
   * A person's line that no write made has no session to compare. A shortened line is not
   * taken for one: its write may be what the server left out.
   */
  byHand: boolean;
  /** The observation, when it has a `line_id`. */
  line?: Line;
}

export interface Lines {
  /** The first writing of the line, by the latest moment each can have been made. */
  get: (place: PlaceRef) => Line | undefined;
  of: (note: NoteRef) => readonly Line[];
  all: readonly Line[];
  /** Every writing of the line on record, in an order the input's order does not change. */
  writingsOf: (place: PlaceRef) => readonly Writing[];
  /**
   * Everything on record that was written to the note, lines without a `line_id` too, in
   * an order the input's order does not change.
   */
  inNote: (note: NoteRef) => readonly NoteEntry[];
}

/** The viewer's vaults, as a test. */
export function reads(input: ValueInput): (vault: string | undefined) => boolean {
  const vaults = new Set(input.readable);
  return (vault) => vault !== undefined && vaults.has(vault);
}

// Date.parse drops everything after milliseconds. Compare all the fractional digits
// as well, ignoring trailing zeroes so equivalent RFC 3339 times still agree.
function fraction(text: string): string {
  return (/\.(\d+)/.exec(text)?.[1] ?? '').replace(/0+$/, '');
}

/** A partial reading (Knowledge reuse) may label later answers with the opening
 * cutoff. Only a whole reading bounds the time of an observation, and only a whole
 * log at that same instant can date an unlisted write before the start of the log.
 */
function readingBounds(input: ValueInput, lines: Snapshot<unknown>) {
  const at = timeOf(lines.at);
  if (at === undefined || lines.gaps?.length) return { by: Infinity, since: undefined };
  const { window, writes } = input;
  const digits = fraction(lines.at);
  // Keep a later read on the far side of the cutoff even within one millisecond.
  const by = at === timeOf(window.until) && digits > fraction(window.until) ? at + 1 : at;
  const since =
    writes.state === 'read' &&
    !writes.gaps?.length &&
    at === timeOf(writes.until) &&
    digits === fraction(writes.until)
      ? timeOf(writes.since)
      : undefined;
  return { by, since };
}

export function isCut(obs: ObsLine): boolean {
  return Boolean(obs.cut || obs.loc.cut);
}

function push<K, V>(map: Map<K, V[]>, key: K, value: V) {
  const list = map.get(key);
  if (list) list.push(value);
  else map.set(key, [value]);
}

function sortedBy<T>(list: readonly T[], text: (item: T) => string): T[] {
  const keyed = list.map((item) => [text(item), item] as const);
  return keyed.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)).map(([, item]) => item);
}

export function linesOf(input: ValueInput): Lines {
  const byKey = new Map<string, Line>();
  const byNote = new Map<string, Line[]>();
  const writings = new Map<string, Writing[]>();
  const entries = new Map<string, NoteEntry[]>();
  const can = reads(input);
  const times = new Map<string, number>();
  // Activity gives whole seconds. Its query cutoff cannot shorten one: only the
  // destinations already on the Write log page were known to exist when it opened.
  const until = timeOf(input.window.until) ?? Infinity;
  const preloaded = new Set(
    input.destinationWrites?.map((w) => `${placeKey(w)}${SEP}${w.write_id}`),
  );
  const listedAt = (t: number, place: PlaceRef, id: string): Moment => ({
    from: t,
    to:
      t <= until && preloaded.has(`${placeKey(place)}${SEP}${id}`)
        ? Math.min(t + 999, until)
        : t + 999,
  });
  if (input.lines.state === 'read') {
    const { by, since } = readingBounds(input, input.lines);
    if (input.writes.state === 'read') {
      for (const write of input.writes.records) {
        const t = timeOf(write.t);
        if (t !== undefined) times.set(`${write.vault}${SEP}${write.write_id}`, t);
      }
    }
    for (const obs of input.lines.records) {
      const { vault, note, line_id } = obs.loc;
      if (!can(vault)) continue;
      const exact = times.get(`${vault}${SEP}${obs.write_id ?? ''}`);
      const span =
        exact === undefined
          ? (momentOfDay(obs.written) ?? { from: -Infinity, to: Infinity })
          : listedAt(exact, obs.loc, obs.write_id ?? '');
      // What was read had been written.
      const agents = obs.author.kind === 'ai' || obs.author.kind === 'mixed';
      let to = Math.min(span.to, by);
      if (exact === undefined && agents && obs.write_id !== undefined && since !== undefined) {
        if (span.from < since) to = Math.min(to, since);
      }
      const when = { from: span.from, to: Math.max(span.from, to) };
      const session = sessionOf(obs.write_id);
      const entry: NoteEntry = {
        session,
        write_id: obs.write_id,
        when,
        read: true,
        cut: isCut(obs),
        byHand: session === undefined && !isCut(obs) && obs.author.kind === 'human',
      };
      push(entries, noteKey({ vault, note }), entry);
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
      entry.line = line;
      const { checksum, lines } = obs.loc;
      push(writings, line.key, {
        ...viewOf(line),
        place,
        line,
        ...(checksum && lines ? { at: { checksum, lines } } : {}),
      });
      // The same words written again to a note share an id: the first writing stands, by
      // the latest moment each can have been made.
      const known = byKey.get(line.key);
      if (!known || when.to < known.when.to) byKey.set(line.key, line);
    }
    for (const line of byKey.values()) push(byNote, noteKey(line.place), line);
  }
  // A write the log lists and `read` did not return is still on record.
  if (input.writes.state === 'read') {
    for (const write of input.writes.records) {
      const session = sessionOf(write.write_id);
      const t = timeOf(write.t);
      if (!can(write.vault) || session === undefined || t === undefined) continue;
      const view = { session, write_id: write.write_id };
      // An entry of its own only when `read` returned nothing of the write to this note.
      const known = entries.get(noteKey(write)) ?? [];
      if (!known.some((e) => e.read && e.write_id === write.write_id)) {
        push(entries, noteKey(write), {
          ...view,
          when: listedAt(t, write, write.write_id),
          read: false,
          cut: false,
          byHand: false,
        });
      }
      for (const { line_id } of write.lines) {
        const place = { vault: write.vault, note: write.note, line_id };
        const known = writings.get(placeKey(place)) ?? [];
        if (!known.some((w) => w.write_id === write.write_id)) {
          push(writings, placeKey(place), {
            ...view,
            place,
            when: listedAt(t, place, write.write_id),
          });
        }
      }
    }
  }
  const where = ({ at }: Writing) => (at ? `${at.checksum}${SEP}${at.lines.join(SEP)}` : '');
  const sign = (w: Writing) =>
    [
      w.write_id,
      where(w),
      String(w.when.from),
      String(w.when.to),
      JSON.stringify(w.line?.obs),
    ].join(SEP);
  for (const [key, list] of writings) {
    // Two writes at the same lines of one version: the lines no longer say which is which.
    const placed = list.map(({ at, ...w }) =>
      at && list.every((o) => o.write_id === w.write_id || where(o) !== where({ ...w, at }))
        ? { ...w, at }
        : w,
    );
    writings.set(key, sortedBy([...new Map(placed.map((w) => [sign(w), w])).values()], sign));
  }
  for (const [key, list] of entries) {
    const order = (e: NoteEntry) =>
      [e.write_id, e.line?.key, String(e.when.from), String(e.when.to), String(e.read)].join(SEP);
    entries.set(key, sortedBy(list, order));
  }
  return {
    get: (place) => byKey.get(placeKey(place)),
    of: (note) => byNote.get(noteKey(note)) ?? [],
    all: [...byKey.values()],
    writingsOf: (place) => writings.get(placeKey(place)) ?? [],
    inNote: (note) => entries.get(noteKey(note)) ?? [],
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

/** One relation or evidence edge out of a line id, with where `links` found its line. */
export interface Out {
  from: NoteLoc;
  /** An evidence edge: the note that was served. */
  served?: string;
  relation?: { name: string; to: PlaceRef };
}

export interface Edges {
  /** The ends of the relation edges out of a line id, in whichever writing of the line. */
  relations: (line: Line) => ReadonlyArray<{ name: string; to: PlaceRef }>;
  /** The notes the writer of any writing of the line had been served. */
  served: (line: Line) => ReadonlySet<string>;
  /** The code the line is anchored to. */
  code: (line: Line) => ReadonlyArray<CodeLoc | CommitLoc>;
  /** Every relation edge of this name whose two ends are lines. */
  between: (name: string) => ReadonlyArray<{ from: PlaceRef; to: PlaceRef }>;
  /** Each relation and evidence edge out of a line id. `leaves` says which writing it is of. */
  out: (place: PlaceRef) => readonly Out[];
  /** The relation edges out of a note that name no line of it. */
  unplaced: ReadonlyArray<{ from: NoteRef; name: string; to: PlaceRef }>;
}

function placeOf(loc: NoteLoc): PlaceRef {
  const { vault, note, line_id } = loc;
  return line_id === undefined ? { vault, note } : { vault, note, line_id };
}

/**
 * Whether an edge out of a line id leaves this writing of the line. This is the one place
 * that says so, and it has three answers. `links` and `read` each give the version of the
 * note they saw and the lines they found the line at: in one version the lines decide.
 * Two versions, a missing checksum or missing lines, and a writing that was not read leave
 * it unknown, which is never taken for yes or for no.
 */
export function leaves(from: NoteLoc, writing: Writing): Answer {
  const { at } = writing;
  if (!at || !from.lines || !from.checksum || from.checksum !== at.checksum) return 'unsure';
  return from.lines[0] === at.lines[0] && from.lines[1] === at.lines[1] ? 'yes' : 'no';
}

export function edgesOf(input: ValueInput): Edges {
  const relations = new Map<string, Map<string, { name: string; to: PlaceRef }>>();
  const served = new Map<string, Set<string>>();
  const out = new Map<string, Out[]>();
  const unplaced: Array<{ from: NoteRef; name: string; to: PlaceRef }> = [];
  const code = new Map<string, Map<string, CodeLoc | CommitLoc>>();
  const between = new Map<string, Map<string, { from: PlaceRef; to: PlaceRef }>>();
  if (input.links.state === 'read') {
    const can = reads(input);
    for (const link of input.links.records) {
      if (!isNote(link.from) || !can(link.from.vault)) continue;
      const from = placeOf(link.from);
      const key = placeKey(from);
      if (link.from.line_id === undefined) {
        if (link.kind === 'relation' && link.name && isNote(link.to) && can(link.to.vault)) {
          unplaced.push({ from, name: link.name, to: placeOf(link.to) });
        }
      } else if (isNote(link.to)) {
        if (!can(link.to.vault)) continue;
        const to = placeOf(link.to);
        if (link.kind === 'evidence') {
          const set = served.get(key) ?? new Set();
          served.set(key, set.add(noteKey(to)));
          push(out, key, { from: link.from, served: noteKey(to) });
        } else if (link.kind === 'relation' && link.name !== undefined) {
          const map = relations.get(key) ?? new Map<string, { name: string; to: PlaceRef }>();
          relations.set(key, map.set(`${link.name}${SEP}${placeKey(to)}`, { name: link.name, to }));
          push(out, key, { from: link.from, relation: { name: link.name, to } });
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
    code: (line) => [...(code.get(line.key)?.values() ?? [])],
    between: (name) => [...(between.get(name)?.values() ?? [])],
    out: (place) => out.get(placeKey(place)) ?? [],
    unplaced,
  };
}
