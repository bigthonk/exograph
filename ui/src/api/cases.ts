// Narrow client types and helpers for the additive revision-cases HTTP API
// (docs/contract/cases-v1.json). Kept separate from src/api/generated.ts so the
// frozen v1 UI API contract and codegen remain untouched.

import type { PlainCallOptions } from './client';

/** The additive HTTP routes of docs/contract/cases-v1.json. */
export const CASES_ROUTES = {
  cases: '/api/cases',
  reviews: '/api/cases/reviews',
  review: '/api/cases/review',
} as const;

export type CasesErrorCode =
  | 'invalid_argument'
  | 'not_found'
  | 'review_conflict'
  | 'cursor_expired'
  | 'case_expired'
  | 'case_unavailable'
  | 'refused'
  | 'internal';

export type CaseVerdict = 'revise' | 'retain' | 'uncertain';

export type CaseReviewProvenance = 'human' | 'agent_reported' | 'independently_verified';

export type CasePageStatus = 'partial' | 'complete' | 'incomplete';

export type CaseListIncompleteReason = 'store_gap' | 'missing_or_damaged_boundary';

export type CaseDetailIncompleteReason =
  'incomplete_capture' | 'graph_limit' | 'path_limit' | 'response_cut';

export interface CaseNoteRevision {
  kind: 'note';
  handle: string;
  vault: string;
  note: string;
  checksum: string;
}

export interface CaseLineRevision {
  kind: 'line';
  handle: string;
  vault: string;
  note: string;
  checksum: string;
  line: number;
  line_id: string | null;
}

export type CaseRevision = CaseNoteRevision | CaseLineRevision;

export type ValidInterval = [string | null, string | null];

export interface CaseListItem {
  event: string;
  commit: number;
  through: number;
  recorded_at: string;
  expires_at: string;
  complete: boolean;
  prior: CaseLineRevision;
  correction: {
    revision: CaseLineRevision;
    observed: string | null;
    valid: ValidInterval;
  };
}

export interface CaseListPage {
  version: 1;
  status: CasePageStatus;
  complete: boolean;
  project: string;
  scope: string;
  reader: string;
  cases: CaseListItem[];
  more: boolean;
  cursor?: string;
  gap?: string;
  incomplete_reasons?: CaseListIncompleteReason[];
}

export interface CasePathHop {
  from: CaseLineRevision;
  kind: string;
  to: CaseRevision;
}

export interface CaseCandidate {
  revision: CaseLineRevision;
  reason: 'decision';
  observed: string | null;
  valid: ValidInterval;
}

export interface CaseCandidateProjection {
  candidate: CaseCandidate;
  paths: CasePathHop[][];
  paths_truncated: boolean;
}

export interface CaseDetailPage {
  version: 1;
  status: CasePageStatus;
  case: {
    project: string;
    scope: string;
    event: string;
    reader: string;
    expires_at: string;
  };
  before: {
    through: number;
    prior: CaseLineRevision;
    complete: boolean;
  };
  correction: {
    commit: number;
    revision: CaseLineRevision;
    recorded_at: string;
    observed: string | null;
    valid: ValidInterval;
  };
  items: CaseCandidateProjection[];
  more: boolean;
  cursor?: string;
  cut?: true;
  incomplete_reasons?: CaseDetailIncompleteReason[];
}

export interface CaseNoteReference {
  project: string;
  vault: string;
  note: string;
  checksum: string;
}

export type CaseEvidenceRef = string | CaseNoteReference;

export interface CaseReviewRequest {
  event: string;
  candidate: string;
  verdict: CaseVerdict;
  evidence: CaseEvidenceRef;
  request_id: string;
  amends?: string;
  verifies?: string;
}

export interface CaseReview {
  id: string;
  event: string;
  candidate: string;
  verdict: CaseVerdict;
  evidence: CaseRevision;
  reviewer: string;
  identity_trust: 'local' | 'credential';
  provenance: CaseReviewProvenance;
  recorded_at: string;
  amends?: string;
  verifies?: string;
}

export interface CaseReviewHistory {
  event: string;
  reviews: CaseReview[];
}

export interface CasesListQuery {
  cursor?: string;
  limit?: number;
}

export interface CasesClient {
  /** GET /api/cases: list committed unexpired revision cases. */
  listCases(query?: CasesListQuery, options?: PlainCallOptions): Promise<CaseListPage>;
  /** GET /api/cases?event=<handle>: read one page of a revision case. */
  readCase(
    event: string,
    query?: CasesListQuery,
    options?: PlainCallOptions,
  ): Promise<CaseDetailPage>;
  /** GET /api/cases/reviews?event=<handle>: read ordered review history for an event. */
  readReviews(event: string, options?: PlainCallOptions): Promise<CaseReviewHistory>;
  /** POST /api/cases/review: submit or amend an explicit evidence-backed verdict. */
  submitReview(body: CaseReviewRequest, options?: PlainCallOptions): Promise<CaseReview>;
}

const HANDLE_RE = /^[0-9a-f]{64}$/;
const REQUEST_ID_RE = /^[0-9a-f]{32}$/;
const CHECKSUM_RE = /^sha256:[0-9a-f]{64}$/;

/** Matches the cases-v1 64-lowercase-hex handle / event / review ID format. */
export function isCaseHandle(value: unknown): value is string {
  return typeof value === 'string' && HANDLE_RE.test(value);
}

/** Matches the cases-v1 32-lowercase-hex idempotency request_id format. */
export function isReviewRequestId(value: unknown): value is string {
  return typeof value === 'string' && REQUEST_ID_RE.test(value);
}

/** Matches the cases-v1 SHA-256 note checksum format. */
export function isCaseChecksum(value: unknown): value is string {
  return typeof value === 'string' && CHECKSUM_RE.test(value);
}

/** Matches one of the three explicit verdicts accepted by POST /api/cases/review. */
export function isCaseVerdict(value: unknown): value is CaseVerdict {
  return value === 'revise' || value === 'retain' || value === 'uncertain';
}

/** Formats a session's caller chain into the server's canonical reviewer string (`a > b`). */
export function canonicalReviewerChain(chain: readonly string[]): string {
  return chain.join(' > ');
}

/** Generates a fresh 32-lowercase-hex idempotency key for POST /api/cases/review. */
export function newReviewRequestId(): string {
  const bytes = new Uint8Array(16);
  globalThis.crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}
