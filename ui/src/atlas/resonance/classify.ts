// Whether independent evidence reinforces a claim: which of the lines that back it bring
// an origin of their own, and which repeat one, only agree, disagree, cannot be traced or
// no longer hold. It follows the provenance rules of examples/source-lineage (#653) over
// answers the caller already has. Pure: it calls no tool and changes nothing it is given.
//
// - An origin is where the explicit citations end: a source document, a code file or a
//   whole commit. Authors, wording and dates are never taken as a sign of independence.
// - Only `src` citations and code anchors lead to an origin. `endorses` says that somebody
//   agrees, so it names a line to look at and carries no evidence itself. What a writer
//   was merely served (`evidence`) is no citation either.

import type {
  CodeLoc,
  CommitLoc,
  Link,
  LinkEnd,
  NoteLoc,
  ObsLine,
  ReadResult,
} from '../../api/generated';
import {
  currentDay,
  isSource,
  textByLine,
  standing,
  worstDrift,
  type DriftState,
} from '../../provenance';

/** One observation line. */
export type LineId = Pick<NoteLoc, 'vault' | 'note'> & { line_id: string };

export interface ResonanceInput {
  claim: LineId;
  /**
   * `read` answers at `detailed`: the claim's note, and the notes of the lines that back
   * or contradict it and of the derived notes they cite. Of two versions of one note, the
   * later in the list holds. Ask with a high `max_lines`: a note that arrives in spans is
   * not known to hold one observation only.
   */
  reads: readonly ReadResult[];
  /**
   * `links` edges at depth 1: those into the claim, and those out of it and of every line
   * behind it. `evidence` edges are used only to tell that a cited source was edited.
   */
  links: readonly Link[];
  /** The past day the view shows; left out for Now. */
  asOf?: string | undefined;
  /** Answers are still loading, failed, were cut, or have more pages. */
  partial?: boolean | undefined;
}

/** Why a trace stopped before an origin. */
export type GapReason =
  /** The note at `to` was not read. */
  | 'unread'
  /** Not every citation of the line at `at` came with a link. */
  | 'unlinked'
  /** A citation finds nothing this reader can open: missing, or not theirs to see. */
  | 'unresolved'
  /** A whole note is cited, and it holds several observations. */
  | 'ambiguous'
  /** A line on the way cites nothing. */
  | 'no-origin'
  /** The citations lead back to the claim or to themselves. */
  | 'circular'
  /** A line on the way was replaced, ended or removed. */
  | 'not-current'
  /** A line on the way contradicts the claim. */
  | 'contradicts';

export interface Gap {
  reason: GapReason;
  /** The line whose citation could not be followed. */
  at: LineId;
  /** For `unread`: the note to read next. */
  to?: NoteLoc;
}

export type OriginPlace = NoteLoc | CodeLoc | CommitLoc;

/** One recorded origin, however many lines lead to it. */
export interface Origin {
  key: string;
  /** What makes two citations one origin: its paths, and the checksums of its text. */
  ids: readonly string[];
  /** Where it is. More than one when the same text was saved twice. */
  places: readonly OriginPlace[];
  /** The checksums or commits the records name. */
  versions: readonly string[];
  /** For code: how it compares with the newest version. */
  drift?: DriftState;
  /** The lines from the claim to it, nearest the claim first. Empty: the claim cites it. */
  paths: ReadonlyArray<readonly LineId[]>;
}

export type ReactionState =
  /** Brings an origin that nothing before it has. */
  | 'independent'
  /** Every origin behind it is already counted. */
  | 'repeated'
  /** Agrees, and cites nothing. */
  | 'endorsement'
  | 'contradiction'
  /** Brings no new origin that could be traced, and its trace has a gap. */
  | 'uncertain'
  /** Replaced, ended, not started or removed. */
  | 'not-current';

/** A line that the claim cites, or that endorses or contradicts it. */
export interface Reaction {
  at: LineId;
  role: 'cited' | 'endorses' | 'contradicts';
  state: ReactionState;
  /** The keys of the origins behind it. */
  origins: readonly string[];
  gaps: readonly Gap[];
  /** Why it is not current. */
  standing?: string;
}

export interface Resonance {
  claim: LineId;
  /** Two or more separate origins back a claim that holds. */
  reinforced: boolean;
  /** Whether the claim itself holds; `unread` when its line is not among the reads. */
  status: 'current' | 'not-current' | 'unread';
  /** Why it does not hold. */
  standing?: string;
  origins: readonly Origin[];
  /** Lines the claim cites first, then by the day they were written. */
  reactions: readonly Reaction[];
  /** What could not be followed from the claim itself. */
  gaps: readonly Gap[];
  /** Everything needed was loaded, so a later origin is news and not a late answer. */
  loaded: boolean;
  /** Loaded, and every citation led to an origin. */
  complete: boolean;
  asOf?: string;
  /** The lines met, by `lineKey`, with their text where it was read. */
  lines: ReadonlyMap<string, { line: ObsLine; raw: string | undefined }>;
}

export function lineKey(at: LineId): string {
  return JSON.stringify([at.vault, at.note, at.line_id]);
}

function noteKey(at: Pick<NoteLoc, 'vault' | 'note'>): string {
  return JSON.stringify([at.vault, at.note]);
}

function lineOf(end: LinkEnd): LineId | undefined {
  return 'note' in end && end.line_id !== undefined
    ? { vault: end.vault, note: end.note, line_id: end.line_id }
    : undefined;
}

// ---- what was read ----

interface Held {
  line: ObsLine;
  raw: string | undefined;
}
interface HeldNote {
  checksum: string;
  lines: Map<string, Held>;
  /** All of its lines are here. */
  whole: boolean;
}

function holdNotes(reads: readonly ReadResult[]): Map<string, HeldNote> {
  const notes = new Map<string, HeldNote>();
  for (const read of reads) {
    if (!('note' in read.loc)) continue;
    const key = noteKey(read.loc);
    let note = notes.get(key);
    if (note?.checksum !== read.loc.checksum) {
      note = { checksum: read.loc.checksum, lines: new Map(), whole: false };
      notes.set(key, note);
    }
    // The server names no span for a note it gave whole (contract 3.2).
    if (read.loc.lines === undefined && !read.truncated && !read.cut) note.whole = true;
    const text = textByLine(read);
    for (const line of read.lines ?? []) {
      // Equal lines share an id, and a pointer to it means each of them (contract 4.4).
      if (line.loc.line_id !== undefined && !note.lines.has(line.loc.line_id)) {
        note.lines.set(line.loc.line_id, { line, raw: text.get(line.loc.lines?.[0] ?? 0) });
      }
    }
  }
  return notes;
}

// ---- the walk ----

interface Citation {
  to: OriginPlace;
  drift?: DriftState;
  /** Other versions of `to` that the citing line's writer was served. */
  served: readonly string[];
}
interface Step {
  ends: Citation[];
  next: LineId[];
  gaps: Gap[];
}
interface Trace {
  ends: Array<{ end: Citation; path: readonly LineId[] }>;
  gaps: Gap[];
}

/** One line that reacts to the claim, with what its citations led to. */
interface Traced {
  at: LineId;
  role: Reaction['role'];
  found: Trace;
  /** Why it is not current. */
  why?: string;
}

/** Whether following `next` from these lines ever comes back to one of them. */
function hasCycle(next: ReadonlyMap<string, readonly string[]>): boolean {
  const waiting = new Map([...next].map(([key, to]) => [key, new Set(to)]));
  const citers = new Map<string, string[]>();
  for (const [key, to] of waiting) {
    for (const target of to) citers.set(target, [...(citers.get(target) ?? []), key]);
  }
  const done = [...waiting].filter(([, to]) => to.size === 0).map(([key]) => key);
  for (const key of done) {
    waiting.delete(key);
    for (const citer of citers.get(key) ?? []) {
      const to = waiting.get(citer);
      if (to?.delete(key) && to.size === 0) done.push(citer);
    }
  }
  return waiting.size > 0;
}

/** The names a place goes by: two citations that share one are of the same origin. */
function idsOf({ to, served }: Citation): string[] {
  if ('note' in to) {
    return [
      `note:${noteKey(to)}`,
      // One text saved under two names is one origin.
      ...[to.checksum, ...served].map((checksum) => `text:${checksum}`),
    ];
  }
  return 'path' in to
    ? [`code:${JSON.stringify([to.repo, to.path])}`]
    : [`commit:${JSON.stringify([to.repo, to.commit])}`];
}

function groupOrigins(found: Trace['ends']): Origin[] {
  const parent = new Map<string, string>();
  const root = (id: string): string => {
    let at = id;
    for (let up = parent.get(at); up !== undefined && up !== at; up = parent.get(at)) at = up;
    return at;
  };
  for (const { end } of found) {
    const ids = idsOf(end);
    for (const id of ids) if (!parent.has(id)) parent.set(id, id);
    for (const id of ids) parent.set(root(id), root(ids[0] ?? id));
  }
  const groups = new Map<string, Trace['ends']>();
  for (const item of found) {
    const key = root(idsOf(item.end)[0] ?? '');
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  return [...groups.values()].map((items) => {
    const ids = [...new Set(items.flatMap(({ end }) => idsOf(end)))].sort();
    const places = new Map(items.map(({ end }) => [idsOf(end)[0], end.to]));
    const versions = items.flatMap(({ end }) => [
      'note' in end.to ? end.to.checksum : end.to.commit,
      ...end.served,
    ]);
    const drift = worstDrift(items.flatMap(({ end }) => (end.drift ? [{ drift: end.drift }] : [])));
    return {
      key: ids[0] ?? '',
      ids,
      places: [...places.values()],
      versions: [...new Set(versions)].sort(),
      ...(drift ? { drift } : {}),
      paths: [...new Map(items.map(({ path }) => [path.map(lineKey).join(), path])).values()],
    };
  });
}

/** Classifies what backs `input.claim`, from the answers given and nothing else. */
export function classify(input: ResonanceInput): Resonance {
  const { claim, asOf } = input;
  const claimKey = lineKey(claim);
  const notes = holdNotes(input.reads);
  const held = (at: LineId) => notes.get(noteKey(at))?.lines.get(at.line_id);
  const day =
    asOf ??
    currentDay(
      [...notes.values()].flatMap((n) => [...n.lines.values()].map((l) => l.line.written)),
    );

  /** Why a line does not count on the day; undefined when it does. */
  const lapse = (at: LineId): string | undefined => {
    const found = held(at);
    if (!found) {
      return notes.get(noteKey(at))?.whole ? 'It is no longer in its note.' : undefined;
    }
    const { state, text } = standing(found.line, day, {
      raw: found.raw,
      startOf: (loc) => {
        const by = lineOf(loc);
        return by && held(by)?.line.valid?.from;
      },
    });
    return state === 'current' || state === 'undated' ? undefined : text;
  };

  // Edges by the line they start at, and the lines that point at the claim.
  const out = new Map<string, Link[]>();
  const roles = new Map<string, { at: LineId; role: Reaction['role']; loc?: NoteLoc }>();
  for (const link of input.links) {
    const from = lineOf(link.from);
    if (!from) continue;
    const key = lineKey(from);
    const edges = out.get(key);
    if (edges) edges.push(link);
    else out.set(key, [link]);
    const to = lineOf(link.to);
    if (link.kind !== 'relation' || !to || lineKey(to) !== claimKey || key === claimKey) continue;
    if (link.name === 'contradicts' || (link.name === 'endorses' && !roles.has(key))) {
      roles.set(key, { at: from, loc: link.from as NoteLoc, role: link.name });
    }
  }
  const contradicts = (at: LineId) => roles.get(lineKey(at))?.role === 'contradicts';

  /** Why nothing is carried through a line. */
  const stops = (at: LineId): GapReason | undefined =>
    lapse(at) !== undefined ? 'not-current' : contradicts(at) ? 'contradicts' : undefined;

  /** The one line a citation of a derived note means, or why there is none. */
  const target = (at: LineId, loc: NoteLoc): LineId | Gap => {
    const note = notes.get(noteKey(loc));
    const named = lineOf(loc);
    if (named && (note?.lines.has(named.line_id) || note?.whole)) return named;
    if (!named && note && note.lines.size > 1) return { reason: 'ambiguous', at };
    if (!note?.whole) return { reason: 'unread', at, to: loc };
    const [only] = note.lines.keys();
    return only === undefined
      ? { reason: 'no-origin', at }
      : { vault: loc.vault, note: loc.note, line_id: only };
  };

  /** What one line cites: where that ends, and the lines to follow. */
  const steps = new Map<string, Step>();
  const stepFrom = (at: LineId): Step => {
    const key = lineKey(at);
    const known = steps.get(key);
    if (known) return known;
    const step: Step = { ends: [], next: [], gaps: [] };
    steps.set(key, step);
    const line = held(at)?.line;
    if (!line) return step;
    const reasons = new Set<GapReason>();
    const cited = new Map<string, NoteLoc>();
    const anchored = new Set<string>();
    const served: NoteLoc[] = [];
    for (const { kind, name, to, drift } of out.get(key) ?? []) {
      if (kind === 'relation' && name === 'src' && 'note' in to) {
        cited.set(JSON.stringify([to.vault, to.note, to.line_id]), to);
      } else if (kind === 'evidence' && 'note' in to) {
        served.push(to);
      } else if (kind === 'anchor' && drift && !anchored.has(drift.anchor)) {
        anchored.add(drift.anchor);
        if (drift.drift === 'unresolved' || !('commit' in to)) reasons.add('unresolved');
        else step.ends.push({ to, drift: drift.drift, served: [] });
      }
    }
    // Hold the links to what the line declares, so a citation that did not arrive shows.
    // Which one, or how many, is not said: the name may be of something kept from the reader.
    const resolved = new Set(line.sources.filter((s) => s.resolved).map((s) => s.target));
    if (line.sources.some((s) => !s.resolved)) reasons.add('unresolved');
    for (const { anchor, drift } of line.anchors) {
      if (!anchored.has(anchor)) reasons.add(drift === 'unresolved' ? 'unresolved' : 'unlinked');
    }
    if (line.cut || resolved.size > cited.size) reasons.add('unlinked');
    for (const loc of cited.values()) {
      if (isSource(loc.note)) {
        const versions = served.filter((s) => noteKey(s) === noteKey(loc)).map((s) => s.checksum);
        step.ends.push({ to: loc, served: versions });
        continue;
      }
      const found = target(at, loc);
      if ('reason' in found) {
        if (found.to) step.gaps.push(found);
        else reasons.add(found.reason);
      } else if (lineKey(found) === claimKey) reasons.add('circular');
      else step.next.push(found);
    }
    step.gaps.push(...[...reasons].sort().map((reason) => ({ reason, at })));
    // The same answers in another order make the same list.
    step.ends.sort((a, b) => compare(JSON.stringify(a.to), JSON.stringify(b.to)));
    step.next.sort((a, b) => compare(lineKey(a), lineKey(b)));
    return step;
  };

  /** Every origin behind a line, by the shortest path, and what could not be followed. */
  const trace = (start: LineId): Trace => {
    const found: Trace = { ends: [], gaps: [] };
    const paths = new Map<string, readonly LineId[]>([[lineKey(start), [start]]]);
    const next = new Map<string, string[]>();
    for (const [key, path] of paths) {
      const at = path[path.length - 1] ?? start;
      const step = stepFrom(at);
      found.ends.push(...step.ends.map((end) => ({ end, path })));
      found.gaps.push(...step.gaps);
      const follow: string[] = [];
      for (const to of step.next) {
        const reason = stops(to);
        if (reason) found.gaps.push({ reason, at });
        else {
          follow.push(lineKey(to));
          if (!paths.has(lineKey(to))) paths.set(lineKey(to), [...path, to]);
        }
      }
      next.set(key, follow);
      const cites = step.ends.length + step.next.length + step.gaps.length > 0;
      if (!cites && at !== start) found.gaps.push({ reason: 'no-origin', at });
    }
    if (hasCycle(next)) found.gaps.push({ reason: 'circular', at: start });
    return found;
  };

  const own = stepFrom(claim);
  const ownGaps = [...own.gaps];
  for (const at of own.next) {
    const key = lineKey(at);
    const reason = stops(at);
    const step = stepFrom(at);
    if (reason) ownGaps.push({ reason, at: claim });
    else if (roles.has(key) && step.ends.length + step.next.length + step.gaps.length === 0) {
      // It may agree without a source, but the claim gives it as one.
      ownGaps.push({ reason: 'no-origin', at });
    }
    if (!roles.has(key)) roles.set(key, { at, role: 'cited' });
  }
  const written = ({ at }: { at: LineId }) => held(at)?.line.written ?? '9999';
  const order = [...roles.values()].sort(
    (a, b) =>
      Number(b.role === 'cited') - Number(a.role === 'cited') ||
      compare(written(a), written(b)) ||
      compare(lineKey(a.at), lineKey(b.at)),
  );

  const traced = order.map(({ at, loc, role }): Traced => {
    const none: Trace = { ends: [], gaps: [] };
    const why = lapse(at);
    if (why !== undefined) return { at, role, found: none, why };
    if (!held(at))
      return {
        at,
        role,
        found: { ends: [], gaps: [{ reason: 'unread', at, ...(loc ? { to: loc } : {}) }] },
      };
    if (role === 'contradicts') return { at, role, found: none };
    const found = trace(at);
    if (role === 'cited' && found.ends.length + found.gaps.length === 0) {
      found.gaps.push({ reason: 'no-origin', at });
    }
    return { at, role, found };
  });

  const direct = own.ends.map((end) => ({ end, path: [] }));
  const origins = groupOrigins([...direct, ...traced.flatMap(({ found }) => found.ends)]);
  const originOf = new Map(origins.flatMap(({ ids, key }) => ids.map((id) => [id, key])));
  const keysOf = (ends: Trace['ends']) => [
    ...new Set(ends.flatMap(({ end }) => originOf.get(idsOf(end)[0] ?? '') ?? [])),
  ];

  const counted = new Set(keysOf(direct));
  const reactions = traced.map(({ at, role, found, why }): Reaction => {
    const keys = keysOf(found.ends);
    const fresh = keys.some((key) => !counted.has(key));
    for (const key of keys) counted.add(key);
    const state: ReactionState =
      why !== undefined
        ? 'not-current'
        : role === 'contradicts'
          ? 'contradiction'
          : fresh
            ? 'independent'
            : found.gaps.length > 0
              ? 'uncertain'
              : keys.length > 0
                ? 'repeated'
                : 'endorsement';
    return {
      at,
      role,
      state,
      origins: keys,
      gaps: found.gaps,
      ...(why !== undefined ? { standing: why } : {}),
    };
  });

  const why = lapse(claim);
  const status = why !== undefined ? 'not-current' : held(claim) ? 'current' : 'unread';
  const gaps = [...ownGaps, ...reactions.flatMap((r) => r.gaps)];
  const loaded =
    !input.partial &&
    status !== 'unread' &&
    !gaps.some(({ reason }) => reason === 'unread' || reason === 'unlinked');
  const met = [claim, ...order.map(({ at }) => at), ...origins.flatMap((o) => o.paths.flat())];
  return {
    claim,
    reinforced: status === 'current' && origins.length >= 2,
    status,
    ...(why !== undefined ? { standing: why } : {}),
    origins,
    reactions,
    gaps: ownGaps,
    loaded,
    complete: loaded && gaps.length === 0,
    ...(asOf !== undefined ? { asOf } : {}),
    lines: new Map(
      met.flatMap((at) => {
        const found = held(at);
        return found ? [[lineKey(at), found] as const] : [];
      }),
    ),
  };
}

function compare(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * The origins that newly reinforce a claim between two classifications of it: what the
 * ink answers to. None for a repeat, an edit or a rename of a counted source, for a claim
 * that is not reinforced, for a past day, or while either side is still loading.
 */
export function arrivals(before: Resonance, after: Resonance): readonly Origin[] {
  if (lineKey(before.claim) !== lineKey(after.claim) || !after.reinforced) return [];
  if (!isNews(before) || !isNews(after)) return [];
  const known = new Set(before.origins.flatMap(({ ids }) => ids));
  return after.origins.filter(({ ids }) => !ids.some((id) => known.has(id)));
}

/** Whether a classification can be compared with another: loaded, and of Now. */
export function isNews({ loaded, asOf }: Resonance): boolean {
  return loaded && asOf === undefined;
}
