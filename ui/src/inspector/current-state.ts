// Current-state evaluation for a selected line in the Inspector (issue #970).
// Pure functions, no React: given a selected observation line, the selected effective
// date, its incoming relation links, and the loaded forward replacement/contradiction
// nodes (already filtered by caller access), determines whether the line is current,
// replaced, withdrawn, disputed, or unverifiable, and identifies any applicable
// successor(s), branches, conflicts, and upcoming changes without picking a winner
// on ambiguity or leaking hidden successors.

import type { ApiError } from '../api/client';
import type { NoteLoc, ObsLine } from '../api/generated';
import { firstReplacementStart, parseLine } from '../provenance';
import { dayOf } from './ticks';

/** The five verified verdicts for a selected line on an effective date. */
export type CurrentState = 'current' | 'replaced' | 'withdrawn' | 'disputed' | 'unverifiable';

/** Direction of active contradictions when a line or successor is `disputed`. */
export type ConflictDirection = 'none' | 'incoming' | 'outgoing' | 'both';

/** Maximum number of successor/contradiction nodes inspected before marking truncated. */
export const MAX_CHAIN_NODES = 40;

/** Maximum number of incoming `links` pages inspected per line before marking incomplete. */
export const MAX_LINK_PAGES = 10;

const WITHDRAWN_CATEGORIES = new Set(['withdrawn', 'retracted']);

/** Canonical key for one line location: vault, note path, and line id. */
export function lineLocKey(loc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>): string {
  return `${loc.vault}\n${loc.note}\n${loc.line_id ?? ''}`;
}

/** Canonical key for one outgoing contradiction target from a specific line. */
export function outgoingContradictionKey(
  fromLoc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>,
  target: string,
  lineId: string,
): string {
  return `${lineLocKey(fromLoc)}\n${target}\n${lineId}`;
}

/** Whether a line record or its location/validity was truncated by the server byte cap. */
export function isRecordCut(line: Pick<ObsLine, 'cut' | 'loc' | 'valid'>): boolean {
  return Boolean(line.cut || line.loc.cut || line.valid?.cut);
}

/** A loaded node in the forward replacement or contradiction graph. */
export type ResolvedNode =
  | {
      status: 'loaded';
      loc: NoteLoc;
      line: ObsLine;
      raw: string | undefined;
      /** Incoming relation links for this node, when loaded. */
      incoming?: IncomingLinkSummary | undefined;
    }
  | {
      /** Inaccessible or missing under the caller's read scope: details must be withheld. */
      status: 'hidden';
    }
  | {
      /** Pointer or lookup named more than one note. */
      status: 'ambiguous';
    }
  | {
      /** Lookup failed due to a transient/server error, or stopped at the walk budget. */
      status: 'error';
      error?: ApiError | undefined;
      reason?: string | undefined;
    };

/** Incoming relation edges (`links` direction: 'in', kind: ['relation']) for one line. */
export interface IncomingLinkSummary {
  /** False when the call failed, was cut, had no line_id, had malformed edges, or hit the cap. */
  complete: boolean;
  /** True when the server still had more pages (`more: true`) after the page cap. */
  truncated?: boolean | undefined;
  /** True when the `links` response itself had `cut: true`. */
  cut?: boolean | undefined;
  /** True when access was denied (403/404) while reading incoming links. */
  accessDenied?: boolean | undefined;
  /** Count of incoming supersedes/contradicts edges missing a note location or line id. */
  malformedEdges?: number | undefined;
  /** At least one malformed edge records a replacement, even without a usable origin. */
  hasMalformedSupersedes?: boolean | undefined;
  error?: ApiError | undefined;
  /** Incoming `supersedes` edge origins (deduplicated with `superseded_by`). */
  supersedes: readonly NoteLoc[];
  /** Incoming `contradicts` edge origins. */
  contradicts: readonly NoteLoc[];
}

/** One readable line referenced as a successor, conflict, or upcoming change. */
export interface ReadableLineRef {
  loc: NoteLoc;
  body: string;
  validFrom: string | undefined;
  validTo: string | undefined;
  written: string | undefined;
  category: string;
  provenance: ObsLine['provenance'];
}

/** A terminal successor reached along active replacements on `day`. */
export interface ApplicableSuccessor extends ReadableLineRef {
  /** Minimum replacement hops from the selected line (1 = direct, 2 = through two replacements). */
  hops: number;
  /** Standing of this terminal successor on `day`. */
  state: 'current' | 'withdrawn' | 'disputed' | 'unverifiable';
  /** Active conflicts against this terminal successor on `day`. */
  conflicts: readonly ReadableLineRef[];
  /** Direction of active contradictions on this terminal successor when `state === 'disputed'`. */
  conflictDirection: ConflictDirection;
  /** Future changes scheduled on this terminal successor after `day`. */
  upcoming: readonly UpcomingChange[];
  /** Reason when `state === 'unverifiable'`. */
  unverifiableReason?: string | undefined;
}

/** A readable replacement or contradiction scheduled to take effect after `day`. */
export interface UpcomingChange {
  kind: 'replacement' | 'contradiction';
  effectiveFrom: string;
  target: ReadableLineRef;
}

/** Citation summary of the selected line for the historical citation action. */
export interface CitationSummary {
  sourceCount: number;
  resolvedSourceCount: number;
  unresolvedSourceCount: number;
  anchorCount: number;
  driftedAnchorCount: number;
  unsourced: string | undefined;
  hasAny: boolean;
}

/** Input to `evaluateCurrentState`. */
export interface CurrentStateInput {
  line: ObsLine;
  raw: string | undefined;
  /** Effective day being inspected (`YYYY-MM-DD`). */
  day: string;
  /** Selected `as_of` parameter when viewing a historical date; undefined for Now. */
  asOf: string | undefined;
  /** Vaults the current caller may read (defense-in-depth access check). */
  readableVaults: readonly string[];
  /** Incoming relation links for the selected line. */
  incoming: IncomingLinkSummary;
  /** All loaded/checked successor and contradiction nodes, keyed by `lineLocKey`. */
  nodes: ReadonlyMap<string, ResolvedNode>;
  /**
   * Targets of outgoing `contradicts` pointers from the root or any loaded successor,
   * keyed by `outgoingContradictionKey(fromLoc, pointer.target, pointer.line_id)`.
   */
  outgoingContradictions?: ReadonlyMap<string, ResolvedNode> | undefined;
  /** True when the graph walk stopped at `MAX_CHAIN_NODES`. */
  walkTruncated?: boolean | undefined;
}

/** Complete, UI-ready evaluation for the selected line on `day`. */
export interface CurrentStateEvaluation {
  state: CurrentState;
  /** True when the caller lacks access to the selected line (vault revoked or root 403/404). */
  accessDenied: boolean;
  /** True when `line` starts after `day` (`valid.from > day`), so it is not yet in effect. */
  notYetEffective: boolean;
  /** The effective day evaluated (`YYYY-MM-DD`). */
  day: string;
  /** True when evaluated against an explicit `as_of` date rather than Now. */
  historical: boolean;
  /** Earliest known day this line stopped being current (replacement or withdrawal). */
  endedOn: string | undefined;
  /** Readable terminal successors reached via active replacements on `day`. */
  successors: readonly ApplicableSuccessor[];
  /**
   * True when multiple active terminal successors exist, a replacement cycle occurred,
   * an intermediate/terminal check was incomplete, or a readable successor sits alongside
   * a withheld/unverified branch. When true, the UI must not pick a single winner.
   */
  ambiguous: boolean;
  /** Active readable lines contradicting the selected line (or contradicted by it) on `day`. */
  conflicts: readonly ReadableLineRef[];
  /** Direction of active contradictions when `state === 'disputed'`. */
  conflictDirection: ConflictDirection;
  /** Scheduled replacements or contradictions that take effect after `day`. */
  upcoming: readonly UpcomingChange[];
  /** Count of withheld/inaccessible successors (details are never exposed). */
  withheldSuccessors: number;
  /** Count of withheld/inaccessible contradictions (details are never exposed). */
  withheldContradictions: number;
  /** Count of unverified (error/ambiguous/cut/malformed/truncated) branches or checks. */
  unverifiedBranches: number;
  /**
   * True when replacement verification itself was incomplete (distinct from contradiction
   * failures), so UI sections like Replacement do not claim "Nothing replaced this line".
   */
  replacementChecksIncomplete: boolean;
  /**
   * True when at least one recorded replacement reference (active, future, or chained)
   * could not be verified (cut, errored, malformed, ambiguous, undated, cyclic, or
   * truncated) rather than merely withheld for access.
   */
  hasUnverifiedReplacement: boolean;
  /** Whether a cycle was encountered while walking replacements. */
  cycleDetected: boolean;
  /** Plain reasons explaining why the line is unverifiable or why verification is incomplete. */
  reasons: readonly string[];
  /** Whether a transient lookup failure occurred (so a Retry action is meaningful). */
  retryable: boolean;
  /** Transient API error with the longest server-requested Retry-After delay, if any. */
  retryError?: ApiError | undefined;
  /**
   * Positive allowlist of `lineLocKey`s verified readable (both vault access and `read`/`links`
   * succeeded without access denial or read failure). Contains zero hidden identifiers.
   */
  verifiedReadableKeys: ReadonlySet<string>;
  /**
   * For the selected line and each verified readable line of the graph (by `lineLocKey`),
   * the verified readable lines that directly replace it, from its record and from its
   * incoming links, whatever day they start. A replacement that only an incoming link
   * names is listed here and nowhere on the replaced line's own record. A line with no
   * such replacement has no entry.
   */
  verifiedSuccessors: ReadonlyMap<string, readonly NoteLoc[]>;
  /** Summary of historical citations on the selected line (empty when accessDenied). */
  citations: CitationSummary;
}

const EMPTY_CITATIONS: CitationSummary = {
  sourceCount: 0,
  resolvedSourceCount: 0,
  unresolvedSourceCount: 0,
  anchorCount: 0,
  driftedAnchorCount: 0,
  unsourced: undefined,
  hasAny: false,
};

/** Normalized `YYYY-MM-DD` start day of a line, when recorded. */
export function startDayOf(line: Pick<ObsLine, 'valid'>): string | undefined {
  return line.valid?.from ? dayOf(line.valid.from) : undefined;
}

/** Normalized `YYYY-MM-DD` recorded validity end day of a line, when present. */
export function recordedEndDayOf(line: Pick<ObsLine, 'valid'>): string | undefined {
  return line.valid?.to ? dayOf(line.valid.to) : undefined;
}

/** Normalized explicit `@effective` end day written on the line itself, when known. */
export function explicitEndDay(
  line: Pick<ObsLine, 'valid' | 'superseded_by' | 'cut' | 'loc'>,
  raw: string | undefined,
  incomingSupersedesCount = 0,
  incomingComplete = true,
): string | undefined {
  if (raw !== undefined) {
    const parsedEnd = parseLine(raw).effective?.to;
    return parsedEnd !== undefined ? dayOf(parsedEnd) : undefined;
  }
  const hasAnyReplacement = (line.superseded_by?.length ?? 0) > 0 || incomingSupersedesCount > 0;
  // Only when raw text is unavailable may `valid.to` stand in for an explicit end, and
  // only if the record is not cut, incoming links completed cleanly, and no replacement
  // reference exists.
  if (
    !hasAnyReplacement &&
    incomingComplete &&
    !isRecordCut(line) &&
    line.valid?.to !== undefined
  ) {
    return dayOf(line.valid.to);
  }
  return undefined;
}

/**
 * Positive verification predicate: a node is verified readable only when its vault is
 * caller-readable, its `read` succeeded with a whole record (not cut by the server), and
 * its incoming `links` lookup succeeded whole: no access denial, no server error, and
 * nothing cut, truncated at the page cap, or malformed. A record or a set of links that
 * is only partly known is never offered to the panel as a place to go.
 */
function isNodeVerifiedReadable(
  node: ResolvedNode | undefined,
  readable: ReadonlySet<string>,
): node is Extract<ResolvedNode, { status: 'loaded' }> {
  return (
    node !== undefined &&
    node.status === 'loaded' &&
    readable.has(node.loc.vault) &&
    !isRecordCut(node.line) &&
    node.incoming !== undefined &&
    !node.incoming.accessDenied &&
    node.incoming.error === undefined &&
    !isIncomingIncomplete(node.incoming)
  );
}

/**
 * Whether a loaded line has taken effect on `day`.
 * Uses the exact same valid-start rule (`valid.from`) for roots, successors, and
 * contradictions so undated lines are never inconsistently certified as active/current.
 */
function effectiveTiming(
  line: ObsLine,
  day: string,
): { status: 'active'; from: string } | { status: 'future'; from: string } | { status: 'unknown' } {
  const from = startDayOf(line);
  if (from === undefined) return { status: 'unknown' };
  return from <= day ? { status: 'active', from } : { status: 'future', from };
}

function toReadableRef(loc: NoteLoc, line: ObsLine, raw: string | undefined): ReadableLineRef {
  return {
    loc,
    body: raw === undefined ? '' : parseLine(raw).body,
    validFrom: startDayOf(line),
    validTo: line.valid?.to ? dayOf(line.valid.to) : undefined,
    written: line.written,
    category: line.category,
    provenance: line.provenance,
  };
}

function summarizeCitations(line: ObsLine): CitationSummary {
  const sourceCount = line.sources.length;
  const resolvedSourceCount = line.sources.filter((s) => s.resolved).length;
  const unresolvedSourceCount = sourceCount - resolvedSourceCount;
  const anchorCount = line.anchors.length;
  const driftedAnchorCount = line.anchors.filter((a) => a.drift !== 'none').length;
  return {
    sourceCount,
    resolvedSourceCount,
    unresolvedSourceCount,
    anchorCount,
    driftedAnchorCount,
    unsourced: line.unsourced,
    hasAny: sourceCount > 0 || anchorCount > 0 || line.unsourced !== undefined,
  };
}

/**
 * Deduplicated direct successor locations for a line (from `superseded_by` + incoming `links`),
 * also reporting how many references lacked a `line_id` so they are never silently dropped.
 */
export function partitionDirectSuccessors(
  line: ObsLine,
  incoming?: IncomingLinkSummary,
): { valid: NoteLoc[]; malformed: number } {
  const seen = new Set<string>();
  const valid: NoteLoc[] = [];
  let malformed = 0;
  for (const loc of [...(line.superseded_by ?? []), ...(incoming?.supersedes ?? [])]) {
    if (!loc.line_id) {
      malformed += 1;
      continue;
    }
    const key = lineLocKey(loc);
    if (seen.has(key)) continue;
    seen.add(key);
    valid.push(loc);
  }
  return { valid, malformed };
}

/** Deduplicated direct successor locations with line IDs. */
export function directSuccessorsOf(line: ObsLine, incoming?: IncomingLinkSummary): NoteLoc[] {
  return partitionDirectSuccessors(line, incoming).valid;
}

function pickRetryError(
  current: ApiError | undefined,
  candidate: ApiError | undefined,
): ApiError | undefined {
  if (!candidate) return current;
  if (!current) return candidate;
  return (candidate.retryAfter ?? 0) > (current.retryAfter ?? 0) ? candidate : current;
}

function isIncomingIncomplete(incoming: IncomingLinkSummary | undefined): boolean {
  return (
    !incoming ||
    !incoming.complete ||
    Boolean(incoming.truncated) ||
    Boolean(incoming.cut) ||
    (incoming.malformedEdges ?? 0) > 0
  );
}

type LineActivity =
  | { status: 'active' }
  | { status: 'stopped' }
  | { status: 'unknown'; retryable: boolean; retryError: ApiError | undefined };

/**
 * Checks whether a single loaded line (such as a contradiction or contradiction target)
 * has already ended or been replaced on or before `day`, propagating transient retry
 * metadata from nested replacement reads and refusing to let cut records clear a dispute.
 */
function lineStoppedByDay(
  line: ObsLine,
  raw: string | undefined,
  day: string,
  readable: ReadonlySet<string>,
  nodes: ReadonlyMap<string, ResolvedNode>,
  incoming?: IncomingLinkSummary,
  visited = new Set<string>(),
): LineActivity {
  const from = startDayOf(line);
  if (from === undefined) return { status: 'unknown', retryable: false, retryError: undefined };
  if (from > day) return { status: 'stopped' };
  if (WITHDRAWN_CATEGORIES.has(line.category)) return { status: 'stopped' };
  const incomingBad = incoming !== undefined && isIncomingIncomplete(incoming);
  const ownEnd = explicitEndDay(line, raw, incoming?.supersedes.length ?? 0, !incomingBad);
  if (ownEnd !== undefined && ownEnd <= day) return { status: 'stopped' };

  const { valid: successors, malformed } = partitionDirectSuccessors(line, incoming);
  let retryable = Boolean(incoming?.error);
  let retryError = incoming?.error;

  if (successors.length === 0) {
    if (isRecordCut(line) || malformed > 0 || incomingBad) {
      return { status: 'unknown', retryable, retryError };
    }
    // A recorded end that is not the line's own `@effective` end, with no replacement to
    // explain it: the line is neither known to hold nor known to have stopped.
    const unexplainedEnd = recordedEndDayOf(line);
    if (unexplainedEnd !== undefined && unexplainedEnd <= day) {
      return { status: 'unknown', retryable, retryError };
    }
    return { status: 'active' };
  }

  let hasUnknown = malformed > 0 || incomingBad;
  const lineCut = isRecordCut(line);

  for (const loc of successors) {
    const key = lineLocKey(loc);
    if (visited.has(key)) {
      hasUnknown = true;
      continue;
    }
    // A replacement that is outside the caller's access, missing, or refused (403/404) is
    // not a read replacement: an end derived for this line from one cannot settle that the
    // line stopped, any more than a replacement that failed to load (503) can.
    if (!readable.has(loc.vault)) {
      hasUnknown = true;
      continue;
    }
    const node = nodes.get(key);
    if (
      !node ||
      node.status === 'hidden' ||
      (node.status === 'loaded' && node.incoming?.accessDenied)
    ) {
      hasUnknown = true;
      continue;
    }
    if (node.status === 'error') {
      hasUnknown = true;
      retryable = true;
      retryError = pickRetryError(retryError, node.error);
      continue;
    }
    if (node.status === 'ambiguous') {
      hasUnknown = true;
      continue;
    }
    // Require verified incoming links on the contradiction's replacement before letting
    // it clear the dispute; propagate transient retry metadata if that check failed.
    if (node.incoming?.error) {
      hasUnknown = true;
      retryable = true;
      retryError = pickRetryError(retryError, node.incoming.error);
      continue;
    }
    if (isRecordCut(node.line) || isIncomingIncomplete(node.incoming)) {
      hasUnknown = true;
      continue;
    }
    const timing = effectiveTiming(node.line, day);
    if (timing.status === 'active') return { status: 'stopped' };
    if (timing.status === 'unknown') hasUnknown = true;
  }

  const validEnd = recordedEndDayOf(line);
  if (validEnd !== undefined && validEnd <= day) {
    hasUnknown = true;
  }
  if (hasUnknown || lineCut) {
    return { status: 'unknown', retryable, retryError };
  }
  return { status: 'active' };
}

interface ConflictAnalysis {
  active: ReadableLineRef[];
  upcoming: UpcomingChange[];
  withheld: number;
  unverified: number;
  reasons: string[];
  retryable: boolean;
  retryError: ApiError | undefined;
}

function analyzeIncomingContradictions(
  incoming: IncomingLinkSummary,
  day: string,
  readable: ReadonlySet<string>,
  nodes: ReadonlyMap<string, ResolvedNode>,
): ConflictAnalysis {
  const active: ReadableLineRef[] = [];
  const upcoming: UpcomingChange[] = [];
  const seen = new Set<string>();
  let withheld = 0;
  let unverified = 0;
  const reasons: string[] = [];
  let retryable = false;
  let retryError: ApiError | undefined;

  for (const loc of incoming.contradicts) {
    if (!loc.line_id) {
      unverified += 1;
      reasons.push('A contradicting line reference has no line id and could not be verified.');
      continue;
    }
    const key = lineLocKey(loc);
    if (seen.has(key)) continue;
    seen.add(key);
    if (!readable.has(loc.vault)) {
      withheld += 1;
      continue;
    }
    const node = nodes.get(key);
    if (!node || node.status === 'hidden') {
      withheld += 1;
      continue;
    }
    if (node.status === 'ambiguous') {
      unverified += 1;
      reasons.push('A contradicting line reference is ambiguous.');
      continue;
    }
    if (node.status === 'error') {
      unverified += 1;
      retryable = true;
      retryError = pickRetryError(retryError, node.error);
      reasons.push('A contradicting line could not be read.');
      continue;
    }
    if (node.incoming?.accessDenied) {
      withheld += 1;
      continue;
    }
    if (node.incoming?.error) {
      unverified += 1;
      retryable = true;
      retryError = pickRetryError(retryError, node.incoming.error);
      reasons.push('Incoming links on a contradicting line could not be verified.');
      continue;
    }
    const timing = effectiveTiming(node.line, day);
    if (timing.status === 'future') {
      if (isRecordCut(node.line) || isIncomingIncomplete(node.incoming)) {
        unverified += 1;
        reasons.push('A scheduled contradiction record was incomplete and could not be verified.');
        continue;
      }
      upcoming.push({
        kind: 'contradiction',
        effectiveFrom: timing.from,
        target: toReadableRef(node.loc, node.line, node.raw),
      });
      continue;
    }
    if (timing.status === 'unknown') {
      unverified += 1;
      reasons.push(
        'A contradicting line has no effective date, so its standing cannot be verified.',
      );
      continue;
    }
    const activity = lineStoppedByDay(
      node.line,
      node.raw,
      day,
      readable,
      nodes,
      node.incoming,
      new Set([key]),
    );
    if (activity.status === 'stopped') continue;
    if (activity.status === 'unknown') {
      unverified += 1;
      if (activity.retryable) {
        retryable = true;
        retryError = pickRetryError(retryError, activity.retryError);
      }
      reasons.push('Could not verify whether a contradicting line is still active.');
      continue;
    }
    active.push(toReadableRef(node.loc, node.line, node.raw));
  }

  return { active, upcoming, withheld, unverified, reasons, retryable, retryError };
}

function analyzeOutgoingContradictions(
  fromLine: ObsLine,
  day: string,
  readable: ReadonlySet<string>,
  nodes: ReadonlyMap<string, ResolvedNode>,
  outgoingContradictions: ReadonlyMap<string, ResolvedNode> | undefined,
): ConflictAnalysis {
  const active: ReadableLineRef[] = [];
  const upcoming: UpcomingChange[] = [];
  const seen = new Set<string>();
  let withheld = 0;
  let unverified = 0;
  const reasons: string[] = [];
  let retryable = false;
  let retryError: ApiError | undefined;

  for (const pointer of fromLine.pointers.filter((p) => p.type === 'contradicts')) {
    if (!pointer.resolved) {
      unverified += 1;
      reasons.push('The line this contradiction points to is unresolved.');
      continue;
    }
    const outKey = outgoingContradictionKey(fromLine.loc, pointer.target, pointer.line_id);
    const node = outgoingContradictions?.get(outKey);
    if (!node || node.status === 'hidden') {
      withheld += 1;
      continue;
    }
    if (node.status === 'ambiguous') {
      unverified += 1;
      reasons.push('The line this contradiction points to is ambiguous.');
      continue;
    }
    if (node.status === 'error') {
      unverified += 1;
      retryable = true;
      retryError = pickRetryError(retryError, node.error);
      reasons.push('The contradicted line could not be read.');
      continue;
    }
    if (!readable.has(node.loc.vault) || node.incoming?.accessDenied) {
      withheld += 1;
      continue;
    }
    if (node.incoming?.error) {
      unverified += 1;
      retryable = true;
      retryError = pickRetryError(retryError, node.incoming.error);
      reasons.push('Incoming links on the contradicted line could not be verified.');
      continue;
    }
    const timing = effectiveTiming(node.line, day);
    if (timing.status === 'future') {
      if (isRecordCut(node.line) || isIncomingIncomplete(node.incoming)) {
        unverified += 1;
        reasons.push(
          'The scheduled contradicted line record was incomplete and could not be verified.',
        );
        continue;
      }
      upcoming.push({
        kind: 'contradiction',
        effectiveFrom: timing.from,
        target: toReadableRef(node.loc, node.line, node.raw),
      });
      continue;
    }
    if (timing.status === 'unknown') {
      unverified += 1;
      reasons.push(
        'The contradicted line has no effective date, so its standing cannot be verified.',
      );
      continue;
    }
    const targetKey = lineLocKey(node.loc);
    const activity = lineStoppedByDay(
      node.line,
      node.raw,
      day,
      readable,
      nodes,
      node.incoming,
      new Set([targetKey]),
    );
    if (activity.status === 'stopped') continue;
    if (activity.status === 'unknown') {
      unverified += 1;
      if (activity.retryable) {
        retryable = true;
        retryError = pickRetryError(retryError, activity.retryError);
      }
      reasons.push('Could not verify whether the contradicted line is still active.');
      continue;
    }
    if (!seen.has(targetKey)) {
      seen.add(targetKey);
      active.push(toReadableRef(node.loc, node.line, node.raw));
    }
  }

  return { active, upcoming, withheld, unverified, reasons, retryable, retryError };
}

function mergeConflictAnalyses(
  a: ConflictAnalysis | undefined,
  b: ConflictAnalysis | undefined,
): ConflictAnalysis {
  const active: ReadableLineRef[] = [];
  const seen = new Set<string>();
  for (const item of [...(a?.active ?? []), ...(b?.active ?? [])]) {
    const k = lineLocKey(item.loc);
    if (seen.has(k)) continue;
    seen.add(k);
    active.push(item);
  }
  const upcoming = [...(a?.upcoming ?? []), ...(b?.upcoming ?? [])];
  let retryError = pickRetryError(a?.retryError, b?.retryError);
  const retryable = Boolean(a?.retryable || b?.retryable);
  if (!retryable) retryError = undefined;
  return {
    active,
    upcoming,
    withheld: (a?.withheld ?? 0) + (b?.withheld ?? 0),
    unverified: (a?.unverified ?? 0) + (b?.unverified ?? 0),
    reasons: [...(a?.reasons ?? []), ...(b?.reasons ?? [])],
    retryable,
    retryError,
  };
}

function conflictDirectionOf(
  incoming: ConflictAnalysis | undefined,
  outgoing: ConflictAnalysis | undefined,
): ConflictDirection {
  const hasIn = (incoming?.active.length ?? 0) > 0;
  const hasOut = (outgoing?.active.length ?? 0) > 0;
  if (hasIn && hasOut) return 'both';
  if (hasIn) return 'incoming';
  if (hasOut) return 'outgoing';
  return 'none';
}

function dedupeStrings(values: readonly string[]): string[] {
  return [...new Set(values)];
}

/**
 * Evaluates the current state of `input.line` as of `input.day` using only the
 * caller-visible data in `input`. Never picks a winner on branches, cycles, or
 * conflicts, never leaks hidden successors, bounds graph traversal with cycle detection,
 * and distinguishes missing/incomplete data from verified negative results.
 */
export function evaluateCurrentState(input: CurrentStateInput): CurrentStateEvaluation {
  const evaluation = evaluateStanding(input);
  const verifiedSuccessors = new Map<string, readonly NoteLoc[]>();
  if (!evaluation.accessDenied) {
    const replacedBy = (
      ownKey: string,
      line: ObsLine,
      incoming: IncomingLinkSummary | undefined,
    ) => {
      const successors: NoteLoc[] = [];
      for (const loc of directSuccessorsOf(line, incoming)) {
        const key = lineLocKey(loc);
        const node = input.nodes.get(key);
        if (
          key !== ownKey &&
          node?.status === 'loaded' &&
          evaluation.verifiedReadableKeys.has(key)
        ) {
          successors.push(node.loc);
        }
      }
      if (successors.length > 0) verifiedSuccessors.set(ownKey, successors);
    };
    const rootKey = lineLocKey(input.line.loc);
    replacedBy(rootKey, input.line, input.incoming);
    for (const [key, node] of input.nodes) {
      if (key !== rootKey && node.status === 'loaded' && evaluation.verifiedReadableKeys.has(key)) {
        replacedBy(key, node.line, node.incoming);
      }
    }
  }
  return { ...evaluation, verifiedSuccessors };
}

function evaluateStanding(
  input: CurrentStateInput,
): Omit<CurrentStateEvaluation, 'verifiedSuccessors'> {
  const { line, raw, day, asOf, incoming, nodes, outgoingContradictions, walkTruncated } = input;
  const historical = asOf !== undefined;
  const readable = new Set(input.readableVaults);
  const rootKey = lineLocKey(line.loc);

  // Defense in depth: if the caller no longer has read access to the selected line's vault
  // or reading incoming links on the root was access-denied (403/404), withhold all details
  // (including citations and any external successor allowlist).
  if (!readable.has(line.loc.vault) || incoming.accessDenied) {
    return {
      state: 'unverifiable',
      accessDenied: true,
      notYetEffective: false,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: false,
      conflicts: [],
      conflictDirection: 'none',
      upcoming: [],
      withheldSuccessors: 0,
      withheldContradictions: 0,
      unverifiedBranches: 0,
      replacementChecksIncomplete: true,
      hasUnverifiedReplacement: false,
      cycleDetected: false,
      reasons: ['Your current access does not include this line, so status cannot be verified.'],
      retryable: false,
      verifiedReadableKeys: new Set(),
      citations: EMPTY_CITATIONS,
    };
  }

  const citations = summarizeCitations(line);
  // Positive allowlist of locations confirmed readable (vault allowed, read succeeded,
  // and incoming links succeeded without access denial or server error).
  const verifiedReadableKeys = new Set<string>([rootKey]);
  for (const [key, node] of nodes) {
    if (isNodeVerifiedReadable(node, readable)) {
      verifiedReadableKeys.add(key);
    }
  }

  const reasons: string[] = [];
  let retryable = false;
  let retryError: ApiError | undefined;
  let withheldSuccessors = 0;
  let withheldContradictions = 0;
  let unverifiedBranches = 0;
  let cycleDetected = false;

  const incomingIncomplete = isIncomingIncomplete(incoming);
  if (!line.loc.line_id) {
    reasons.push('This line has no line id, so incoming updates cannot be checked.');
  } else if (incomingIncomplete) {
    if (incoming.error) {
      retryable = true;
      retryError = pickRetryError(retryError, incoming.error);
      reasons.push('Incoming links could not be read from the server.');
    } else if (incoming.truncated) {
      reasons.push('Incoming links exceed the check page limit, so updates may be missing.');
    } else if (incoming.cut) {
      reasons.push('Incoming links were cut by the server byte limit.');
    } else if ((incoming.malformedEdges ?? 0) > 0) {
      unverifiedBranches += incoming.malformedEdges ?? 0;
      reasons.push('An incoming relation link was missing a line id and could not be verified.');
    } else {
      reasons.push('Incoming links could not be verified.');
    }
  }
  if (isRecordCut(line)) {
    reasons.push(
      'This line record was cut by the server, so replacement fields may be incomplete.',
    );
  }
  if (walkTruncated) {
    reasons.push('The replacement chain exceeded the maximum depth inspected.');
    unverifiedBranches += 1;
  }

  // ---- 1. Inspect direct successors of the selected line ----
  const { valid: rootDirect, malformed: rootMalformed } = partitionDirectSuccessors(line, incoming);
  if (rootMalformed > 0) {
    unverifiedBranches += rootMalformed;
    reasons.push('A replacement reference has no line id and could not be verified.');
  }
  const rootServerStart = firstReplacementStart(line, raw);
  const rootServerStartDay = rootServerStart ? dayOf(rootServerStart) : undefined;
  const rootActiveDirect: Array<{
    loc: NoteLoc;
    node: Extract<ResolvedNode, { status: 'loaded' }>;
  }> = [];
  const upcoming: UpcomingChange[] = [];
  let rootDirectHidden = 0;
  let rootDirectUnverified = rootMalformed;

  for (const loc of rootDirect) {
    const key = lineLocKey(loc);
    if (key === rootKey) {
      cycleDetected = true;
      continue;
    }
    if (!readable.has(loc.vault)) {
      rootDirectHidden += 1;
      continue;
    }
    const node = nodes.get(key);
    if (!node || node.status === 'hidden') {
      rootDirectHidden += 1;
      continue;
    }
    if (node.status === 'ambiguous') {
      rootDirectUnverified += 1;
      reasons.push('A replacement pointer is ambiguous across multiple notes.');
      continue;
    }
    if (node.status === 'error') {
      rootDirectUnverified += 1;
      retryable = true;
      retryError = pickRetryError(retryError, node.error);
      reasons.push('A replacement line could not be read.');
      continue;
    }
    if (node.incoming?.accessDenied) {
      rootDirectHidden += 1;
      continue;
    }
    if (node.incoming?.error) {
      rootDirectUnverified += 1;
      retryable = true;
      retryError = pickRetryError(retryError, node.incoming.error);
      reasons.push('Incoming links on a replacement could not be verified.');
      continue;
    }
    const timing = effectiveTiming(node.line, day);
    if (timing.status === 'future') {
      if (isRecordCut(node.line) || isIncomingIncomplete(node.incoming)) {
        rootDirectUnverified += 1;
        reasons.push('A scheduled replacement record was incomplete and could not be verified.');
        continue;
      }
      upcoming.push({
        kind: 'replacement',
        effectiveFrom: timing.from,
        target: toReadableRef(node.loc, node.line, node.raw),
      });
      continue;
    }
    if (timing.status === 'unknown') {
      rootDirectUnverified += 1;
      reasons.push('A replacement has no effective date, so its standing cannot be verified.');
      continue;
    }
    rootActiveDirect.push({ loc, node });
  }

  withheldSuccessors += rootDirectHidden;
  unverifiedBranches += rootDirectUnverified - rootMalformed;
  const hasUnverifiedDirectReplacement =
    rootDirectUnverified > 0 || Boolean(incoming.hasMalformedSupersedes);

  // A hidden replacement can still be confirmed as active on `day` when `valid.to` on
  // the selected line is server-derived (not the line's own `@effective` end) and <= `day`.
  const hiddenConfirmedReplaced =
    rootDirectHidden > 0 && rootServerStartDay !== undefined && rootServerStartDay <= day;
  const isReplaced = rootActiveDirect.length > 0 || hiddenConfirmedReplaced;

  // ---- 2. Bounded graph evaluation for multi-hop replacements ----
  if (isReplaced) {
    // 2a. Precompute active outgoing adjacency & shortest hop distance via BFS.
    const activeChildren = new Map<string, string[]>();
    const minHops = new Map<string, number>();
    const nodeInfo = new Map<
      string,
      {
        node: Extract<ResolvedNode, { status: 'loaded' }>;
        localUpcoming: UpcomingChange[];
        localHidden: number;
        localUnverified: number;
        confirmedReplacedByHidden: boolean;
        nodeIncomingIncomplete: boolean;
        nodeCut: boolean;
      }
    >();

    const bfsQueue: Array<{ node: Extract<ResolvedNode, { status: 'loaded' }>; hops: number }> = [];
    let evalTruncated = Boolean(walkTruncated);
    for (const { node } of rootActiveDirect) {
      const k = lineLocKey(node.loc);
      if (minHops.has(k)) continue;
      if (minHops.size >= MAX_CHAIN_NODES) {
        evalTruncated = true;
        unverifiedBranches += 1;
        reasons.push('The replacement chain exceeded the maximum depth inspected.');
        break;
      }
      minHops.set(k, 1);
      bfsQueue.push({ node, hops: 1 });
    }

    let anyWithheldTerminal = hiddenConfirmedReplaced && rootActiveDirect.length === 0;
    let anyUnverifiedNode = false;
    let anyUnverifiedReplacementNode = false;

    for (let qi = 0; qi < bfsQueue.length; qi += 1) {
      const item = bfsQueue[qi];
      if (!item) continue;
      const currentNode = item.node;
      const currentKey = lineLocKey(currentNode.loc);
      const { valid: nextDirect, malformed: nextMalformed } = partitionDirectSuccessors(
        currentNode.line,
        currentNode.incoming,
      );
      const nextServerStart = firstReplacementStart(currentNode.line, currentNode.raw);
      const nextServerStartDay = nextServerStart ? dayOf(nextServerStart) : undefined;

      // Check completeness of EVERY traversed node (intermediate and terminal alike).
      const nodeCut = isRecordCut(currentNode.line);
      const nodeIncomingIncomplete = isIncomingIncomplete(currentNode.incoming);
      if (nodeCut) {
        anyUnverifiedNode = true;
        anyUnverifiedReplacementNode = true;
        unverifiedBranches += 1;
        reasons.push(
          'A replacement record in the chain was cut by the server, so other branches may be missing.',
        );
      }
      if (nodeIncomingIncomplete) {
        anyUnverifiedNode = true;
        anyUnverifiedReplacementNode = true;
        unverifiedBranches += 1;
        if (currentNode.incoming?.error) {
          retryable = true;
          retryError = pickRetryError(retryError, currentNode.incoming.error);
          reasons.push('Could not verify updates on a replacement.');
        } else if (currentNode.incoming?.truncated) {
          reasons.push('Incoming links on a replacement exceeded the check page limit.');
        } else if (currentNode.incoming?.cut) {
          reasons.push('Incoming links on a replacement were cut by the server byte limit.');
        } else if ((currentNode.incoming?.malformedEdges ?? 0) > 0) {
          reasons.push('An incoming link on a replacement was missing a line id.');
        } else {
          reasons.push('Incoming links on a replacement could not be verified.');
        }
      }
      if (nextMalformed > 0) {
        anyUnverifiedNode = true;
        anyUnverifiedReplacementNode = true;
        unverifiedBranches += nextMalformed;
        reasons.push('A later replacement reference has no line id and could not be verified.');
      }

      const childrenKeys: string[] = [];
      const localUpcoming: UpcomingChange[] = [];
      let localHidden = 0;
      let localUnverified = nextMalformed;

      for (const loc of nextDirect) {
        const key = lineLocKey(loc);
        if (key === rootKey || key === currentKey) {
          cycleDetected = true;
          continue;
        }
        if (!readable.has(loc.vault)) {
          localHidden += 1;
          continue;
        }
        const nextNode = nodes.get(key);
        if (!nextNode || nextNode.status === 'hidden') {
          localHidden += 1;
          continue;
        }
        if (nextNode.status === 'ambiguous') {
          localUnverified += 1;
          reasons.push('A later replacement in the chain is ambiguous.');
          continue;
        }
        if (nextNode.status === 'error') {
          localUnverified += 1;
          retryable = true;
          retryError = pickRetryError(retryError, nextNode.error);
          reasons.push('A later replacement in the chain could not be read.');
          continue;
        }
        if (nextNode.incoming?.accessDenied) {
          localHidden += 1;
          continue;
        }
        if (nextNode.incoming?.error) {
          localUnverified += 1;
          retryable = true;
          retryError = pickRetryError(retryError, nextNode.incoming.error);
          reasons.push('Incoming links on a later replacement could not be verified.');
          continue;
        }
        const timing = effectiveTiming(nextNode.line, day);
        if (timing.status === 'future') {
          if (isRecordCut(nextNode.line) || isIncomingIncomplete(nextNode.incoming)) {
            localUnverified += 1;
            reasons.push(
              'A scheduled later replacement record was incomplete and could not be verified.',
            );
            continue;
          }
          localUpcoming.push({
            kind: 'replacement',
            effectiveFrom: timing.from,
            target: toReadableRef(nextNode.loc, nextNode.line, nextNode.raw),
          });
          continue;
        }
        if (timing.status === 'unknown') {
          localUnverified += 1;
          reasons.push(
            'A later replacement has no effective date, so its standing cannot be verified.',
          );
          continue;
        }
        if (!minHops.has(key)) {
          if (minHops.size >= MAX_CHAIN_NODES) {
            evalTruncated = true;
            localUnverified += 1;
            anyUnverifiedNode = true;
            reasons.push('The replacement chain exceeded the maximum depth inspected.');
            continue;
          }
          minHops.set(key, item.hops + 1);
          bfsQueue.push({ node: nextNode, hops: item.hops + 1 });
        }
        childrenKeys.push(key);
      }

      withheldSuccessors += localHidden;
      unverifiedBranches += localUnverified - nextMalformed;
      if (localUnverified > 0) anyUnverifiedReplacementNode = true;

      const confirmedReplacedByHidden =
        localHidden > 0 && nextServerStartDay !== undefined && nextServerStartDay <= day;
      if (confirmedReplacedByHidden && childrenKeys.length === 0) {
        anyWithheldTerminal = true;
      }

      activeChildren.set(currentKey, childrenKeys);
      nodeInfo.set(currentKey, {
        node: currentNode,
        localUpcoming,
        localHidden,
        localUnverified,
        confirmedReplacedByHidden,
        nodeIncomingIncomplete,
        nodeCut,
      });
    }

    // 2b. Detect cycles in the reachable active replacement subgraph via 3-color DFS.
    // Any node that can reach a cycle (including back-edge to root) is marked cyclic and
    // cannot be certified as a current terminal successor.
    const color = new Map<string, 0 | 1 | 2>(); // 0=unvisited, 1=visiting, 2=done
    const onCycle = new Set<string>();

    const dfs = (u: string): boolean => {
      color.set(u, 1);
      let reachesCycle = false;
      for (const v of activeChildren.get(u) ?? []) {
        const c = color.get(v) ?? 0;
        if (c === 1) {
          cycleDetected = true;
          reachesCycle = true;
          onCycle.add(v);
        } else if (c === 0) {
          if (dfs(v)) reachesCycle = true;
        } else if (onCycle.has(v)) {
          reachesCycle = true;
        }
      }
      color.set(u, 2);
      if (reachesCycle) onCycle.add(u);
      return reachesCycle;
    };

    for (const k of nodeInfo.keys()) {
      if ((color.get(k) ?? 0) === 0) dfs(k);
    }

    // Mark nodes with a direct back-edge to root or self as cyclic too.
    for (const [k, info] of nodeInfo) {
      const nextDirect = directSuccessorsOf(info.node.line, info.node.incoming);
      if (nextDirect.some((loc) => lineLocKey(loc) === rootKey || lineLocKey(loc) === k)) {
        cycleDetected = true;
        onCycle.add(k);
      }
    }

    // 2c. Collect true terminal successors (no active children, not confirmed replaced by a hidden
    // successor, and not participating in a replacement cycle).
    const terminalMap = new Map<string, ApplicableSuccessor>();
    for (const [key, info] of nodeInfo) {
      const children = activeChildren.get(key) ?? [];
      if (children.length > 0 || info.confirmedReplacedByHidden) continue;

      const currentNode = info.node;
      const hops = minHops.get(key) ?? 1;
      const termOwnEnd = explicitEndDay(
        currentNode.line,
        currentNode.raw,
        currentNode.incoming?.supersedes.length ?? 0,
        !info.nodeIncomingIncomplete,
      );
      const termWithdrawn =
        WITHDRAWN_CATEGORIES.has(currentNode.line.category) ||
        (termOwnEnd !== undefined && termOwnEnd <= day);

      const termIncoming = currentNode.incoming;
      const termIncomingConflicts = termIncoming
        ? analyzeIncomingContradictions(termIncoming, day, readable, nodes)
        : undefined;
      const termOutgoingConflicts = analyzeOutgoingContradictions(
        currentNode.line,
        day,
        readable,
        nodes,
        outgoingContradictions,
      );
      const termConflicts = mergeConflictAnalyses(termIncomingConflicts, termOutgoingConflicts);
      withheldContradictions += termConflicts.withheld;
      unverifiedBranches += termConflicts.unverified;
      if (termConflicts.retryable) {
        retryable = true;
        retryError = pickRetryError(retryError, termConflicts.retryError);
      }
      reasons.push(...termConflicts.reasons);

      const termHasStart = startDayOf(currentNode.line) !== undefined;
      const termValidEnd = recordedEndDayOf(currentNode.line);
      const termExpiredUnexplained = termValidEnd !== undefined && termValidEnd <= day;
      let termState: ApplicableSuccessor['state'];
      let unverifiableReason: string | undefined;

      if (onCycle.has(key)) {
        termState = 'unverifiable';
        anyUnverifiedNode = true;
        anyUnverifiedReplacementNode = true;
        unverifiableReason =
          'This replacement is part of a cycle, so no single current successor can be chosen.';
      } else if (termWithdrawn) {
        termState = 'withdrawn';
      } else if (!termHasStart || termExpiredUnexplained) {
        termState = 'unverifiable';
        anyUnverifiedNode = true;
        anyUnverifiedReplacementNode = true;
        unverifiableReason = !termHasStart
          ? 'No effective date is recorded on this successor.'
          : `Recorded validity ended on ${termValidEnd}, without an active replacement explaining it on ${day}.`;
      } else if (termConflicts.active.length > 0) {
        termState = 'disputed';
      } else if (
        info.localHidden > 0 ||
        info.localUnverified > 0 ||
        info.nodeCut ||
        info.nodeIncomingIncomplete ||
        termConflicts.withheld > 0 ||
        termConflicts.unverified > 0
      ) {
        termState = 'unverifiable';
        anyUnverifiedNode = true;
        unverifiableReason =
          info.localHidden > 0 || termConflicts.withheld > 0
            ? 'A further update is outside your current access.'
            : 'Could not verify whether this successor is still current.';
      } else {
        termState = 'current';
      }

      const combinedUpcoming = [...info.localUpcoming, ...termConflicts.upcoming].sort((a, b) =>
        a.effectiveFrom.localeCompare(b.effectiveFrom),
      );

      terminalMap.set(key, {
        ...toReadableRef(currentNode.loc, currentNode.line, currentNode.raw),
        hops,
        state: termState,
        conflicts: termConflicts.active,
        conflictDirection:
          termState === 'disputed'
            ? conflictDirectionOf(termIncomingConflicts, termOutgoingConflicts)
            : 'none',
        upcoming: combinedUpcoming,
        ...(unverifiableReason ? { unverifiableReason } : {}),
      });
    }

    const successors = [...terminalMap.values()].sort(
      (a, b) =>
        (a.validFrom ?? '').localeCompare(b.validFrom ?? '') ||
        a.loc.note.localeCompare(b.loc.note) ||
        (a.loc.line_id ?? '').localeCompare(b.loc.line_id ?? ''),
    );

    // Earliest known replacement day: use the root's own server-derived replacement start
    // when active on `day`, and only use direct successors' start dates when every direct
    // replacement of the root was positively verified (otherwise an unverified/hidden
    // direct branch could have taken effect earlier than a later verified branch).
    const verifiedDirect = rootActiveDirect.filter(({ node }) =>
      verifiedReadableKeys.has(lineLocKey(node.loc)),
    );
    const hasUnverifiedRootDirect =
      verifiedDirect.length < rootActiveDirect.length ||
      rootDirectHidden > 0 ||
      rootDirectUnverified > 0 ||
      incomingIncomplete ||
      isRecordCut(line);
    const endedCandidates: string[] = [];
    if (rootServerStartDay !== undefined && rootServerStartDay <= day) {
      endedCandidates.push(rootServerStartDay);
    }
    if (!hasUnverifiedRootDirect) {
      for (const { node } of verifiedDirect) {
        const start = startDayOf(node.line);
        if (start !== undefined) endedCandidates.push(start);
      }
    }
    endedCandidates.sort();
    const endedOn = endedCandidates[0];

    const ambiguous =
      successors.length > 1 ||
      cycleDetected ||
      anyWithheldTerminal ||
      anyUnverifiedNode ||
      withheldSuccessors > 0 ||
      withheldContradictions > 0 ||
      unverifiedBranches > 0 ||
      isRecordCut(line) ||
      incomingIncomplete ||
      evalTruncated;

    const replacementChecksIncomplete =
      !line.loc.line_id ||
      incomingIncomplete ||
      isRecordCut(line) ||
      rootDirectUnverified > 0 ||
      anyUnverifiedNode ||
      withheldSuccessors > 0 ||
      cycleDetected ||
      evalTruncated;

    const hasUnverifiedReplacement =
      hasUnverifiedDirectReplacement ||
      anyUnverifiedReplacementNode ||
      successors.some((s) => !verifiedReadableKeys.has(lineLocKey(s.loc))) ||
      cycleDetected ||
      evalTruncated;

    if (withheldSuccessors > 0) {
      reasons.push(
        withheldSuccessors === 1
          ? 'A successor cannot be viewed with your current access, so its details are withheld.'
          : 'Some successors cannot be viewed with your current access, so their details are withheld.',
      );
    }
    if (cycleDetected) {
      reasons.push('The replacement chain contains a cycle, so no single successor can be chosen.');
    }

    return {
      state: 'replaced',
      accessDenied: false,
      notYetEffective: false,
      day,
      historical,
      endedOn,
      successors,
      ambiguous,
      conflicts: [],
      conflictDirection: 'none',
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      replacementChecksIncomplete,
      hasUnverifiedReplacement,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      ...(retryError ? { retryError } : {}),
      verifiedReadableKeys,
      citations,
    };
  }

  const rootReplacementChecksIncomplete =
    !line.loc.line_id ||
    incomingIncomplete ||
    isRecordCut(line) ||
    rootDirectUnverified > 0 ||
    withheldSuccessors > 0 ||
    cycleDetected ||
    Boolean(walkTruncated);
  const rootHasUnverifiedReplacement =
    hasUnverifiedDirectReplacement || cycleDetected || Boolean(walkTruncated);

  // ---- 3a. Apply effective-start guards (undated or future) BEFORE withdrawal or disputes ----
  const rootStart = startDayOf(line);
  if (rootStart === undefined) {
    reasons.push(
      'No effective date is recorded on this line, so its current status cannot be verified.',
    );
    return {
      state: 'unverifiable',
      accessDenied: false,
      notYetEffective: false,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: false,
      conflicts: [],
      conflictDirection: 'none',
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      replacementChecksIncomplete: rootReplacementChecksIncomplete,
      hasUnverifiedReplacement: rootHasUnverifiedReplacement,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      ...(retryError ? { retryError } : {}),
      verifiedReadableKeys,
      citations,
    };
  }
  if (rootStart > day) {
    reasons.push(`This line does not take effect until ${rootStart}.`);
    return {
      state: 'unverifiable',
      accessDenied: false,
      notYetEffective: true,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: false,
      conflicts: [],
      conflictDirection: 'none',
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      replacementChecksIncomplete: rootReplacementChecksIncomplete,
      hasUnverifiedReplacement: rootHasUnverifiedReplacement,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      ...(retryError ? { retryError } : {}),
      verifiedReadableKeys,
      citations,
    };
  }

  // ---- 3b. Check if the line is withdrawn (explicit validity end or withdrawn category) ----
  const ownEnd = explicitEndDay(line, raw, incoming.supersedes.length, !incomingIncomplete);
  const isWithdrawn =
    WITHDRAWN_CATEGORIES.has(line.category) || (ownEnd !== undefined && ownEnd <= day);
  if (isWithdrawn) {
    if (withheldSuccessors > 0) {
      reasons.push('A linked replacement cannot be viewed with your current access.');
    }
    return {
      state: 'withdrawn',
      accessDenied: false,
      notYetEffective: false,
      day,
      historical,
      endedOn: ownEnd,
      successors: [],
      ambiguous: rootReplacementChecksIncomplete,
      conflicts: [],
      conflictDirection: 'none',
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      replacementChecksIncomplete: rootReplacementChecksIncomplete,
      hasUnverifiedReplacement: rootHasUnverifiedReplacement,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      ...(retryError ? { retryError } : {}),
      verifiedReadableKeys,
      citations,
    };
  }

  // ---- 4. Unexplained recorded expiry prevents both disputes and Current certification ----
  const rootValidEnd = recordedEndDayOf(line);
  if (rootValidEnd !== undefined && rootValidEnd <= day) {
    reasons.push(
      `This line's recorded validity ended on ${rootValidEnd}, without an active replacement explaining it on ${day}.`,
    );
    return {
      state: 'unverifiable',
      accessDenied: false,
      notYetEffective: false,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: false,
      conflicts: [],
      conflictDirection: 'none',
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      replacementChecksIncomplete: rootReplacementChecksIncomplete,
      hasUnverifiedReplacement: rootHasUnverifiedReplacement,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      ...(retryError ? { retryError } : {}),
      verifiedReadableKeys,
      citations,
    };
  }

  // ---- 5. Check active contradictions (incoming + outgoing) ----
  const incomingConflicts = analyzeIncomingContradictions(incoming, day, readable, nodes);
  const outgoingConflicts = analyzeOutgoingContradictions(
    line,
    day,
    readable,
    nodes,
    outgoingContradictions,
  );
  const rootConflicts = mergeConflictAnalyses(incomingConflicts, outgoingConflicts);
  withheldContradictions += rootConflicts.withheld;
  unverifiedBranches += rootConflicts.unverified;
  if (rootConflicts.retryable) {
    retryable = true;
    retryError = pickRetryError(retryError, rootConflicts.retryError);
  }
  reasons.push(...rootConflicts.reasons);
  upcoming.push(...rootConflicts.upcoming);

  if (rootConflicts.active.length > 0) {
    if (withheldContradictions > 0) {
      reasons.push('Another conflicting line cannot be viewed with your current access.');
    }
    return {
      state: 'disputed',
      accessDenied: false,
      notYetEffective: false,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: true,
      conflicts: rootConflicts.active,
      conflictDirection: conflictDirectionOf(incomingConflicts, outgoingConflicts),
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      replacementChecksIncomplete: rootReplacementChecksIncomplete,
      hasUnverifiedReplacement: rootHasUnverifiedReplacement,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      ...(retryError ? { retryError } : {}),
      verifiedReadableKeys,
      citations,
    };
  }

  // ---- 6. Distinguish missing/incomplete data from a verified negative result ----
  if (withheldSuccessors > 0) {
    reasons.push('A linked replacement cannot be viewed with your current access.');
  }
  if (withheldContradictions > 0) {
    reasons.push('A linked contradiction cannot be viewed with your current access.');
  }

  const unverifiable =
    rootReplacementChecksIncomplete || withheldContradictions > 0 || unverifiedBranches > 0;

  if (unverifiable) {
    return {
      state: 'unverifiable',
      accessDenied: false,
      notYetEffective: false,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: false,
      conflicts: [],
      conflictDirection: 'none',
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      replacementChecksIncomplete: rootReplacementChecksIncomplete,
      hasUnverifiedReplacement: rootHasUnverifiedReplacement,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      ...(retryError ? { retryError } : {}),
      verifiedReadableKeys,
      citations,
    };
  }

  return {
    state: 'current',
    accessDenied: false,
    notYetEffective: false,
    day,
    historical,
    endedOn: undefined,
    successors: [],
    ambiguous: false,
    conflicts: [],
    conflictDirection: 'none',
    upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
    withheldSuccessors: 0,
    withheldContradictions: 0,
    unverifiedBranches: 0,
    replacementChecksIncomplete: false,
    hasUnverifiedReplacement: false,
    cycleDetected: false,
    reasons: [],
    retryable: false,
    verifiedReadableKeys,
    citations,
  };
}
