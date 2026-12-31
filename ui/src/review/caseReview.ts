// Pure domain logic for evidence-backed decision review over cases-v1.
// Enforces independent-review visibility (hiding other reviewers' verdicts and
// agent-reported verdicts until this reviewer submits), conflict detection,
// amendment history, evidence option extraction, freshness checks and gap reporting.

import {
  canonicalReviewerChain,
  type CaseCandidateProjection,
  type CaseDetailIncompleteReason,
  type CaseDetailPage,
  type CaseLineRevision,
  type CaseListIncompleteReason,
  type CaseListItem,
  type CaseReview,
  type CaseRevision,
  type CaseVerdict,
  type ValidInterval,
} from '../api/cases';
import type { ReadResult, Session } from '../api/generated';
import { lineBody, rawLine } from '../provenance';

export interface CandidateReviewSummary {
  /** Submissions by this exact (reviewer, identity_trust) for this candidate, in commit order. */
  myReviews: readonly CaseReview[];
  /** Latest submission by this caller, or null when still unreviewed. */
  myCurrent: CaseReview | null;
  /**
   * Independent review guard: other reviewers' verdicts, agent-reported verdicts,
   * and disagreements stay hidden until this reviewer has submitted at least once.
   */
  revealed: boolean;
  /** Other reviewers' current verdicts; always empty while `revealed === false`. */
  otherCurrent: readonly CaseReview[];
  /** Full commit-order history across reviewers; always empty while `revealed === false`. */
  history: readonly CaseReview[];
  /** True when two or more distinct reviewers hold differing current verdicts (and revealed). */
  hasConflict: boolean;
  /** Distinct current verdicts among visible reviewers; empty while `revealed === false`. */
  distinctVerdicts: readonly CaseVerdict[];
  /** Review IDs superseded by an amendment in `history`. */
  supersededIds: ReadonlySet<string>;
  /**
   * Other reviewers' current credential-backed reviews eligible for explicit
   * independent verification (`verifies`) by this caller. Empty while `revealed === false`.
   */
  verifiableReviews: readonly CaseReview[];
}

export interface EvidenceOption {
  handle: string;
  role: string;
  revision: CaseRevision;
}

export interface RevisionFreshness {
  status: 'fresh' | 'stale' | 'unknown';
  lineText: string | undefined;
  currentChecksum?: string;
}

function reviewerKey(reviewer: string, trust: 'local' | 'credential'): string {
  return `${trust}\0${reviewer}`;
}

function canCallerVerify(
  caller: Session['caller'],
  target: CaseReview,
  supersededIds: ReadonlySet<string>,
): boolean {
  if (caller.identity_trust !== 'credential') return false;
  if (caller.chain.length !== 1 || !caller.actor.startsWith('person:')) return false;
  if (target.identity_trust !== 'credential') return false;
  if (supersededIds.has(target.id)) return false;
  const targetParts = target.reviewer.split(' > ');
  return !targetParts.includes(caller.actor);
}

/**
 * Summarizes review history for a single candidate relative to the signed-in caller.
 * Keeps other reviewers' verdicts and agent-reported verdicts completely out of the
 * view model until the current caller has submitted a judgment for this candidate.
 */
export function summarizeCandidateReviews(
  reviews: readonly CaseReview[],
  candidateHandle: string,
  caller: Session['caller'],
): CandidateReviewSummary {
  const myReviewer = canonicalReviewerChain(caller.chain);
  const myTrust = caller.identity_trust;
  const myKey = reviewerKey(myReviewer, myTrust);

  const forCandidate = reviews.filter((r) => r.candidate === candidateHandle);
  const myReviews = forCandidate.filter(
    (r) => r.reviewer === myReviewer && r.identity_trust === myTrust,
  );
  const myCurrent = myReviews.at(-1) ?? null;
  const revealed = myReviews.length > 0;

  if (!revealed) {
    return {
      myReviews: [],
      myCurrent: null,
      revealed: false,
      otherCurrent: [],
      history: [],
      hasConflict: false,
      distinctVerdicts: [],
      supersededIds: new Set(),
      verifiableReviews: [],
    };
  }

  const latestByReviewer = new Map<string, CaseReview>();
  const supersededIds = new Set<string>();
  for (const review of forCandidate) {
    latestByReviewer.set(reviewerKey(review.reviewer, review.identity_trust), review);
    if (review.amends) supersededIds.add(review.amends);
  }

  const otherCurrent: CaseReview[] = [];
  const verdictSet = new Set<CaseVerdict>();
  for (const [key, latest] of latestByReviewer) {
    verdictSet.add(latest.verdict);
    if (key !== myKey) otherCurrent.push(latest);
  }

  const distinctVerdicts = [...verdictSet];
  const hasConflict = distinctVerdicts.length > 1;
  const verifiableReviews = otherCurrent.filter((r) => canCallerVerify(caller, r, supersededIds));

  return {
    myReviews,
    myCurrent,
    revealed: true,
    otherCurrent,
    history: forCandidate,
    hasConflict,
    distinctVerdicts,
    supersededIds,
    verifiableReviews,
  };
}

/**
 * Builds the authorized, deduplicated list of selectable evidence handles for a
 * candidate from the captured case projection.
 */
export function evidenceOptionsForCandidate(
  detail: Pick<CaseDetailPage, 'before' | 'correction'>,
  projection: CaseCandidateProjection,
): EvidenceOption[] {
  const seen = new Set<string>();
  const options: EvidenceOption[] = [];

  const add = (revision: CaseRevision, role: string) => {
    if (seen.has(revision.handle)) return;
    seen.add(revision.handle);
    options.push({ handle: revision.handle, role, revision });
  };

  add(detail.correction.revision, 'Correction line');
  add(detail.before.prior, 'Original (replaced) line');

  for (const path of projection.paths) {
    for (const hop of path) {
      add(
        hop.to,
        hop.to.kind === 'note'
          ? `Path target note (${hop.kind})`
          : `Path target line (${hop.kind})`,
      );
      add(hop.from, `Path source line (${hop.kind})`);
    }
  }

  add(projection.candidate.revision, 'Candidate decision line');
  return options;
}

/** Matches a Correction Impact URL `(vault, note, line, correction)` to a captured case. */
export function findMatchingCase(
  items: readonly CaseListItem[],
  target: { vault: string; note: string; line: string; correction: string },
): CaseListItem | undefined {
  let matched: CaseListItem | undefined;
  for (const item of items) {
    if (
      item.prior.vault === target.vault &&
      item.prior.note === target.note &&
      item.prior.line_id === target.line &&
      item.correction.revision.vault === target.vault &&
      item.correction.revision.note === target.note &&
      item.correction.revision.line_id === target.correction
    ) {
      if (!matched || item.commit > matched.commit) matched = item;
    }
  }
  return matched;
}

/**
 * Stable occurrence-specific dependent key compatible with `impactProgress.ts`
 * (`[note, [line, line]]`). Always keys by exact physical line span so duplicate
 * `line_id` occurrences never collide and marks never drift as more pages or
 * note reads arrive.
 */
export function candidateDependentKey(rev: CaseLineRevision): string {
  return JSON.stringify([rev.note, [rev.line, rev.line]]);
}

/**
 * Checks whether a current `read` result still matches a captured line revision.
 * Only extracts line text when the checksum matches `rev.checksum` (or an explicit
 * append-only successor checksum such as the correction commit on the source note),
 * matching the exact physical line occurrence so duplicate line IDs never cross-match.
 */
export function checkRevisionFreshness(
  rev: CaseLineRevision,
  read: ReadResult | undefined,
  allowedChecksum?: string,
): RevisionFreshness {
  if (!read || !('note' in read.loc)) {
    return { status: 'unknown', lineText: undefined };
  }
  if (read.loc.checksum !== rev.checksum && read.loc.checksum !== allowedChecksum) {
    return {
      status: 'stale',
      lineText: undefined,
      currentChecksum: read.loc.checksum,
    };
  }
  const exactLine = read.lines?.find(
    (l) =>
      l.loc.lines !== undefined &&
      l.loc.lines[0] === rev.line &&
      (rev.line_id === null || l.loc.line_id === undefined || l.loc.line_id === rev.line_id),
  );
  const unnumberedIdMatches =
    !exactLine && rev.line_id !== null
      ? (read.lines?.filter((l) => l.loc.line_id === rev.line_id && l.loc.lines === undefined) ??
        [])
      : [];
  const entry =
    exactLine ?? (unnumberedIdMatches.length === 1 ? unnumberedIdMatches[0] : undefined);
  let text: string | undefined;
  if (entry) {
    const raw = rawLine(read, entry);
    text = raw ? lineBody(raw) || raw : undefined;
  }
  if (!text) {
    const startLine = read.loc.lines?.[0] ?? 1;
    const rawLines = read.text.split('\n');
    const idx = rev.line - startLine;
    const candidateLine = idx >= 0 ? rawLines[idx] : undefined;
    if (candidateLine) text = lineBody(candidateLine) || candidateLine;
  }
  return { status: 'fresh', lineText: text };
}

/**
 * A decision can survive appends to its note, including the correction itself.
 * Require the exact occurrence from a detailed read. A supersession can come
 * from a different note, even when this note still has its captured checksum.
 */
export function checkCandidateFreshness(
  rev: CaseLineRevision,
  read: ReadResult | null | undefined,
): RevisionFreshness {
  const unknown: RevisionFreshness = { status: 'unknown', lineText: undefined };
  if (
    !read ||
    read.cut ||
    read.loc.cut ||
    !('note' in read.loc) ||
    read.loc.vault !== rev.vault ||
    read.loc.note !== rev.note ||
    !rev.line_id
  )
    return unknown;
  const line = read.lines?.find((l) => l.loc.lines?.[0] === rev.line);
  if ((!line && read.truncated) || line?.cut || line?.loc.cut) return unknown;
  if (
    !line ||
    line.loc.line_id !== rev.line_id ||
    line.category !== 'decision' ||
    line.loc.vault !== rev.vault ||
    line.loc.note !== rev.note ||
    line.loc.checksum !== read.loc.checksum ||
    line.superseded_by?.length ||
    read.superseded?.some((s) => s.line === rev.line)
  ) {
    return { status: 'stale', lineText: undefined };
  }
  const raw = rawLine(read, line);
  return raw ? { status: 'fresh', lineText: lineBody(raw) || raw } : unknown;
}

/** Compact prefix of a sha256 checksum or 64-hex handle for readable badges/labels. */
export function shortId(value: string, length = 10): string {
  const bare = value.startsWith('sha256:') ? value.slice('sha256:'.length) : value;
  return bare.slice(0, length);
}

/** Formats a line or whole-note revision concisely while keeping them distinct. */
export function formatRevisionLabel(rev: CaseRevision): string {
  if (rev.kind === 'note') {
    return `${rev.note} (whole note · ${shortId(rev.checksum, 8)})`;
  }
  const idPart = rev.line_id ? ` #^${rev.line_id}` : '';
  return `${rev.note} line ${String(rev.line)}${idPart} (${shortId(rev.checksum, 8)})`;
}

/** Formats an effective validity interval `[from, to)`. */
export function formatValidInterval([from, to]: ValidInterval): string | null {
  if (from === null && to === null) return null;
  if (from !== null && to !== null) return `Valid ${from} to ${to}`;
  if (from !== null) return `Valid from ${from}`;
  return `Valid until ${to ?? ''}`;
}

/** Formats a hop relation label clearly for reviewers. */
export function formatHopKind(kind: string): string {
  if (kind === 'src') return 'cites';
  if (kind === 'served') return 'was served';
  return kind.replaceAll('_', ' ');
}

/** Formats review provenance labels accurately. */
export function formatProvenanceLabel(provenance: CaseReview['provenance']): string {
  if (provenance === 'human') return 'Human';
  if (provenance === 'agent_reported') return 'Agent-reported';
  return 'Independently verified';
}

const DETAIL_REASON_TEXT: Record<CaseDetailIncompleteReason, string> = {
  incomplete_capture:
    'The pre-change capture snapshot had gaps or ambiguous log entries; some evidence may be omitted.',
  graph_limit: 'Graph traversal hit its bound; additional indirect paths may be omitted.',
  path_limit: 'Some candidates reached the evidence path limit; truncated paths are marked below.',
  response_cut: 'A page response was shortened to fit the byte cap; coverage is incomplete.',
};

const LIST_REASON_TEXT: Record<CaseListIncompleteReason, string> = {
  store_gap: 'The revision case store recorded a capture gap; earlier cases may be missing.',
  missing_or_damaged_boundary:
    'One or more stored case pins are missing or damaged; store history is incomplete.',
};

/** Collects clear, deduplicated gap notices from case detail pages and list status. */
export function caseGapMessages(
  pages: readonly CaseDetailPage[],
  listIncomplete?: readonly CaseListIncompleteReason[],
  listGap?: string,
): string[] {
  const messages: string[] = [];
  const seen = new Set<string>();
  const push = (msg: string) => {
    if (seen.has(msg)) return;
    seen.add(msg);
    messages.push(msg);
  };

  for (const reason of listIncomplete ?? []) {
    push(LIST_REASON_TEXT[reason]);
  }
  if (listGap) {
    push(`Store diagnostic: ${listGap}`);
  }

  for (const page of pages) {
    if (!page.before.complete) {
      push(DETAIL_REASON_TEXT.incomplete_capture);
    }
    for (const reason of page.incomplete_reasons ?? []) {
      push(DETAIL_REASON_TEXT[reason]);
    }
    if (page.cut) {
      push(DETAIL_REASON_TEXT.response_cut);
    }
  }

  const last = pages.at(-1);
  if (last?.more) {
    push(
      'Unread candidate pages remain. Load more candidates before treating this case as complete.',
    );
  }

  return messages;
}
