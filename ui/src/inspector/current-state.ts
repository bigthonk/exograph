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

/** Maximum number of successor/contradiction nodes inspected before marking truncated. */
export const MAX_CHAIN_NODES = 40;

/** Maximum number of incoming `links` pages inspected per line before marking incomplete. */
export const MAX_LINK_PAGES = 10;

const WITHDRAWN_CATEGORIES = new Set(['withdrawn', 'retracted']);

/** Canonical key for one line location: vault, note path, and line id. */
export function lineLocKey(loc: Pick<NoteLoc, 'vault' | 'note' | 'line_id'>): string {
  return `${loc.vault}\n${loc.note}\n${loc.line_id ?? ''}`;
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
      /** Incoming relation links for this node, when loaded (for terminal successors). */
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
  /** False when the call failed, was cut, had no line_id, or hit the pagination cap. */
  complete: boolean;
  /** True when the server still had more pages (`more: true`) after the page cap. */
  truncated?: boolean | undefined;
  /** True when the `links` response itself had `cut: true`. */
  cut?: boolean | undefined;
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
  /** Targets of outgoing `contradicts` pointers from `line`, keyed by `${target}\n${line_id}`. */
  outgoingContradictions?: ReadonlyMap<string, ResolvedNode> | undefined;
  /** True when the graph walk stopped at `MAX_CHAIN_NODES`. */
  walkTruncated?: boolean | undefined;
}

/** Complete, UI-ready evaluation for the selected line on `day`. */
export interface CurrentStateEvaluation {
  state: CurrentState;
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
   * or a readable successor sits alongside a withheld/unverified branch.
   * When true, the UI must show branches without picking a single winner.
   */
  ambiguous: boolean;
  /** Active readable lines contradicting the selected line (or contradicted by it) on `day`. */
  conflicts: readonly ReadableLineRef[];
  /** Scheduled replacements or contradictions that take effect after `day`. */
  upcoming: readonly UpcomingChange[];
  /** Count of withheld/inaccessible successors (details are never exposed). */
  withheldSuccessors: number;
  /** Count of withheld/inaccessible contradictions (details are never exposed). */
  withheldContradictions: number;
  /** Count of unverified (error/ambiguous/cut/truncated) branches or contradiction checks. */
  unverifiedBranches: number;
  /** Whether a cycle was encountered while walking replacements. */
  cycleDetected: boolean;
  /** Plain reasons explaining why the line is unverifiable or why verification is incomplete. */
  reasons: readonly string[];
  /** Whether a transient lookup failure occurred (so a Retry action is meaningful). */
  retryable: boolean;
  /** Summary of historical citations on the selected line. */
  citations: CitationSummary;
}

/** Normalized `YYYY-MM-DD` start day of a line, when recorded. */
export function startDayOf(line: Pick<ObsLine, 'valid'>): string | undefined {
  return line.valid?.from ? dayOf(line.valid.from) : undefined;
}

/** Normalized explicit `@effective` end day written on the line itself, when known. */
export function explicitEndDay(
  line: Pick<ObsLine, 'valid' | 'superseded_by'>,
  raw: string | undefined,
  incomingSupersedesCount = 0,
): string | undefined {
  if (raw !== undefined) {
    const parsedEnd = parseLine(raw).effective?.to;
    if (parsedEnd !== undefined) return dayOf(parsedEnd);
  }
  const hasAnyReplacement = (line.superseded_by?.length ?? 0) > 0 || incomingSupersedesCount > 0;
  if (!hasAnyReplacement && line.valid?.to !== undefined) {
    return dayOf(line.valid.to);
  }
  return undefined;
}

/**
 * Whether a loaded replacement line has taken effect on `day`.
 * Returns `'active'`, `'future'` (with its start date), or `'unknown'` (undated on a past `as_of`).
 */
function replacementTiming(
  line: ObsLine,
  day: string,
  historical: boolean,
): { status: 'active' } | { status: 'future'; from: string } | { status: 'unknown' } {
  const from = startDayOf(line);
  if (from !== undefined) {
    return from <= day ? { status: 'active' } : { status: 'future', from };
  }
  const fallback = line.date ? dayOf(line.date) : line.written ? dayOf(line.written) : undefined;
  if (fallback !== undefined) {
    return fallback <= day ? { status: 'active' } : { status: 'future', from: fallback };
  }
  // Undated replacement: at Now it is already written; at a historical `as_of`, we cannot
  // tell whether it existed yet on `day`.
  return historical ? { status: 'unknown' } : { status: 'active' };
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

/** Deduplicated direct successor locations for a line (from `superseded_by` + incoming `links`). */
export function directSuccessorsOf(line: ObsLine, incoming?: IncomingLinkSummary): NoteLoc[] {
  const seen = new Set<string>();
  const out: NoteLoc[] = [];
  for (const loc of [...(line.superseded_by ?? []), ...(incoming?.supersedes ?? [])]) {
    if (!loc.line_id) continue;
    const key = lineLocKey(loc);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(loc);
  }
  return out;
}

/**
 * Checks whether a single loaded line (such as a contradiction or contradiction target)
 * has already ended or been replaced on or before `day`.
 */
function lineStoppedByDay(
  line: ObsLine,
  raw: string | undefined,
  day: string,
  historical: boolean,
  readable: ReadonlySet<string>,
  nodes: ReadonlyMap<string, ResolvedNode>,
  incoming?: IncomingLinkSummary,
  visited = new Set<string>(),
): 'active' | 'stopped' | 'unknown' {
  const from = startDayOf(line);
  if (from !== undefined && from > day) return 'stopped';
  if (WITHDRAWN_CATEGORIES.has(line.category)) return 'stopped';
  const ownEnd = explicitEndDay(line, raw, incoming?.supersedes.length ?? 0);
  if (ownEnd !== undefined && ownEnd <= day) return 'stopped';

  const successors = directSuccessorsOf(line, incoming);
  if (successors.length === 0) {
    if (isRecordCut(line)) return 'unknown';
    return 'active';
  }
  let hasUnknown = false;
  const serverStart = firstReplacementStart(line, raw);
  const serverStartDay = serverStart ? dayOf(serverStart) : undefined;
  for (const loc of successors) {
    const key = lineLocKey(loc);
    if (visited.has(key)) continue;
    if (!readable.has(loc.vault)) {
      if (serverStartDay !== undefined && serverStartDay <= day) return 'stopped';
      hasUnknown = true;
      continue;
    }
    const node = nodes.get(key);
    if (!node || node.status !== 'loaded') {
      if (serverStartDay !== undefined && serverStartDay <= day) return 'stopped';
      hasUnknown = true;
      continue;
    }
    const timing = replacementTiming(node.line, day, historical);
    if (timing.status === 'active') return 'stopped';
    if (timing.status === 'unknown') hasUnknown = true;
  }
  if (serverStartDay !== undefined && serverStartDay <= day) return 'stopped';
  return hasUnknown || isRecordCut(line) ? 'unknown' : 'active';
}

interface ConflictAnalysis {
  active: ReadableLineRef[];
  upcoming: UpcomingChange[];
  withheld: number;
  unverified: number;
  reasons: string[];
  retryable: boolean;
}

function analyzeIncomingContradictions(
  incoming: IncomingLinkSummary,
  day: string,
  historical: boolean,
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

  for (const loc of incoming.contradicts) {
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
      reasons.push(node.reason ?? 'A contradicting line could not be read.');
      continue;
    }
    const timing = replacementTiming(node.line, day, historical);
    if (timing.status === 'future') {
      upcoming.push({
        kind: 'contradiction',
        effectiveFrom: timing.from,
        target: toReadableRef(node.loc, node.line, node.raw),
      });
      continue;
    }
    if (timing.status === 'unknown') {
      unverified += 1;
      reasons.push('A contradicting line has no effective date for this historical view.');
      continue;
    }
    const status = lineStoppedByDay(
      node.line,
      node.raw,
      day,
      historical,
      readable,
      nodes,
      node.incoming,
      new Set([key]),
    );
    if (status === 'stopped') continue;
    if (status === 'unknown') {
      unverified += 1;
      reasons.push('Could not verify whether a contradicting line is still active.');
      continue;
    }
    active.push(toReadableRef(node.loc, node.line, node.raw));
  }

  return { active, upcoming, withheld, unverified, reasons, retryable };
}

function dedupeStrings(values: readonly string[]): string[] {
  return [...new Set(values)];
}

/**
 * Evaluates the current state of `input.line` as of `input.day` using only the
 * caller-visible data in `input`. Never picks a winner on branches or conflicts,
 * never leaks hidden successors, and distinguishes missing/incomplete data from
 * verified negative results.
 */
export function evaluateCurrentState(input: CurrentStateInput): CurrentStateEvaluation {
  const { line, raw, day, asOf, incoming, nodes, outgoingContradictions, walkTruncated } = input;
  const historical = asOf !== undefined;
  const readable = new Set(input.readableVaults);
  const citations = summarizeCitations(line);
  const rootKey = lineLocKey(line.loc);

  // Defense in depth: if the caller no longer has read access to the selected line's vault,
  // never report it as current or expose successor details.
  if (!readable.has(line.loc.vault)) {
    return {
      state: 'unverifiable',
      notYetEffective: false,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: false,
      conflicts: [],
      upcoming: [],
      withheldSuccessors: 0,
      withheldContradictions: 0,
      unverifiedBranches: 0,
      cycleDetected: false,
      reasons: ['Your current access does not include this vault, so status cannot be verified.'],
      retryable: false,
      citations,
    };
  }

  const reasons: string[] = [];
  let retryable = false;
  let withheldSuccessors = 0;
  let withheldContradictions = 0;
  let unverifiedBranches = 0;
  let cycleDetected = false;

  const incomingIncomplete =
    !incoming.complete || Boolean(incoming.truncated) || Boolean(incoming.cut);
  if (!line.loc.line_id) {
    reasons.push('This line has no line id, so incoming updates cannot be checked.');
  } else if (incomingIncomplete) {
    if (incoming.error) {
      retryable = true;
      reasons.push(`Incoming links could not be read (${incoming.error.message}).`);
    } else if (incoming.truncated) {
      reasons.push('Incoming links exceed the check page limit, so updates may be missing.');
    } else if (incoming.cut) {
      reasons.push('Incoming links were cut by the server byte limit.');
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
  const rootDirect = directSuccessorsOf(line, incoming);
  const rootServerStart = firstReplacementStart(line, raw);
  const rootServerStartDay = rootServerStart ? dayOf(rootServerStart) : undefined;
  const rootActiveDirect: Array<{
    loc: NoteLoc;
    node: Extract<ResolvedNode, { status: 'loaded' }>;
  }> = [];
  const upcoming: UpcomingChange[] = [];
  let rootDirectHidden = 0;
  let rootDirectUnverified = 0;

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
      reasons.push(node.reason ?? 'A replacement line could not be read.');
      continue;
    }
    const timing = replacementTiming(node.line, day, historical);
    if (timing.status === 'future') {
      upcoming.push({
        kind: 'replacement',
        effectiveFrom: timing.from,
        target: toReadableRef(node.loc, node.line, node.raw),
      });
      continue;
    }
    if (timing.status === 'unknown') {
      rootDirectUnverified += 1;
      reasons.push('A replacement has no effective date for this historical view.');
      continue;
    }
    rootActiveDirect.push({ loc, node });
  }

  withheldSuccessors += rootDirectHidden;
  unverifiedBranches += rootDirectUnverified;

  // A hidden replacement can still be confirmed as active on `day` when `valid.to` on
  // the selected line is server-derived (not the line's own `@effective` end) and <= `day`.
  const hiddenConfirmedReplaced =
    rootDirectHidden > 0 && rootServerStartDay !== undefined && rootServerStartDay <= day;
  const isReplaced = rootActiveDirect.length > 0 || hiddenConfirmedReplaced;

  // ---- 2. Walk forward through multi-hop replacements if replaced ----
  if (isReplaced) {
    const terminalMap = new Map<string, ApplicableSuccessor>();
    let anyWithheldTerminal = hiddenConfirmedReplaced && rootActiveDirect.length === 0;
    let anyUnverifiedTerminal = false;

    const visit = (
      currentNode: Extract<ResolvedNode, { status: 'loaded' }>,
      hops: number,
      path: ReadonlySet<string>,
    ) => {
      const currentKey = lineLocKey(currentNode.loc);
      const nextDirect = directSuccessorsOf(currentNode.line, currentNode.incoming);
      const nextServerStart = firstReplacementStart(currentNode.line, currentNode.raw);
      const nextServerStartDay = nextServerStart ? dayOf(nextServerStart) : undefined;

      const activeNext: Array<Extract<ResolvedNode, { status: 'loaded' }>> = [];
      const localUpcoming: UpcomingChange[] = [];
      let localHidden = 0;
      let localUnverified = 0;

      for (const loc of nextDirect) {
        const key = lineLocKey(loc);
        if (path.has(key)) {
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
          reasons.push(nextNode.reason ?? 'A later replacement in the chain could not be read.');
          continue;
        }
        const timing = replacementTiming(nextNode.line, day, historical);
        if (timing.status === 'future') {
          localUpcoming.push({
            kind: 'replacement',
            effectiveFrom: timing.from,
            target: toReadableRef(nextNode.loc, nextNode.line, nextNode.raw),
          });
          continue;
        }
        if (timing.status === 'unknown') {
          localUnverified += 1;
          reasons.push('A later replacement has no effective date for this historical view.');
          continue;
        }
        activeNext.push(nextNode);
      }

      withheldSuccessors += localHidden;
      unverifiedBranches += localUnverified;

      const confirmedReplacedByHidden =
        localHidden > 0 && nextServerStartDay !== undefined && nextServerStartDay <= day;

      if (activeNext.length > 0 || confirmedReplacedByHidden) {
        if (confirmedReplacedByHidden && activeNext.length === 0) {
          anyWithheldTerminal = true;
        }
        const nextPath = new Set(path);
        nextPath.add(currentKey);
        for (const nextNode of activeNext) {
          visit(nextNode, hops + 1, nextPath);
        }
        return;
      }

      // `currentNode` is a terminal of the active chain on `day`.
      const termOwnEnd = explicitEndDay(
        currentNode.line,
        currentNode.raw,
        currentNode.incoming?.supersedes.length ?? 0,
      );
      const termWithdrawn =
        WITHDRAWN_CATEGORIES.has(currentNode.line.category) ||
        (termOwnEnd !== undefined && termOwnEnd <= day);

      const termIncoming = currentNode.incoming;
      const termConflicts = termIncoming
        ? analyzeIncomingContradictions(termIncoming, day, historical, readable, nodes)
        : undefined;
      if (termConflicts) {
        withheldContradictions += termConflicts.withheld;
        unverifiedBranches += termConflicts.unverified;
        if (termConflicts.retryable) retryable = true;
        reasons.push(...termConflicts.reasons);
      }

      const termIncomingIncomplete =
        !termIncoming ||
        !termIncoming.complete ||
        Boolean(termIncoming.truncated) ||
        Boolean(termIncoming.cut);
      if (termIncoming?.error) {
        retryable = true;
        reasons.push(`Could not verify conflicts on a successor (${termIncoming.error.message}).`);
      }

      let termState: ApplicableSuccessor['state'];
      let unverifiableReason: string | undefined;
      if (termWithdrawn) {
        termState = 'withdrawn';
      } else if (termConflicts && termConflicts.active.length > 0) {
        termState = 'disputed';
      } else if (
        localHidden > 0 ||
        localUnverified > 0 ||
        isRecordCut(currentNode.line) ||
        termIncomingIncomplete ||
        (termConflicts?.withheld ?? 0) > 0 ||
        (termConflicts?.unverified ?? 0) > 0
      ) {
        termState = 'unverifiable';
        anyUnverifiedTerminal = true;
        unverifiableReason =
          localHidden > 0 || (termConflicts?.withheld ?? 0) > 0
            ? 'A further update is outside your current access.'
            : 'Could not verify whether this successor is still current.';
      } else {
        termState = 'current';
      }

      const combinedUpcoming = [...localUpcoming, ...(termConflicts?.upcoming ?? [])].sort((a, b) =>
        a.effectiveFrom.localeCompare(b.effectiveFrom),
      );

      const existing = terminalMap.get(currentKey);
      if (existing) {
        if (hops < existing.hops) {
          terminalMap.set(currentKey, { ...existing, hops });
        }
        return;
      }
      terminalMap.set(currentKey, {
        ...toReadableRef(currentNode.loc, currentNode.line, currentNode.raw),
        hops,
        state: termState,
        conflicts: termConflicts?.active ?? [],
        upcoming: combinedUpcoming,
        ...(unverifiableReason ? { unverifiableReason } : {}),
      });
    };

    const rootPath = new Set([rootKey]);
    for (const { node } of rootActiveDirect) {
      visit(node, 1, rootPath);
    }

    const successors = [...terminalMap.values()].sort(
      (a, b) =>
        (a.validFrom ?? '').localeCompare(b.validFrom ?? '') ||
        a.loc.note.localeCompare(b.loc.note) ||
        (a.loc.line_id ?? '').localeCompare(b.loc.line_id ?? ''),
    );

    const activeStartDays = rootActiveDirect
      .map(({ node }) => startDayOf(node.line))
      .filter((d): d is string => d !== undefined)
      .sort();
    const endedOn =
      activeStartDays[0] ??
      (rootServerStartDay && rootServerStartDay <= day ? rootServerStartDay : undefined);

    const ambiguous =
      successors.length > 1 ||
      cycleDetected ||
      anyWithheldTerminal ||
      anyUnverifiedTerminal ||
      withheldSuccessors > 0 ||
      unverifiedBranches > 0 ||
      isRecordCut(line) ||
      incomingIncomplete;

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
      notYetEffective: false,
      day,
      historical,
      endedOn,
      successors,
      ambiguous,
      conflicts: [],
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      citations,
    };
  }

  // ---- 3. Check if the line is withdrawn (explicit validity end or withdrawn category) ----
  const ownEnd = explicitEndDay(line, raw, incoming.supersedes.length);
  const isWithdrawn =
    WITHDRAWN_CATEGORIES.has(line.category) || (ownEnd !== undefined && ownEnd <= day);
  if (isWithdrawn) {
    return {
      state: 'withdrawn',
      notYetEffective: false,
      day,
      historical,
      endedOn: ownEnd,
      successors: [],
      ambiguous: false,
      conflicts: [],
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      citations,
    };
  }

  // ---- 4. Check if the line has not taken effect yet on `day` ----
  const rootStart = startDayOf(line);
  const notYetEffective = rootStart !== undefined && rootStart > day;

  // ---- 5. Check active contradictions (incoming + outgoing) ----
  const incomingConflicts = analyzeIncomingContradictions(
    incoming,
    day,
    historical,
    readable,
    nodes,
  );
  withheldContradictions += incomingConflicts.withheld;
  unverifiedBranches += incomingConflicts.unverified;
  if (incomingConflicts.retryable) retryable = true;
  reasons.push(...incomingConflicts.reasons);
  upcoming.push(...incomingConflicts.upcoming);

  const activeConflicts = [...incomingConflicts.active];
  const conflictSeen = new Set(activeConflicts.map((c) => lineLocKey(c.loc)));

  // If this line itself is a contradiction pointing at an active line, it is part of an open dispute.
  for (const pointer of line.pointers.filter((p) => p.type === 'contradicts')) {
    if (!pointer.resolved) {
      unverifiedBranches += 1;
      reasons.push('The line this contradiction points to is unresolved.');
      continue;
    }
    const outKey = `${pointer.target}\n${pointer.line_id}`;
    const node = outgoingContradictions?.get(outKey);
    if (!node || node.status === 'hidden') {
      withheldContradictions += 1;
      continue;
    }
    if (node.status === 'ambiguous') {
      unverifiedBranches += 1;
      reasons.push('The line this contradiction points to is ambiguous.');
      continue;
    }
    if (node.status === 'error') {
      unverifiedBranches += 1;
      retryable = true;
      reasons.push(node.reason ?? 'The contradicted line could not be read.');
      continue;
    }
    if (!readable.has(node.loc.vault)) {
      withheldContradictions += 1;
      continue;
    }
    const targetStatus = lineStoppedByDay(
      node.line,
      node.raw,
      day,
      historical,
      readable,
      nodes,
      node.incoming,
      new Set([lineLocKey(node.loc)]),
    );
    if (targetStatus === 'stopped') continue;
    if (targetStatus === 'unknown') {
      unverifiedBranches += 1;
      reasons.push('Could not verify whether the contradicted line is still active.');
      continue;
    }
    const k = lineLocKey(node.loc);
    if (!conflictSeen.has(k)) {
      conflictSeen.add(k);
      activeConflicts.push(toReadableRef(node.loc, node.line, node.raw));
    }
  }

  if (activeConflicts.length > 0) {
    if (withheldContradictions > 0) {
      reasons.push('Another conflicting line cannot be viewed with your current access.');
    }
    return {
      state: 'disputed',
      notYetEffective,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: true,
      conflicts: activeConflicts,
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      citations,
    };
  }

  // ---- 6. Distinguish missing/incomplete data from a verified negative result ----
  if (rootStart === undefined) {
    reasons.push(
      'No effective date is recorded on this line, so its current status cannot be verified.',
    );
  }
  if (withheldSuccessors > 0) {
    reasons.push('A linked replacement cannot be viewed with your current access.');
  }
  if (withheldContradictions > 0) {
    reasons.push('A linked contradiction cannot be viewed with your current access.');
  }
  if (notYetEffective) {
    reasons.push(`This line does not take effect until ${rootStart}.`);
  }

  const unverifiable =
    !line.loc.line_id ||
    incomingIncomplete ||
    isRecordCut(line) ||
    rootStart === undefined ||
    notYetEffective ||
    withheldSuccessors > 0 ||
    withheldContradictions > 0 ||
    unverifiedBranches > 0 ||
    cycleDetected ||
    Boolean(walkTruncated);

  if (unverifiable) {
    return {
      state: 'unverifiable',
      notYetEffective,
      day,
      historical,
      endedOn: undefined,
      successors: [],
      ambiguous: false,
      conflicts: [],
      upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
      withheldSuccessors,
      withheldContradictions,
      unverifiedBranches,
      cycleDetected,
      reasons: dedupeStrings(reasons),
      retryable,
      citations,
    };
  }

  return {
    state: 'current',
    notYetEffective: false,
    day,
    historical,
    endedOn: undefined,
    successors: [],
    ambiguous: false,
    conflicts: [],
    upcoming: upcoming.sort((a, b) => a.effectiveFrom.localeCompare(b.effectiveFrom)),
    withheldSuccessors: 0,
    withheldContradictions: 0,
    unverifiedBranches: 0,
    cycleDetected: false,
    reasons: [],
    retryable: false,
    citations,
  };
}
