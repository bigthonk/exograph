// Distinct downstream decision breakdown and shared cross-session citation eligibility.
// Keyed by visible observation identity (vault, note, line_id), never by wording.
// Both `reused` (measure.ts) and `buildDownstreamBreakdown` call `evaluateDestinationCandidates`
// so source-note totals, confirmed citation totals, and unresolved items agree on every case.

import type { ObsLine } from '../../api/generated';
import {
  firstWrites,
  isNote,
  isWithin,
  noteKey,
  placeKey,
  precedesWrite,
  reads,
  sessionOf,
  timeOf,
  type Answer,
  type Edges,
  type Line,
  type Lines,
  type Moment,
  type OwnEdges,
  type Window,
  type WriteView,
} from './records';
import type {
  DownstreamBreakdown,
  DownstreamCitation,
  DownstreamGroup,
  NoteRef,
  PlaceRef,
  UnclassifiedReason,
  UnresolvedReason,
  ValueInput,
} from './types';

const SEP = '\u0000';

interface GroupBuilder {
  key: string;
  place: PlaceRef;
  category?: string;
  unclassifiedReason?: UnclassifiedReason;
  unresolvedReasons: Set<UnresolvedReason>;
  replaced?: boolean;
  write_id?: string;
  t?: string;
  citations: Map<string, DownstreamCitation>;
}

interface WriteHint {
  t?: number;
  rawT?: string;
  write_id: string;
  session?: string;
}

export interface DestinationMeta {
  key: string;
  place: PlaceRef;
  session?: string;
  write_id?: string;
  when?: Moment;
  isCut: boolean;
  hasLine: boolean;
}

/**
 * Whether a write was served the note an edge leads to and names it by that edge. Evidence
 * belongs to one write, so each candidate is asked by itself and the answers are combined
 * only afterwards.
 */
export interface EdgeEvidence {
  /** For one writing of the line that was read: by the edges out of that writing alone. */
  of: (line: Line) => boolean;
  /**
   * For a selected write that was not read, which has no edges of its own on record:
   * whether any writing of the line shows it. Such a write confirms nothing.
   */
  unread: boolean;
}

/**
 * What each candidate writing of a line shows by itself, with the edges any of them names
 * and the notes any of them was served. A selected write that was not read (`unread`) has
 * no edges of its own on record: what any writing of the line shows may be its, so with
 * one of those every edge out of the line id is listed, and `unreadServed` says what such a
 * write may have been served. A later writing of the same words lends nothing else.
 */
export function ownEdgesOf(
  edges: Edges,
  rep: Line,
  candidates: readonly Line[],
  unread: readonly DestinationMeta[],
): {
  of: (line: Line) => OwnEdges;
  named: ReadonlyArray<{ name: string; to: PlaceRef }>;
  served: ReadonlySet<string>;
  unreadServed: ReadonlySet<string>;
} {
  const own = new Map<Line, OwnEdges>(candidates.map((c) => [c, edges.ofWrite(c)]));
  const anyWriting: OwnEdges | undefined =
    unread.length > 0 ? { served: edges.served(rep), relations: edges.relations(rep) } : undefined;
  const named = new Map<string, { name: string; to: PlaceRef }>();
  const served = new Set<string>();
  for (const { relations, served: notes } of [
    ...own.values(),
    ...(anyWriting ? [anyWriting] : []),
  ]) {
    for (const edge of relations) {
      if (edge.name !== 'src') named.set(edgeKey(edge), edge);
    }
    for (const note of notes) served.add(note);
  }
  return {
    of: (line) => own.get(line) ?? edges.ofWrite(line),
    named: [...named.values()],
    served,
    unreadServed: anyWriting?.served ?? new Set(),
  };
}

function edgeKey(edge: { name: string; to: PlaceRef }): string {
  return `${edge.name}${SEP}${placeKey(edge.to)}`;
}

/** Whether a writing names the source by this very edge. */
export function namesEdge(own: OwnEdges, edge: { name: string; to: PlaceRef }): boolean {
  const key = edgeKey(edge);
  return own.relations.some((r) => edgeKey(r) === key);
}

export type EdgeOutcome =
  | { status: 'excluded' }
  | { status: 'confirmed'; citation: DownstreamCitation; sources: readonly Line[] }
  | {
      status: 'unresolved';
      reason: UnresolvedReason;
      citation: DownstreamCitation;
      sources: readonly Line[];
    };

function noteOf({ vault, note }: NoteRef): NoteRef {
  return { vault, note };
}

function anyOf(answers: readonly Answer[]): Answer {
  return answers.includes('yes') ? 'yes' : answers.includes('unsure') ? 'unsure' : 'no';
}

export function isCutObs(obs: ObsLine): boolean {
  return Boolean(obs.cut || obs.loc.cut);
}

function timeOfLine(line: Line): string | undefined {
  return line.exact ? new Date(line.when.from).toISOString() : line.obs.written;
}

function hasVisibleReplacement(obs: ObsLine, can: (vault: string | undefined) => boolean): boolean {
  return obs.superseded_by?.some((by) => can(by.vault)) ?? false;
}

function citationKey(citation: DownstreamCitation): string {
  return `${citation.relation}${SEP}${placeKey(citation.target)}`;
}

function addToBucket(
  bucket: Map<string, GroupBuilder>,
  init: Omit<GroupBuilder, 'citations' | 'unresolvedReasons'>,
  citation: DownstreamCitation,
  unresolvedReason?: UnresolvedReason,
) {
  let group = bucket.get(init.key);
  if (!group) {
    group = { ...init, unresolvedReasons: new Set(), citations: new Map() };
    bucket.set(init.key, group);
  }
  const entry = unresolvedReason ? { ...citation, unresolvedReason } : citation;
  if (unresolvedReason) group.unresolvedReasons.add(unresolvedReason);
  const key = citationKey(entry);
  if (!group.citations.has(key)) group.citations.set(key, entry);
}

function finalizeBucket(bucket: Map<string, GroupBuilder>): {
  groups: DownstreamGroup[];
  citationCount: number;
} {
  const groups: DownstreamGroup[] = [];
  let citationCount = 0;
  for (const group of bucket.values()) {
    const citations = [...group.citations.values()];
    if (citations.length === 0) continue;
    citationCount += citations.length;
    groups.push({
      key: group.key,
      place: group.place,
      ...(group.category === undefined ? {} : { category: group.category }),
      ...(group.unclassifiedReason === undefined
        ? {}
        : { unclassifiedReason: group.unclassifiedReason }),
      ...(group.unresolvedReasons.size === 0
        ? {}
        : { unresolvedReasons: [...group.unresolvedReasons] }),
      ...(group.replaced ? { replaced: true } : {}),
      ...(group.write_id === undefined ? {} : { write_id: group.write_id }),
      ...(group.t === undefined ? {} : { t: group.t }),
      citations,
    });
  }
  return { groups, citationCount };
}

/**
 * The citation of a source, linked by its place. `firsts` are the observations that can be
 * its first writing. The write and time are given only when one observation alone can be:
 * with several, naming one of them would show a guess as established.
 */
function buildTargetCitation(
  relation: string,
  targetPlace: PlaceRef,
  firsts: readonly Line[],
  can: (vault: string | undefined) => boolean,
): DownstreamCitation {
  const only = firsts.length === 1 ? firsts[0] : undefined;
  const targetTime = only ? timeOfLine(only) : undefined;
  return {
    relation,
    target: firsts[0]?.place ?? targetPlace,
    ...(firsts.some((line) => hasVisibleReplacement(line.obs, can)) ? { replaced: true } : {}),
    ...(only?.obs.write_id === undefined ? {} : { write_id: only.obs.write_id }),
    ...(targetTime === undefined ? {} : { t: targetTime }),
  };
}

function firstsOf(lines: Lines, place: PlaceRef): readonly Line[] {
  return place.line_id === undefined ? [] : lines.earliestOf(place);
}

/** Every write the log lists for each line, once per write id. */
function writeHintsByPlace(
  input: ValueInput,
  can: (vault: string | undefined) => boolean,
): Map<string, Map<string, WriteHint>> {
  const byPlace = new Map<string, Map<string, WriteHint>>();
  if (input.writes.state !== 'read') return byPlace;
  for (const write of input.writes.records) {
    if (!can(write.vault)) continue;
    const t = timeOf(write.t);
    const session = sessionOf(write.write_id);
    for (const line of write.lines) {
      const key = placeKey({ vault: write.vault, note: write.note, line_id: line.line_id });
      const hints = byPlace.get(key) ?? new Map<string, WriteHint>();
      const existing = hints.get(write.write_id);
      if (!existing || (t !== undefined && (existing.t === undefined || t < existing.t))) {
        hints.set(write.write_id, {
          write_id: write.write_id,
          ...(t === undefined ? {} : { t, rawT: write.t }),
          ...(session === undefined ? {} : { session }),
        });
      }
      byPlace.set(key, hints);
    }
  }
  return byPlace;
}

/** A destination write known from the log alone: its line was not read. */
function unreadDestination(key: string, place: PlaceRef, hint: WriteHint): DestinationMeta {
  return {
    key,
    place,
    ...(hint.session === undefined ? {} : { session: hint.session }),
    write_id: hint.write_id,
    ...(hint.t === undefined ? {} : { when: { from: hint.t, to: hint.t + 999 } }),
    isCut: false,
    hasLine: false,
  };
}

/** A write whose time the log does not give can have been made at any time. */
export function writeViewOf(dest: DestinationMeta): WriteView {
  return {
    session: dest.session,
    write_id: dest.write_id,
    when: dest.when ?? { from: -Infinity, to: Infinity },
  };
}

/**
 * Resolve the candidate destination observations for `placeKey`, keeping full source
 * history untouched. When `input.destinationWrites` is provided (write-log snapshot),
 * only verified selected writes are eligible as destinations; otherwise all possible
 * earliest observations at `place` are evaluated.
 */
export function destinationCandidatesFor(
  input: ValueInput,
  lines: Lines,
  place: PlaceRef,
): readonly Line[] {
  if (input.destinationWrites !== undefined) {
    const key = placeKey(place);
    const ids = new Set<string>();
    for (const ref of input.destinationWrites) {
      if (placeKey(ref) === key && !ref.unread) ids.add(ref.write_id);
    }
    if (ids.size === 0) return [];
    return lines.matchingWritesOf(place, ids);
  }
  return lines.earliestOf(place);
}

/**
 * The selected writes of `place` that the read did not return and that can still be its
 * first writing: none of the read `candidates` is known to precede them. Each is known
 * from the log alone.
 */
export function unreadDestinationsFor(
  input: ValueInput,
  place: PlaceRef,
  candidates: readonly Line[],
): readonly DestinationMeta[] {
  const key = placeKey(place);
  const ids = new Set<string>();
  for (const ref of input.destinationWrites ?? []) {
    if (ref.unread && placeKey(ref) === key) ids.add(ref.write_id);
  }
  if (ids.size === 0) return [];
  const hints = writeHintsByPlace(input, reads(input)).get(key);
  return [...ids]
    .sort()
    .map((write_id) => {
      const session = sessionOf(write_id);
      const hint = hints?.get(write_id) ?? { write_id, ...(session ? { session } : {}) };
      return unreadDestination(key, place, hint);
    })
    .filter(
      (dest) =>
        !candidates.some(
          (c) =>
            precedesWrite(
              { session: c.session, write_id: c.obs.write_id, when: c.when },
              writeViewOf(dest),
            ) === 'yes',
        ),
    );
}

/**
 * Evaluate one candidate earliest observation for a line-level citation edge.
 * Definitive exclusions (same session, non-cut hand-edited human line with no `write_id`,
 * strictly later source) are applied before shortened-content (`cut`) or missing-session
 * fallbacks. Any observation carrying a `write_id` participates by its session ID.
 */
function evaluateLineCandidate(
  dest: DestinationMeta,
  inside: 'yes' | 'unsure',
  targetLine: Line,
  compareOrder: (source: {
    session?: string | undefined;
    write_id?: string | undefined;
    when: Moment;
  }) => Answer,
  citation: DownstreamCitation,
): EdgeOutcome {
  const cut = isCutObs(targetLine.obs);

  // Definitive exclusions first — even if the source observation was shortened (`cut`).
  if (targetLine.session !== undefined && targetLine.session === dest.session) {
    return { status: 'excluded' };
  }
  // A non-cut human line with no `write_id` was edited outside any session and has no session.
  if (targetLine.session === undefined && targetLine.obs.author.kind === 'human' && !cut) {
    return { status: 'excluded' };
  }
  const ordered = compareOrder({
    session: targetLine.session,
    write_id: targetLine.obs.write_id,
    when: targetLine.when,
  });
  if (ordered === 'no') return { status: 'excluded' };

  if (cut) {
    return { status: 'unresolved', reason: 'line-missing', citation, sources: [] };
  }
  if (targetLine.session === undefined) {
    return { status: 'unresolved', reason: 'session-unknown', citation, sources: [] };
  }
  if (ordered === 'unsure' || inside === 'unsure') {
    return { status: 'unresolved', reason: 'time-unknown', citation, sources: [targetLine] };
  }
  return dest.hasLine
    ? { status: 'confirmed', citation, sources: [targetLine] }
    : { status: 'unresolved', reason: 'missing-line', citation, sources: [targetLine] };
}

/** Combine outcomes across multiple tied/overlapping candidates (permutation-invariant). */
function combineOutcomes(
  outcomes: readonly EdgeOutcome[],
  fallbackCitation: DownstreamCitation,
): EdgeOutcome {
  if (outcomes.every((o) => o.status === 'excluded')) return { status: 'excluded' };
  const confirmed = outcomes.filter(
    (o): o is Extract<EdgeOutcome, { status: 'confirmed' }> => o.status === 'confirmed',
  );
  if (confirmed.length === outcomes.length && confirmed[0]) {
    const uniqueSources = new Map<string, Line>();
    for (const o of confirmed) {
      for (const s of o.sources) uniqueSources.set(`${s.key}${SEP}${s.obs.write_id ?? ''}`, s);
    }
    return {
      status: 'confirmed',
      citation: confirmed[0].citation,
      sources: [...uniqueSources.values()],
    };
  }
  const firstUnresolved = outcomes.find(
    (o): o is Extract<EdgeOutcome, { status: 'unresolved' }> => o.status === 'unresolved',
  );
  if (firstUnresolved) return firstUnresolved;
  // Mixed `confirmed` and `excluded` across tied/overlapping candidates: ownership is ambiguous.
  return {
    status: 'unresolved',
    reason: 'time-unknown',
    citation: fallbackCitation,
    sources: [],
  };
}

/**
 * Shared cross-session citation eligibility rule for one outgoing non-`src` relation edge
 * from one concrete destination metadata record.
 */
export function evaluateCitationEdge(
  dest: DestinationMeta,
  edge: { name: string; to: PlaceRef },
  served: boolean,
  window: Window,
  lines: Lines,
  can: (vault: string | undefined) => boolean,
): EdgeOutcome {
  if (!served) return { status: 'excluded' };

  const candidates = firstsOf(lines, edge.to);
  const baseCitation = buildTargetCitation(edge.name, edge.to, candidates, can);

  const destWhen = dest.when;
  if (destWhen === undefined) {
    return {
      status: 'unresolved',
      reason: dest.isCut ? 'cut-destination' : 'missing-line',
      citation: baseCitation,
      sources: [],
    };
  }

  const inside = isWithin(destWhen, window);
  if (inside === 'no') return { status: 'excluded' };

  if (dest.session === undefined) {
    return {
      status: 'unresolved',
      reason: dest.isCut ? 'cut-destination' : dest.hasLine ? 'session-unknown' : 'missing-line',
      citation: baseCitation,
      sources: [],
    };
  }

  const destWrite = { session: dest.session, write_id: dest.write_id, when: destWhen };
  const compareOrder = (source: {
    session?: string | undefined;
    write_id?: string | undefined;
    when: Moment;
  }): Answer => precedesWrite(source, destWrite);

  // Line-level link: evaluate all overlapping possible-first observations (permutation-invariant).
  if (edge.to.line_id !== undefined) {
    if (candidates.length === 0) {
      return { status: 'unresolved', reason: 'line-missing', citation: baseCitation, sources: [] };
    }
    const outcomes = candidates.map((cand) =>
      evaluateLineCandidate(dest, inside, cand, compareOrder, baseCitation),
    );
    return combineOutcomes(outcomes, baseCitation);
  }

  // Whole-note link: check same-session ownership across ALL visible writes (including
  // repeated observations and observations lacking `line_id`).
  const targetNote = noteOf(edge.to);
  const noteCitation: DownstreamCitation = { relation: edge.name, target: targetNote };
  const sameSessionWrites = lines
    .writesOf(targetNote)
    .filter((w) => w.session === dest.session && w.write_id !== dest.write_id);
  const sameSessionOrder = anyOf(sameSessionWrites.map(compareOrder));
  if (sameSessionOrder === 'yes') return { status: 'excluded' };

  const allTargetLines = lines.of(targetNote);
  const noteOnlyObs = lines
    .noteOnlyObsOf(targetNote)
    .filter((w) => w.session !== dest.session && w.write_id !== dest.write_id);

  // Cut observations not definitively excluded (same session or strictly after dest)
  // leave whole-note eligibility unresolved — including observations lacking `line_id`.
  const anyRelevantCut =
    allTargetLines.some((l) => {
      if (!isCutObs(l.obs) || l.key === dest.key) return false;
      if (l.session !== undefined && l.session === dest.session) return false;
      return compareOrder({ session: l.session, write_id: l.obs.write_id, when: l.when }) !== 'no';
    }) || noteOnlyObs.some((w) => Boolean(w.cut) && compareOrder(w) !== 'no');

  // Unidentified non-human or cut observations (including any lacking `line_id`) could belong
  // to `dest.session` (disqualifying ownership) or to another session.
  const unknownSessionOwnership = lines
    .unidentifiedOf(targetNote)
    .some((when) => compareOrder({ when }) !== 'no');

  const others = allTargetLines.filter(
    (l) =>
      l.session !== undefined &&
      l.session !== dest.session &&
      l.key !== dest.key &&
      !isCutObs(l.obs),
  );
  const otherOrders = others.map((l) =>
    compareOrder({ session: l.session, write_id: l.obs.write_id, when: l.when }),
  );
  const noteOnlyNonCut = noteOnlyObs.filter((w) => !w.cut);
  const noteOnlyOrders = noteOnlyNonCut.map(compareOrder);
  const otherOrder = anyOf([...otherOrders, ...noteOnlyOrders]);
  const earlierOthers = others.filter((_, i) => otherOrders[i] === 'yes');
  const unsureOthers = others.filter((_, i) => otherOrders[i] === 'unsure');

  // Uncertain ownership (either a same-session write with unsure ordering or an earlier
  // unidentified non-human observation) prevents confirming a whole-note citation.
  if (sameSessionOrder === 'unsure') {
    return otherOrder === 'no' && !anyRelevantCut && !unknownSessionOwnership
      ? { status: 'excluded' }
      : {
          status: 'unresolved',
          reason: 'time-unknown',
          citation: noteCitation,
          sources: earlierOthers.length > 0 ? earlierOthers : unsureOthers,
        };
  }
  if (unknownSessionOwnership) {
    return {
      status: 'unresolved',
      reason: 'session-unknown',
      citation: noteCitation,
      sources: earlierOthers.length > 0 ? earlierOthers : unsureOthers,
    };
  }

  if (otherOrder === 'yes') {
    if (inside !== 'yes') {
      return {
        status: 'unresolved',
        reason: 'time-unknown',
        citation: noteCitation,
        sources: earlierOthers,
      };
    }
    return dest.hasLine
      ? { status: 'confirmed', citation: noteCitation, sources: earlierOthers }
      : {
          status: 'unresolved',
          reason: 'missing-line',
          citation: noteCitation,
          sources: earlierOthers,
        };
  }
  if (otherOrder === 'unsure') {
    return {
      status: 'unresolved',
      reason: 'time-unknown',
      citation: noteCitation,
      sources: unsureOthers,
    };
  }
  if (anyRelevantCut) {
    return { status: 'unresolved', reason: 'line-missing', citation: noteCitation, sources: [] };
  }
  return { status: 'excluded' };
}

/**
 * Evaluate an edge across all tied/overlapping destination candidates for one observation
 * identity. Each candidate is judged by its own evidence. If candidates disagree on
 * eligibility (e.g. tied writes by different sessions, or one that was served the note and
 * one that was not), returns `unresolved` (`time-unknown`) — 100% permutation-invariant.
 *
 * `unread` are the selected writes of the line that the read did not return and that can
 * be its first writing. The log and the read then disagree on who wrote the line first, so
 * unless every write, read or not, rules the citation out, it is `unresolved`
 * (`missing-write`) and never confirmed.
 */
export function evaluateDestinationCandidates(
  candidates: readonly Line[],
  edge: { name: string; to: PlaceRef },
  evidence: EdgeEvidence,
  window: Window,
  lines: Lines,
  can: (vault: string | undefined) => boolean,
  unread: readonly DestinationMeta[] = [],
): EdgeOutcome {
  if (candidates.length === 0) return { status: 'excluded' };
  const fallbackCitation = buildTargetCitation(edge.name, edge.to, firstsOf(lines, edge.to), can);
  const outcomes = candidates.map((line) => {
    const dest: DestinationMeta = {
      key: line.key,
      place: line.place,
      ...(line.session === undefined ? {} : { session: line.session }),
      ...(line.obs.write_id === undefined ? {} : { write_id: line.obs.write_id }),
      when: line.when,
      isCut: isCutObs(line.obs),
      hasLine: true,
    };
    return evaluateCitationEdge(dest, edge, evidence.of(line), window, lines, can);
  });
  const combined = combineOutcomes(outcomes, fallbackCitation);
  if (unread.length === 0) return combined;
  const ruledOut = unread.every(
    (dest) =>
      evaluateCitationEdge(dest, edge, evidence.unread, window, lines, can).status === 'excluded',
  );
  if (combined.status === 'excluded') {
    return ruledOut
      ? combined
      : { status: 'unresolved', reason: 'missing-write', citation: fallbackCitation, sources: [] };
  }
  return {
    status: 'unresolved',
    reason: 'missing-write',
    citation: combined.citation,
    sources: combined.sources,
  };
}

/**
 * Computes the distinct downstream decision breakdown for cross-session citations in
 * `window`. Only vaults in `input.readable` are inspected; unreadable vaults and
 * replacements in unreadable vaults are ignored silently.
 */
export function buildDownstreamBreakdown(
  input: ValueInput,
  window: Window,
  can: (vault: string | undefined) => boolean,
  lines: Lines,
  edges: Edges,
): DownstreamBreakdown {
  const decisions = new Map<string, GroupBuilder>();
  const nonDecisions = new Map<string, GroupBuilder>();
  const unclassified = new Map<string, GroupBuilder>();
  const unresolved = new Map<string, GroupBuilder>();

  // Every write the log lists for a line identity, for destinations whose line was not
  // read. Never borrow metadata across different write IDs for an already-read observation.
  const writesByPlace = writeHintsByPlace(input, can);

  // Pass 1: Visible destination observations read in `input.lines`.
  // Evaluates all possible-first destination candidates (or verified snapshot writes) so
  // tied destinations cannot manufacture a confirmed decision.
  for (const rep of lines.all) {
    const candidates = destinationCandidatesFor(input, lines, rep.place);
    if (candidates.length === 0) continue;
    const unread = unreadDestinationsFor(input, rep.place, candidates);
    // What a write was served and what it names are read from its own edges. A later
    // writing of the same words lends the first one nothing.
    const own = ownEdgesOf(edges, rep, candidates, unread);
    const { named } = own;
    if (named.length === 0) continue;

    const primary = candidates[0] as Line;
    const anyCut = candidates.some((c) => isCutObs(c.obs));
    const categories = new Set(candidates.map((c) => c.obs.category));
    const singleCategory = categories.size === 1 ? primary.obs.category : undefined;
    const replaced = candidates.some((c) => hasVisibleReplacement(c.obs, can));
    // The write and time of the line are shown only when one write alone can be its first.
    const single = candidates.length === 1 && unread.length === 0;
    const lineTime = single ? timeOfLine(primary) : undefined;
    const writeId = single ? primary.obs.write_id : undefined;

    const base = {
      key: rep.key,
      place: rep.place,
      ...(replaced ? { replaced: true } : {}),
      ...(writeId === undefined ? {} : { write_id: writeId }),
      ...(lineTime === undefined ? {} : { t: lineTime }),
    };

    for (const edge of named) {
      const note = noteKey(noteOf(edge.to));
      const outcome = evaluateDestinationCandidates(
        candidates,
        edge,
        {
          of: (c) => own.of(c).served.has(note) && namesEdge(own.of(c), edge),
          unread: own.unreadServed.has(note),
        },
        window,
        lines,
        can,
        unread,
      );
      if (outcome.status === 'excluded') continue;
      if (outcome.status === 'unresolved') {
        addToBucket(
          unresolved,
          {
            ...base,
            ...(!anyCut && singleCategory !== undefined && singleCategory.trim() !== ''
              ? { category: singleCategory }
              : {}),
          },
          outcome.citation,
          outcome.reason,
        );
        continue;
      }

      if (anyCut) {
        addToBucket(
          unclassified,
          { ...base, unclassifiedReason: 'cut-destination' },
          outcome.citation,
        );
      } else if (singleCategory === undefined || singleCategory.trim() === '') {
        addToBucket(
          unclassified,
          { ...base, unclassifiedReason: 'missing-category' },
          outcome.citation,
        );
      } else if (singleCategory === 'decision') {
        addToBucket(decisions, { ...base, category: 'decision' }, outcome.citation);
      } else {
        addToBucket(nonDecisions, { ...base, category: singleCategory }, outcome.citation);
      }
    }
  }

  // Pass 2: Outgoing relation links in readable vaults whose destination has no observation
  // identity (`line_id`) or whose observation line was not read into `input.lines`.
  // These never enter confirmed counts; they are either excluded or placed in `unresolved`.
  if (input.links.state === 'read') {
    const servedByLine = new Map<string, Set<string>>();
    for (const link of input.links.records) {
      if (
        link.kind !== 'evidence' ||
        !isNote(link.from) ||
        !can(link.from.vault) ||
        link.from.line_id === undefined ||
        !isNote(link.to) ||
        !can(link.to.vault)
      ) {
        continue;
      }
      const key = placeKey({
        vault: link.from.vault,
        note: link.from.note,
        line_id: link.from.line_id,
      });
      const set = servedByLine.get(key) ?? new Set<string>();
      set.add(noteKey({ vault: link.to.vault, note: link.to.note }));
      servedByLine.set(key, set);
    }

    for (const link of input.links.records) {
      if (
        link.kind !== 'relation' ||
        link.name === undefined ||
        link.name === 'src' ||
        !isNote(link.from) ||
        !can(link.from.vault) ||
        !isNote(link.to) ||
        !can(link.to.vault)
      ) {
        continue;
      }
      const targetPlace: PlaceRef =
        link.to.line_id === undefined
          ? { vault: link.to.vault, note: link.to.note }
          : { vault: link.to.vault, note: link.to.note, line_id: link.to.line_id };

      if (link.from.line_id === undefined) {
        const place: NoteRef = { vault: link.from.vault, note: link.from.note };
        addToBucket(
          unresolved,
          {
            key: `${noteKey(place)}${SEP}missing-identity`,
            place,
          },
          buildTargetCitation(link.name, targetPlace, firstsOf(lines, targetPlace), can),
          'missing-identity',
        );
        continue;
      }

      const fromPlace: Required<PlaceRef> = {
        vault: link.from.vault,
        note: link.from.note,
        line_id: link.from.line_id,
      };
      if (lines.get(fromPlace)) continue;

      const fromKey = placeKey(fromPlace);
      // Each write the log lists for the line may be its first unless another is known to
      // precede it. They are judged one by one, in an order the input's order cannot change.
      const hints = [...(writesByPlace.get(fromKey)?.values() ?? [])].map((hint) => {
        const dest = unreadDestination(fromKey, fromPlace, hint);
        return { ...writeViewOf(dest), dest, hint };
      });
      const firsts = firstWrites(hints).sort((a, b) =>
        a.hint.write_id < b.hint.write_id ? -1 : a.hint.write_id > b.hint.write_id ? 1 : 0,
      );
      const dests: readonly DestinationMeta[] =
        firsts.length > 0
          ? firsts.map(({ dest }) => dest)
          : [{ key: fromKey, place: fromPlace, isCut: false, hasLine: false }];
      const edge = { name: link.name, to: targetPlace };
      const isServed = servedByLine.get(fromKey)?.has(noteKey(noteOf(targetPlace))) ?? false;
      const outcome = combineOutcomes(
        dests.map((dest) => evaluateCitationEdge(dest, edge, isServed, window, lines, can)),
        buildTargetCitation(link.name, targetPlace, firstsOf(lines, targetPlace), can),
      );
      if (outcome.status === 'excluded') continue;

      const reason: UnresolvedReason =
        outcome.status === 'unresolved' ? outcome.reason : 'missing-line';
      const hint = firsts.length === 1 ? firsts[0]?.hint : undefined;
      addToBucket(
        unresolved,
        {
          key: fromKey,
          place: fromPlace,
          ...(hint?.write_id === undefined ? {} : { write_id: hint.write_id }),
          ...(hint?.rawT === undefined ? {} : { t: hint.rawT }),
        },
        outcome.citation,
        reason,
      );
    }
  }

  const d = finalizeBucket(decisions);
  const n = finalizeBucket(nonDecisions);
  const u = finalizeBucket(unclassified);
  const r = finalizeBucket(unresolved);

  return {
    citations: d.citationCount + n.citationCount + u.citationCount,
    decisions: d.groups,
    decisionCitations: d.citationCount,
    nonDecisions: n.groups,
    nonDecisionCitations: n.citationCount,
    unclassified: u.groups,
    unclassifiedCitations: u.citationCount,
    unresolved: r.groups,
  };
}
