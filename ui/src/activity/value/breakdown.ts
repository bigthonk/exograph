// Distinct downstream decision breakdown alongside cross-session citation counts.
// Keyed by visible observation identity (vault, note, line_id), never by wording.
// Confirmed citations always come from read destination observations and pass the same
// strict cross-session eligibility rule as `reused` (read-set evidence, in-window timing,
// distinct sessions, earlier non-cut source, and whole-note ownership across all visible
// writes). Records whose eligibility or destination observation cannot be verified stay
// in `unresolved` (grouped once per destination identity) and never inflate confirmed counts.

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

interface DestinationMeta {
  key: string;
  place: PlaceRef;
  session?: string;
  write_id?: string;
  when?: Moment;
  isCut: boolean;
  hasLine: boolean;
}

type EdgeOutcome =
  | { status: 'excluded' }
  | { status: 'confirmed'; citation: DownstreamCitation }
  | { status: 'unresolved'; reason: UnresolvedReason; citation: DownstreamCitation };

function noteOf({ vault, note }: NoteRef): NoteRef {
  return { vault, note };
}

function anyOf(answers: readonly Answer[]): Answer {
  return answers.includes('yes') ? 'yes' : answers.includes('unsure') ? 'unsure' : 'no';
}

function isCutObs(obs: ObsLine): boolean {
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
 * Shared cross-session citation eligibility rule for one outgoing non-`src` relation edge.
 * Applies the exact same requirements (read-set evidence, in-window timing, coherent
 * session identity, earlier non-cut source, and whole-note ownership over all visible
 * writes) to normal, cut, and missing destinations alike.
 */
function evaluateEdge(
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
    };
  }

  const inside = isWithin(destWhen, window);
  if (inside === 'no') return { status: 'excluded' };

  if (dest.session === undefined) {
    return {
      status: 'unresolved',
      reason: dest.isCut ? 'cut-destination' : dest.hasLine ? 'session-unknown' : 'missing-line',
      citation: baseCitation,
    };
  }

  const destWrite = { session: dest.session, write_id: dest.write_id, when: destWhen };
  const compareOrder = (source: {
    session?: string | undefined;
    write_id?: string | undefined;
    when: Moment;
  }): Answer => precedesWrite(source, destWrite);

  // Line-level link.
  if (edge.to.line_id !== undefined) {
    if (!targetLine || isCutObs(targetLine.obs)) {
      return { status: 'unresolved', reason: 'line-missing', citation: baseCitation };
    }
    if (targetLine.session === undefined) {
      if (targetLine.obs.author.kind === 'human') return { status: 'excluded' };
      const ordered = compareOrder({ when: targetLine.when });
      return ordered === 'no'
        ? { status: 'excluded' }
        : { status: 'unresolved', reason: 'session-unknown', citation: baseCitation };
    }
    if (targetLine.session === dest.session) return { status: 'excluded' };
    const ordered = compareOrder({
      session: targetLine.session,
      write_id: targetLine.obs.write_id,
      when: targetLine.when,
    });
    if (ordered === 'no') return { status: 'excluded' };
    if (ordered === 'unsure' || inside === 'unsure') {
      return { status: 'unresolved', reason: 'time-unknown', citation: baseCitation };
    }
    return dest.hasLine
      ? { status: 'confirmed', citation: baseCitation }
      : { status: 'unresolved', reason: 'missing-line', citation: baseCitation };
  }

  // Whole-note link: check same-session ownership across ALL visible writes to the note
  // (before line deduplication), matching `reused`.
  const targetNote = noteOf(edge.to);
  const sameSessionWrites = lines
    .writesOf(targetNote)
    .filter((w) => w.session === dest.session && w.write_id !== dest.write_id);
  const sameSessionOrder = anyOf(sameSessionWrites.map(compareOrder));
  if (sameSessionOrder === 'yes') return { status: 'excluded' };

  const allTargetLines = lines.of(targetNote);
  const anyCutTarget = allTargetLines.some((l) => isCutObs(l.obs));
  const unknownSessionSource = allTargetLines.some(
    (l) =>
      l.session === undefined &&
      l.obs.author.kind !== 'human' &&
      compareOrder({ when: l.when }) !== 'no',
  );
  const others = allTargetLines.filter(
    (l) =>
      l.session !== undefined &&
      l.session !== dest.session &&
      l.key !== dest.key &&
      !isCutObs(l.obs),
  );
  const otherOrder = anyOf(
    others.map((l) => compareOrder({ session: l.session, write_id: l.obs.write_id, when: l.when })),
  );
  const noteCitation: DownstreamCitation = { relation: edge.name, target: targetNote };

  if (sameSessionOrder === 'unsure') {
    return otherOrder === 'no' && !anyCutTarget && !unknownSessionSource
      ? { status: 'excluded' }
      : { status: 'unresolved', reason: 'time-unknown', citation: noteCitation };
  }

  if (otherOrder === 'yes') {
    if (inside !== 'yes') {
      return { status: 'unresolved', reason: 'time-unknown', citation: noteCitation };
    }
    return dest.hasLine
      ? { status: 'confirmed', citation: noteCitation }
      : { status: 'unresolved', reason: 'missing-line', citation: noteCitation };
  }
  if (otherOrder === 'unsure') {
    return { status: 'unresolved', reason: 'time-unknown', citation: noteCitation };
  }
  if (anyCutTarget) {
    return { status: 'unresolved', reason: 'line-missing', citation: noteCitation };
  }
  if (unknownSessionSource) {
    return { status: 'unresolved', reason: 'session-unknown', citation: noteCitation };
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
      const outcome = evaluateEdge(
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
      const outcome = evaluateEdge(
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
