// Distinct downstream decision breakdown and shared cross-session citation eligibility.
// Keyed by visible observation identity (vault, note, line_id), never by wording.
// Both `reused` (measure.ts) and `buildDownstreamBreakdown` call `evaluateCitationEdge`
// so source-note totals, confirmed citation totals, and unresolved items agree on every case.

import type { ObsLine } from '../../api/generated';
import {
  isNote,
  isWithin,
  noteKey,
  placeKey,
  precedesWrite,
  sessionOf,
  timeOf,
  type Answer,
  type Edges,
  type Line,
  type Lines,
  type Moment,
  type Window,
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

function buildTargetCitation(
  relation: string,
  targetPlace: PlaceRef,
  targetLine: Line | undefined,
  can: (vault: string | undefined) => boolean,
): DownstreamCitation {
  const targetTime = targetLine ? timeOfLine(targetLine) : undefined;
  return {
    relation,
    target: targetLine ? targetLine.place : targetPlace,
    ...(targetLine && hasVisibleReplacement(targetLine.obs, can) ? { replaced: true } : {}),
    ...(targetLine?.obs.write_id === undefined ? {} : { write_id: targetLine.obs.write_id }),
    ...(targetTime === undefined ? {} : { t: targetTime }),
  };
}

/**
 * Evaluate one candidate earliest observation for a line-level citation edge.
 * Definitive exclusions (same session, human non-cut line, strictly later source) are
 * applied before shortened-content (`cut`) or missing-session fallbacks.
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
  relation: string,
  can: (vault: string | undefined) => boolean,
): EdgeOutcome {
  const citation = buildTargetCitation(relation, targetLine.place, targetLine, can);
  const cut = isCutObs(targetLine.obs);

  // Definitive exclusions first — even if the source observation was shortened (`cut`).
  if (targetLine.session !== undefined && targetLine.session === dest.session) {
    return { status: 'excluded' };
  }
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

/**
 * Shared cross-session citation eligibility rule for one outgoing non-`src` relation edge.
 * Applies identical rules (read-set evidence, in-window timing, coherent session identity,
 * definitive exclusions before cut fallbacks, permutation-invariant tied-source handling,
 * and whole-note ownership across all visible writes and unidentified observations) to
 * both `reused` (measure.ts) and `buildDownstreamBreakdown`.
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

  const targetLine = edge.to.line_id === undefined ? undefined : lines.get(edge.to);
  const baseCitation = buildTargetCitation(edge.name, edge.to, targetLine, can);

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

  // Line-level link: evaluate all earliest-tied observations for permutation invariance.
  if (edge.to.line_id !== undefined) {
    const candidates = lines.earliestOf(edge.to);
    if (candidates.length === 0) {
      return { status: 'unresolved', reason: 'line-missing', citation: baseCitation, sources: [] };
    }
    const outcomes = candidates.map((cand) =>
      evaluateLineCandidate(dest, inside, cand, compareOrder, edge.name, can),
    );
    if (outcomes.every((o) => o.status === 'excluded')) return { status: 'excluded' };
    const confirmed = outcomes.filter(
      (o): o is Extract<EdgeOutcome, { status: 'confirmed' }> => o.status === 'confirmed',
    );
    if (confirmed.length === outcomes.length && confirmed[0]) {
      return {
        status: 'confirmed',
        citation: confirmed[0].citation,
        sources: confirmed.flatMap((o) => o.sources),
      };
    }
    const firstUnresolved = outcomes.find(
      (o): o is Extract<EdgeOutcome, { status: 'unresolved' }> => o.status === 'unresolved',
    );
    if (firstUnresolved) return firstUnresolved;
    // Mixed `confirmed` and `excluded` across tied earliest observations: first writer is ambiguous.
    return { status: 'unresolved', reason: 'time-unknown', citation: baseCitation, sources: [] };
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
  // Only cut observations not definitively excluded (same session or strictly after dest)
  // leave whole-note eligibility unresolved.
  const anyRelevantCut = allTargetLines.some((l) => {
    if (!isCutObs(l.obs) || l.key === dest.key) return false;
    if (l.session !== undefined && l.session === dest.session) return false;
    return compareOrder({ session: l.session, write_id: l.obs.write_id, when: l.when }) !== 'no';
  });
  // Unidentified non-human observations (including any lacking `line_id`) could belong to
  // `dest.session` (disqualifying ownership) or to another session.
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
  const otherOrder = anyOf(otherOrders);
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

  // Index write metadata by visible line identity for missing-line destinations only.
  // Never borrow metadata across different write IDs for an already-read observation.
  const writeByPlace = new Map<string, WriteHint>();
  if (input.writes.state === 'read') {
    for (const write of input.writes.records) {
      if (!can(write.vault)) continue;
      const t = timeOf(write.t);
      const session = sessionOf(write.write_id);
      for (const line of write.lines) {
        const key = placeKey({ vault: write.vault, note: write.note, line_id: line.line_id });
        const existing = writeByPlace.get(key);
        if (!existing || (t !== undefined && (existing.t === undefined || t < existing.t))) {
          writeByPlace.set(key, {
            write_id: write.write_id,
            ...(t === undefined ? {} : { t, rawT: write.t }),
            ...(session === undefined ? {} : { session }),
          });
        }
      }
    }
  }

  // Pass 1: Visible destination observations read in `input.lines`.
  // Uses only the observation's own coherent `session`, `write_id`, and `when` from `linesOf`.
  for (const line of lines.all) {
    const served = edges.served(line);
    const named = edges.relations(line).filter(({ name }) => name !== 'src');
    if (named.length === 0) continue;

    const isCut = isCutObs(line.obs);
    const category = line.obs.category;
    const replaced = hasVisibleReplacement(line.obs, can);
    const lineTime = timeOfLine(line);
    const dest: DestinationMeta = {
      key: line.key,
      place: line.place,
      ...(line.session === undefined ? {} : { session: line.session }),
      ...(line.obs.write_id === undefined ? {} : { write_id: line.obs.write_id }),
      when: line.when,
      isCut,
      hasLine: true,
    };
    const base = {
      key: line.key,
      place: line.place,
      ...(replaced ? { replaced: true } : {}),
      ...(line.obs.write_id === undefined ? {} : { write_id: line.obs.write_id }),
      ...(lineTime === undefined ? {} : { t: lineTime }),
    };

    for (const edge of named) {
      const outcome = evaluateCitationEdge(
        dest,
        edge,
        served.has(noteKey(noteOf(edge.to))),
        window,
        lines,
        can,
      );
      if (outcome.status === 'excluded') continue;
      if (outcome.status === 'unresolved') {
        addToBucket(
          unresolved,
          {
            ...base,
            ...(!isCut && category.trim() !== '' ? { category } : {}),
          },
          outcome.citation,
          outcome.reason,
        );
        continue;
      }

      if (isCut) {
        addToBucket(
          unclassified,
          { ...base, unclassifiedReason: 'cut-destination' },
          outcome.citation,
        );
      } else if (category.trim() === '') {
        addToBucket(
          unclassified,
          { ...base, unclassifiedReason: 'missing-category' },
          outcome.citation,
        );
      } else if (category === 'decision') {
        addToBucket(decisions, { ...base, category: 'decision' }, outcome.citation);
      } else {
        addToBucket(nonDecisions, { ...base, category }, outcome.citation);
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
        const targetLine = targetPlace.line_id === undefined ? undefined : lines.get(targetPlace);
        addToBucket(
          unresolved,
          {
            key: `${noteKey(place)}${SEP}missing-identity`,
            place,
          },
          buildTargetCitation(link.name, targetPlace, targetLine, can),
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
      const hint = writeByPlace.get(fromKey);
      const dest: DestinationMeta = {
        key: fromKey,
        place: fromPlace,
        ...(hint?.session === undefined ? {} : { session: hint.session }),
        ...(hint?.write_id === undefined ? {} : { write_id: hint.write_id }),
        ...(hint?.t === undefined ? {} : { when: { from: hint.t, to: hint.t + 999 } }),
        isCut: false,
        hasLine: false,
      };
      const outcome = evaluateCitationEdge(
        dest,
        { name: link.name, to: targetPlace },
        servedByLine.get(fromKey)?.has(noteKey(noteOf(targetPlace))) ?? false,
        window,
        lines,
        can,
      );
      if (outcome.status === 'excluded') continue;

      const reason: UnresolvedReason =
        outcome.status === 'unresolved' ? outcome.reason : 'missing-line';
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
