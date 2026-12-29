// Distinct downstream decision breakdown alongside cross-session citation counts.
// Keyed by visible observation identity (vault, note, line_id), never by wording.
// Separates repeated citations within one observation from distinct downstream decisions,
// non-decision lines, and records whose destination cannot be classified.

import type { ObsLine } from '../../api/generated';
import {
  isBefore,
  isNote,
  isWithin,
  noteKey,
  placeKey,
  precedes,
  sessionOf,
  timeOf,
  type Edges,
  type Line,
  type Lines,
  type Window,
} from './records';
import type {
  DownstreamBreakdown,
  DownstreamCitation,
  DownstreamGroup,
  NoteRef,
  PlaceRef,
  UnclassifiedReason,
  ValueInput,
} from './types';

const SEP = '\u0000';

interface GroupBuilder {
  key: string;
  place: PlaceRef;
  category?: string;
  unclassifiedReason?: UnclassifiedReason;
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

function noteOf({ vault, note }: NoteRef): NoteRef {
  return { vault, note };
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
  init: Omit<GroupBuilder, 'citations'>,
  citation: DownstreamCitation,
) {
  let group = bucket.get(init.key);
  if (!group) {
    group = { ...init, citations: new Map() };
    bucket.set(init.key, group);
  }
  const key = citationKey(citation);
  if (!group.citations.has(key)) group.citations.set(key, citation);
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
      ...(group.replaced ? { replaced: true } : {}),
      ...(group.write_id === undefined ? {} : { write_id: group.write_id }),
      ...(group.t === undefined ? {} : { t: group.t }),
      citations,
    });
  }
  return { groups, citationCount };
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

  // Index write metadata by visible line identity to check timing/session on missing or cut lines.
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
  for (const line of lines.all) {
    const isCut = Boolean(line.obs.cut || line.obs.loc.cut);
    const hint = writeByPlace.get(line.key);
    const session = line.session ?? (isCut ? hint?.session : undefined);
    const when =
      isCut && !line.exact && hint?.t !== undefined
        ? { from: hint.t, to: hint.t + 999 }
        : line.when;
    const inside = isWithin(when, window);
    if (inside === 'no') continue;
    // Non-cut lines must have a known session and confirmed in-window timing, matching `reused`.
    if (!isCut && (session === undefined || inside !== 'yes')) continue;

    const served = edges.served(line);
    const named = edges.relations(line).filter(({ name }) => name !== 'src');
    if (named.length === 0) continue;

    const category = line.obs.category.trim();
    const replaced = hasVisibleReplacement(line.obs, can);
    const lineTime = timeOfLine(line) ?? (isCut ? hint?.rawT : undefined);
    const writeId = line.obs.write_id ?? (isCut ? hint?.write_id : undefined);

    for (const { name, to } of named) {
      const targetNote = noteOf(to);
      if (!served.has(noteKey(targetNote))) continue;

      let citation: DownstreamCitation | undefined;
      if (to.line_id !== undefined) {
        const target = lines.get(to);
        if (!target) continue;
        if (session !== undefined) {
          if (target.session === undefined || target.session === session) continue;
          const ordered =
            line.session !== undefined ? precedes(target, line) : isBefore(target.when, when);
          if (isCut ? ordered === 'no' : ordered !== 'yes') continue;
        } else {
          // A cut observation without a session cannot rule out same-session writes,
          // so only include it if the target has a recorded earlier session write.
          if (target.session === undefined || isBefore(target.when, when) === 'no') continue;
        }
        const targetTime = timeOfLine(target);
        citation = {
          relation: name,
          target: target.place,
          ...(hasVisibleReplacement(target.obs, can) ? { replaced: true } : {}),
          ...(target.obs.write_id === undefined ? {} : { write_id: target.obs.write_id }),
          ...(targetTime === undefined ? {} : { t: targetTime }),
        };
      } else {
        const written = lines
          .of(targetNote)
          .filter((l) => l.session !== undefined && l.key !== line.key);
        if (session !== undefined) {
          if (
            written.some(
              (l) =>
                l.session === session &&
                (line.session !== undefined ? precedes(l, line) : isBefore(l.when, when)) !== 'no',
            )
          ) {
            continue;
          }
          const earlierOthers = written.filter(
            (l) =>
              l.session !== session &&
              (line.session !== undefined ? precedes(l, line) : isBefore(l.when, when)) === 'yes',
          );
          if (earlierOthers.length === 0) continue;
        } else if (!written.some((l) => isBefore(l.when, when) !== 'no')) {
          continue;
        }
        citation = { relation: name, target: targetNote };
      }

      const base = {
        key: line.key,
        place: line.place,
        ...(replaced ? { replaced: true } : {}),
        ...(writeId === undefined ? {} : { write_id: writeId }),
        ...(lineTime === undefined ? {} : { t: lineTime }),
      };

      if (isCut) {
        addToBucket(unclassified, { ...base, unclassifiedReason: 'cut-destination' }, citation);
      } else if (category === '') {
        addToBucket(unclassified, { ...base, unclassifiedReason: 'missing-category' }, citation);
      } else if (category === 'decision') {
        addToBucket(decisions, { ...base, category: 'decision' }, citation);
      } else {
        addToBucket(nonDecisions, { ...base, category }, citation);
      }
    }
  }

  // Pass 2: Outgoing relation links in readable vaults whose destination has no observation
  // identity (`line_id`) or whose observation line was not read into `input.lines`.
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
      const targetLine = targetPlace.line_id === undefined ? undefined : lines.get(targetPlace);
      const targetTime = targetLine ? timeOfLine(targetLine) : undefined;
      const citation: DownstreamCitation = {
        relation: link.name,
        target: targetPlace,
        ...(targetLine && hasVisibleReplacement(targetLine.obs, can) ? { replaced: true } : {}),
        ...(targetLine?.obs.write_id === undefined ? {} : { write_id: targetLine.obs.write_id }),
        ...(targetTime === undefined ? {} : { t: targetTime }),
      };

      if (link.from.line_id === undefined) {
        const place: NoteRef = { vault: link.from.vault, note: link.from.note };
        addToBucket(
          unclassified,
          {
            key: `${noteKey(place)}${SEP}missing-identity`,
            place,
            unclassifiedReason: 'missing-identity',
          },
          citation,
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
      if (!servedByLine.get(fromKey)?.has(noteKey(targetPlace))) continue;

      const hint = writeByPlace.get(fromKey);
      if (hint?.t !== undefined && isWithin({ from: hint.t, to: hint.t + 999 }, window) === 'no') {
        continue;
      }
      if (targetLine) {
        if (hint?.session !== undefined && targetLine.session === hint.session) continue;
        if (
          hint?.t !== undefined &&
          isBefore(targetLine.when, { from: hint.t, to: hint.t + 999 }) === 'no'
        ) {
          continue;
        }
      } else if (targetPlace.line_id === undefined) {
        const written = lines.of(targetPlace).filter((l) => l.session !== undefined);
        if (
          written.length > 0 &&
          !written.some(
            (l) =>
              (hint?.session === undefined || l.session !== hint.session) &&
              (hint?.t === undefined ||
                isBefore(l.when, { from: hint.t, to: hint.t + 999 }) !== 'no'),
          )
        ) {
          continue;
        }
      }
      addToBucket(
        unclassified,
        {
          key: fromKey,
          place: fromPlace,
          unclassifiedReason: 'missing-line',
          ...(hint?.write_id === undefined ? {} : { write_id: hint.write_id }),
          ...(hint?.rawT === undefined ? {} : { t: hint.rawT }),
        },
        citation,
      );
    }
  }

  const d = finalizeBucket(decisions);
  const n = finalizeBucket(nonDecisions);
  const u = finalizeBucket(unclassified);

  return {
    citations: d.citationCount + n.citationCount + u.citationCount,
    decisions: d.groups,
    decisionCitations: d.citationCount,
    nonDecisions: n.groups,
    nonDecisionCitations: n.citationCount,
    unclassified: u.groups,
    unclassifiedCitations: u.citationCount,
  };
}
