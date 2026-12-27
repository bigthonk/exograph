// Local, read-only evaluation of an external reviewed receipt against a visible transfer.
// Pure functions only: no network, no storage, no clock, and no mutation of live records.
// Imported claims remain unverified until corroborated and never elevate a live stage.

import type { NoteLoc } from '../../api/generated';
import { receiverName } from './explain';
import type { Transfer } from './types';

export const RECEIPT_SCHEMA = 'exograph-review-receipt/1';
const MAX_RECEIPT_BYTES = 65_536;
const MAX_SCAN_DEPTH = 16;
const CHECKSUM = /^sha256:[0-9a-f]{64}$/;
const LINE_ID = /^[0-9a-f]{12}$/;
const IDENTITY = /^(?:[a-zA-Z][a-zA-Z0-9_-]*:)?[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$/;
const ORIGIN_LABEL = /^[a-zA-Z0-9][a-zA-Z0-9 ._-]{0,63}$/;
const ISO_TIMESTAMP =
  /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,9})?(Z|([+-])(\d{2}):(\d{2})))?$/;
const ACTION_STATUSES = new Set(['completed', 'attempted', 'skipped', 'declined']);
const CHECK_OUTCOMES = new Set(['passed', 'failed', 'inconclusive']);

const TOP_KEYS = new Set([
  'schema',
  'transfer_id',
  'task',
  'citation',
  'provenance',
  'reported_action',
  'independent_check',
  'contradictory_outcome',
  'references',
]);
const CITATION_KEYS = new Set(['vault', 'note', 'line_id', 'checksum', 'destination']);
const DEST_KEYS = new Set(['vault', 'note', 'line_id', 'checksum']);
const PROVENANCE_KEYS = new Set(['reviewed_by', 'reviewed_at', 'source', 'receipt_id']);
const REPORTED_KEYS = new Set(['actor', 'status', 'summary', 'at']);
const CHECK_KEYS = new Set(['checker', 'criterion', 'outcome', 'at', 'summary']);
const CONTRADICTION_KEYS = new Set(['observer', 'summary', 'at']);
const REF_KEYS = new Set(['vault', 'note', 'line_id']);

const VAULT_KEYS = new Set([
  'vault',
  'source_vault',
  'destination_vault',
  'target_vault',
  'origin_vault',
]);
const VAULT_LIST_KEYS = new Set(['vaults', 'source_vaults']);
const REF_LIST_KEYS = new Set(['references', 'sources', 'citations', 'evidence_refs']);

export interface ReceiptDestinationCitation {
  vault: string;
  note: string;
  line_id: string;
  checksum?: string;
}

export interface ReceiptCitation {
  vault: string;
  note: string;
  line_id: string;
  checksum: string;
  destination?: ReceiptDestinationCitation;
}

export interface ReceiptProvenance {
  reviewed_by: string;
  reviewed_at: string;
  source: string;
  receipt_id?: string;
}

export type ReportedActionStatus = 'completed' | 'attempted' | 'skipped' | 'declined';

export interface ReportedAction {
  actor: string;
  status: ReportedActionStatus;
  summary: string;
  at: string;
}

export type IndependentCheckOutcome = 'passed' | 'failed' | 'inconclusive';

export interface IndependentCheck {
  checker: string;
  criterion: string;
  outcome: IndependentCheckOutcome;
  at: string;
  summary?: string;
}

export interface ContradictoryOutcome {
  observer: string;
  summary: string;
  at: string;
}

export interface ReceiptReference {
  vault: string;
  note?: string;
  line_id?: string;
}

export interface ReviewedReceipt {
  schema: typeof RECEIPT_SCHEMA;
  transfer_id?: string;
  task: string;
  citation: ReceiptCitation;
  provenance: ReceiptProvenance;
  reported_action?: ReportedAction;
  independent_check?: IndependentCheck;
  contradictory_outcome?: ContradictoryOutcome;
  references?: readonly ReceiptReference[];
}

export interface ExpectedRevision {
  /** A detailed read of the exact source line, independent of the imported receipt. */
  sourceLine?: NoteLoc | undefined;
  /** Current destination state only. The transfer records no historical destination revision. */
  destinationChecksum?: string | undefined;
}

export interface ReceiptContext {
  transfer: Transfer;
  /** Vaults the current viewer may read. Anything outside this set is rejected. */
  readable: readonly string[];
  /** Exact task name or identifier the reviewer is inspecting against this transfer. */
  expectedTask: string;
  /** Optional live note checksums when the caller holds them beyond `transfer.support`. */
  expectedRevision?: ExpectedRevision | undefined;
}

export interface ExpectedSourceChecksum {
  checksum: string;
  basis: 'served-revision' | 'current-note';
}

export type FieldCheckState = 'matched' | 'mismatch' | 'missing-live-revision' | 'not-specified';
export type TaskCheckState = 'matched' | 'mismatch' | 'missing-expected-task';

export type ReceiptVerdict =
  | 'corroborated'
  | 'independent-check-only'
  | 'action-not-completed'
  | 'contradicted'
  | 'negative'
  | 'self-attested'
  | 'mismatch'
  | 'unverified-missing-check'
  | 'unverified-inconclusive-check'
  | 'unverified-missing-context';

export type SelfReportResult =
  | { state: 'missing'; message: string }
  | {
      state: 'present';
      actor: string;
      status: ReportedActionStatus;
      summary: string;
      at: string;
      actorMatch: 'matched' | 'mismatch' | 'opaque';
    };

export type IndependentCheckResult =
  | { state: 'missing'; message: string }
  | {
      state: 'self-attested';
      checker: string;
      criterion: string;
      claimedOutcome: IndependentCheckOutcome;
      at: string;
      summary?: string;
      message: string;
    }
  | {
      state: 'passed' | 'negative' | 'inconclusive';
      checker: string;
      criterion: string;
      at: string;
      summary?: string;
      message: string;
    };

export type ContradictionResult =
  | { state: 'none' }
  | {
      state: 'present';
      explicit: ContradictoryOutcome;
    };

export interface ReceiptEvaluation {
  status: 'evaluated';
  verdict: ReceiptVerdict;
  receipt: ReviewedReceipt;
  expectedSourceChecksum?: ExpectedSourceChecksum;
  checks: {
    sourceLocation: 'matched' | 'mismatch';
    sourceLine: 'matched' | 'mismatch';
    sourceChecksum: 'matched' | 'mismatch' | 'missing-live-revision';
    destination: FieldCheckState;
    transferId: 'matched' | 'mismatch' | 'not-specified' | 'opaque';
    task: TaskCheckState;
    actor: 'matched' | 'mismatch' | 'opaque' | 'not-specified';
    receiverOpaque: boolean;
    mismatches: string[];
    missingContext: string[];
  };
  provenance: ReceiptProvenance & { selfReviewed: boolean };
  selfReport: SelfReportResult;
  independentCheck: IndependentCheckResult;
  contradiction: ContradictionResult;
}

export type ReceiptInspectionResult =
  | { status: 'rejected'; reason: 'hidden-reference'; message: string }
  | { status: 'invalid'; message: string }
  | ReceiptEvaluation;

const UTF8 = new TextEncoder();

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function unknownKeys(obj: Record<string, unknown>, allowed: ReadonlySet<string>): string[] {
  return Object.keys(obj).filter((k) => !allowed.has(k));
}

function nonEmptyString(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined;
  return value && value === value.trim() ? value : undefined;
}

function validIdentity(value: unknown): string | undefined {
  if (typeof value !== 'string') return undefined;
  return IDENTITY.test(value) ? value : undefined;
}

function daysInMonth(year: number, month: number): number {
  if (month === 2) {
    const leap = (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0;
    return leap ? 29 : 28;
  }
  return month === 4 || month === 6 || month === 9 || month === 11 ? 30 : 31;
}

function validTimestamp(value: unknown): string | undefined {
  const s = nonEmptyString(value);
  if (!s) return undefined;
  const match = ISO_TIMESTAMP.exec(s);
  if (!match) return undefined;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  if (month < 1 || month > 12 || day < 1 || day > daysInMonth(year, month)) return undefined;
  if (match[4] !== undefined) {
    const hour = Number(match[4]);
    const minute = Number(match[5]);
    const second = Number(match[6]);
    if (hour > 23 || minute > 59 || second > 59) return undefined;
    if (match[9] !== undefined && match[10] !== undefined) {
      const offHour = Number(match[9]);
      const offMin = Number(match[10]);
      if (offHour > 23 || offMin > 59) return undefined;
    }
  }
  return Number.isNaN(Date.parse(s)) ? undefined : s;
}

function isSafeNotePath(note: string): boolean {
  if (!note || note.startsWith('/') || note.startsWith('\\') || note.startsWith('sources/')) {
    return false;
  }
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(note) || note.includes('://')) return false;
  if (note.includes('\\')) return false;
  for (let i = 0; i < note.length; i += 1) {
    if (note.charCodeAt(i) < 0x20 || note.charCodeAt(i) === 0x7f) return false;
  }
  return !note.split('/').some((seg) => seg === '' || seg.startsWith('.'));
}

function isPathLikeValue(value: string): boolean {
  return (
    value.includes('/') ||
    value.includes('\\') ||
    value.includes('..') ||
    value.includes('://') ||
    /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(value)
  );
}

/**
 * Scans raw JSON text before `JSON.parse` to detect duplicate object keys at any nesting
 * depth (including Unicode-escaped duplicates such as `"outcome"` and `"\u006futcome"`).
 */
function scanJsonDuplicateKeys(text: string): 'ok' | 'duplicate' | 'syntax' | 'depth' {
  let pos = 0;
  const len = text.length;

  const skipWs = () => {
    while (pos < len) {
      const ch = text[pos];
      if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r') pos += 1;
      else break;
    }
  };

  const readString = (): string | null => {
    if (text[pos] !== '"') return null;
    const start = pos;
    pos += 1;
    while (pos < len) {
      const ch = text[pos];
      if (ch === '\\') {
        pos += 2;
        continue;
      }
      if (ch === '"') {
        pos += 1;
        try {
          return JSON.parse(text.slice(start, pos)) as string;
        } catch {
          return null;
        }
      }
      pos += 1;
    }
    return null;
  };

  const readValue = (depth: number): 'ok' | 'duplicate' | 'syntax' | 'depth' => {
    if (depth > MAX_SCAN_DEPTH) return 'depth';
    skipWs();
    if (pos >= len) return 'syntax';
    const ch = text[pos];
    if (ch === '"') {
      return readString() === null ? 'syntax' : 'ok';
    }
    if (ch === '{') {
      pos += 1;
      skipWs();
      if (text[pos] === '}') {
        pos += 1;
        return 'ok';
      }
      const keys = new Set<string>();
      for (;;) {
        skipWs();
        const key = readString();
        if (key === null) return 'syntax';
        if (keys.has(key)) return 'duplicate';
        keys.add(key);
        skipWs();
        if (text[pos] !== ':') return 'syntax';
        pos += 1;
        const inner = readValue(depth + 1);
        if (inner !== 'ok') return inner;
        skipWs();
        if (text[pos] === ',') {
          pos += 1;
          continue;
        }
        if (text[pos] === '}') {
          pos += 1;
          return 'ok';
        }
        return 'syntax';
      }
    }
    if (ch === '[') {
      pos += 1;
      skipWs();
      if (text[pos] === ']') {
        pos += 1;
        return 'ok';
      }
      for (;;) {
        const inner = readValue(depth + 1);
        if (inner !== 'ok') return inner;
        skipWs();
        if (text[pos] === ',') {
          pos += 1;
          continue;
        }
        if (text[pos] === ']') {
          pos += 1;
          return 'ok';
        }
        return 'syntax';
      }
    }
    // Primitive token (number, true, false, null): advance to delimiter; JSON.parse validates syntax.
    const start = pos;
    while (pos < len) {
      const c = text[pos];
      if (
        c === ' ' ||
        c === '\t' ||
        c === '\n' ||
        c === '\r' ||
        c === ',' ||
        c === '}' ||
        c === ']'
      ) {
        break;
      }
      pos += 1;
    }
    return pos > start ? 'ok' : 'syntax';
  };

  const result = readValue(0);
  if (result !== 'ok') return result;
  skipWs();
  return pos === len ? 'ok' : 'syntax';
}

function hasHiddenSourceReference(value: unknown, scope: ReadonlySet<string>, depth = 0): boolean {
  if (depth > MAX_SCAN_DEPTH) return true;
  if (Array.isArray(value)) {
    return value.some((item) => hasHiddenSourceReference(item, scope, depth + 1));
  }
  if (!isRecord(value)) return false;

  for (const [rawKey, item] of Object.entries(value)) {
    const key = rawKey.toLowerCase();
    if (VAULT_KEYS.has(key)) {
      const vault = nonEmptyString(item);
      if (vault && !scope.has(vault)) return true;
      continue;
    }
    if (VAULT_LIST_KEYS.has(key)) {
      if (
        Array.isArray(item) &&
        item.some((v) => {
          const vault = nonEmptyString(v);
          return vault !== undefined && !scope.has(vault);
        })
      ) {
        return true;
      }
      continue;
    }
    if (REF_LIST_KEYS.has(key)) {
      if (item === undefined) continue;
      if (!Array.isArray(item)) return true;
      for (const entry of item) {
        if (!isRecord(entry)) return true;
        const vault = nonEmptyString(entry.vault);
        if (!vault || !scope.has(vault)) return true;
        if ('note' in entry && entry.note !== undefined) {
          const note = nonEmptyString(entry.note);
          if (note && !isSafeNotePath(note)) return true;
        }
        if ('path' in entry && entry.path !== undefined) {
          const path = nonEmptyString(entry.path);
          if (path && !isSafeNotePath(path)) return true;
        }
        if ('line_id' in entry && entry.line_id !== undefined) {
          const id = nonEmptyString(entry.line_id);
          if (id && isPathLikeValue(id)) return true;
        }
        if (hasHiddenSourceReference(entry, scope, depth + 1)) return true;
      }
      continue;
    }
    if (key === 'citation' || key === 'destination') {
      if (isRecord(item)) {
        if ('note' in item && item.note !== undefined) {
          const note = nonEmptyString(item.note);
          if (note && !isSafeNotePath(note)) return true;
        }
        if ('line_id' in item && item.line_id !== undefined) {
          const id = nonEmptyString(item.line_id);
          if (id && isPathLikeValue(id)) return true;
        }
      }
    }
    if (key === 'provenance' && isRecord(item)) {
      for (const field of [item.source, item.receipt_id]) {
        if (typeof field === 'string' && isPathLikeValue(field)) return true;
      }
    }
    if (hasHiddenSourceReference(item, scope, depth + 1)) return true;
  }
  return false;
}

function lineChecksum({ source }: Transfer, revision?: ExpectedRevision): string | undefined {
  const line = revision?.sourceLine;
  if (
    !line ||
    line.cut ||
    line.vault !== source.vault ||
    line.note !== source.note ||
    line.line_id !== source.line_id
  )
    return undefined;
  return line.checksum;
}

/** A read-set pins the served note. A current line alone only gives a comparison. */
export function liveSourceChecksum(
  transfer: Transfer,
  expectedRevision?: ExpectedRevision,
): ExpectedSourceChecksum | undefined {
  const served = new Set<string>();
  for (const support of transfer.support) {
    if (
      support.kind === 'read-set' &&
      support.note.vault === transfer.source.vault &&
      support.note.note === transfer.source.note
    ) {
      served.add(support.checksum);
    }
  }
  if (served.size === 1) {
    const [checksum] = served;
    if (checksum) return { checksum, basis: 'served-revision' };
  }
  if (served.size > 1) return undefined;
  const fallback = lineChecksum(transfer, expectedRevision);
  return fallback ? { checksum: fallback, basis: 'current-note' } : undefined;
}

function normalizeIdentity(id: string): { raw: string; bare: string; prefixed: boolean } {
  const raw = id.trim().toLowerCase();
  const colon = raw.indexOf(':');
  return {
    raw,
    bare: colon >= 0 ? raw.slice(colon + 1) : raw,
    prefixed: colon >= 0,
  };
}

/**
 * True when two actor strings refer to the same identity, including a bare name such as
 * `"second-assistant"` matched against `"agent:second-assistant"`. Two distinct prefixes
 * (e.g. `"person:alice"` vs `"agent:alice"`) remain distinct.
 */
function sameActor(a: string, b: string): boolean {
  const na = normalizeIdentity(a);
  const nb = normalizeIdentity(b);
  if (!na.raw || !nb.raw) return false;
  if (na.raw === nb.raw) return true;
  if (!na.prefixed || !nb.prefixed) return na.bare !== '' && na.bare === nb.bare;
  return false;
}

function parseReceiptObject(
  parsed: Record<string, unknown>,
): { ok: true; receipt: ReviewedReceipt } | { ok: false; message: string } {
  if (parsed.schema !== RECEIPT_SCHEMA) {
    return {
      ok: false,
      message: `Expected schema "${RECEIPT_SCHEMA}". Arbitrary JSON cannot be inspected or elevate a live stage.`,
    };
  }
  const extraTop = unknownKeys(parsed, TOP_KEYS);
  if (extraTop.length > 0) {
    return {
      ok: false,
      message: 'Receipt contains unsupported top-level fields.',
    };
  }

  const task = typeof parsed.task === 'string' ? parsed.task.trim() : undefined;
  if (!task) return { ok: false, message: 'Receipt requires a non-empty "task" string.' };

  let transfer_id: string | undefined;
  if (parsed.transfer_id !== undefined) {
    transfer_id = nonEmptyString(parsed.transfer_id);
    if (!transfer_id) {
      return { ok: false, message: 'Optional "transfer_id" must be a non-empty string.' };
    }
  }

  if (!isRecord(parsed.citation)) {
    return { ok: false, message: 'Receipt requires a "citation" object.' };
  }
  const extraCitation = unknownKeys(parsed.citation, CITATION_KEYS);
  if (extraCitation.length > 0) {
    return {
      ok: false,
      message: 'Citation contains unsupported fields.',
    };
  }
  const vault = nonEmptyString(parsed.citation.vault);
  const note = nonEmptyString(parsed.citation.note);
  const line_id = nonEmptyString(parsed.citation.line_id);
  const checksum = nonEmptyString(parsed.citation.checksum);
  if (
    !vault ||
    !note ||
    !line_id ||
    !LINE_ID.test(line_id) ||
    !checksum ||
    !CHECKSUM.test(checksum)
  ) {
    return {
      ok: false,
      message:
        'Citation requires "vault", "note", a 12-hex "line_id", and a 64-hex "sha256:..." revision "checksum".',
    };
  }

  let destination: ReceiptDestinationCitation | undefined;
  if (parsed.citation.destination !== undefined) {
    if (!isRecord(parsed.citation.destination)) {
      return { ok: false, message: 'Citation "destination" must be an object.' };
    }
    const extraDest = unknownKeys(parsed.citation.destination, DEST_KEYS);
    if (extraDest.length > 0) {
      return {
        ok: false,
        message: 'Destination citation contains unsupported fields.',
      };
    }
    const dv = nonEmptyString(parsed.citation.destination.vault);
    const dn = nonEmptyString(parsed.citation.destination.note);
    const dl = nonEmptyString(parsed.citation.destination.line_id);
    if (!dv || !dn || !dl || !LINE_ID.test(dl)) {
      return {
        ok: false,
        message: 'Destination citation requires "vault", "note", and a 12-hex "line_id".',
      };
    }
    let dc: string | undefined;
    if (parsed.citation.destination.checksum !== undefined) {
      dc = nonEmptyString(parsed.citation.destination.checksum);
      if (!dc || !CHECKSUM.test(dc)) {
        return {
          ok: false,
          message: 'Destination citation "checksum" must be a 64-hex "sha256:..." string.',
        };
      }
    }
    destination = { vault: dv, note: dn, line_id: dl, ...(dc ? { checksum: dc } : {}) };
  }

  if (!isRecord(parsed.provenance)) {
    return { ok: false, message: 'Receipt requires a "provenance" object.' };
  }
  const extraProv = unknownKeys(parsed.provenance, PROVENANCE_KEYS);
  if (extraProv.length > 0) {
    return {
      ok: false,
      message: 'Provenance contains unsupported fields.',
    };
  }
  const reviewed_by = validIdentity(parsed.provenance.reviewed_by);
  const reviewed_at = validTimestamp(parsed.provenance.reviewed_at);
  const source = nonEmptyString(parsed.provenance.source);
  if (!reviewed_by || !reviewed_at || !source || !ORIGIN_LABEL.test(source)) {
    return {
      ok: false,
      message:
        'Provenance requires a valid identity "reviewed_by", a valid calendar timestamp "reviewed_at", and an origin label "source" (no paths or URLs).',
    };
  }
  let receipt_id: string | undefined;
  if (parsed.provenance.receipt_id !== undefined) {
    receipt_id = nonEmptyString(parsed.provenance.receipt_id);
    if (!receipt_id || !/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(receipt_id)) {
      return { ok: false, message: 'Optional "provenance.receipt_id" must be a plain identifier.' };
    }
  }

  let reported_action: ReportedAction | undefined;
  if (parsed.reported_action !== undefined && parsed.reported_action !== null) {
    if (!isRecord(parsed.reported_action)) {
      return { ok: false, message: '"reported_action" must be an object when provided.' };
    }
    const extraRep = unknownKeys(parsed.reported_action, REPORTED_KEYS);
    if (extraRep.length > 0) {
      return {
        ok: false,
        message: 'Reported action contains unsupported fields.',
      };
    }
    const actor = validIdentity(parsed.reported_action.actor);
    const status = nonEmptyString(parsed.reported_action.status);
    const summary = nonEmptyString(parsed.reported_action.summary);
    const at = validTimestamp(parsed.reported_action.at);
    if (!actor || !status || !ACTION_STATUSES.has(status) || !summary || !at) {
      return {
        ok: false,
        message:
          'Reported action requires a valid identity "actor", "status" (completed|attempted|skipped|declined), "summary", and valid calendar timestamp "at".',
      };
    }
    reported_action = { actor, status: status as ReportedActionStatus, summary, at };
  }

  let independent_check: IndependentCheck | undefined;
  if (parsed.independent_check !== undefined && parsed.independent_check !== null) {
    if (!isRecord(parsed.independent_check)) {
      return { ok: false, message: '"independent_check" must be an object when provided.' };
    }
    const extraCheck = unknownKeys(parsed.independent_check, CHECK_KEYS);
    if (extraCheck.length > 0) {
      return {
        ok: false,
        message: 'Independent check contains unsupported fields.',
      };
    }
    const checker = validIdentity(parsed.independent_check.checker);
    const criterion = nonEmptyString(parsed.independent_check.criterion);
    const outcome = nonEmptyString(parsed.independent_check.outcome);
    const at = validTimestamp(parsed.independent_check.at);
    if (!checker || !criterion || !outcome || !CHECK_OUTCOMES.has(outcome) || !at) {
      return {
        ok: false,
        message:
          'Independent check requires a valid identity "checker", "criterion", "outcome" (passed|failed|inconclusive), and valid calendar timestamp "at".',
      };
    }
    let summary: string | undefined;
    if (parsed.independent_check.summary !== undefined) {
      summary = nonEmptyString(parsed.independent_check.summary);
      if (!summary) {
        return {
          ok: false,
          message: 'Optional "independent_check.summary" must be a non-empty string.',
        };
      }
    }
    independent_check = {
      checker,
      criterion,
      outcome: outcome as IndependentCheckOutcome,
      at,
      ...(summary ? { summary } : {}),
    };
  }

  let contradictory_outcome: ContradictoryOutcome | undefined;
  if (parsed.contradictory_outcome !== undefined && parsed.contradictory_outcome !== null) {
    if (!isRecord(parsed.contradictory_outcome)) {
      return { ok: false, message: '"contradictory_outcome" must be an object when provided.' };
    }
    const extraContra = unknownKeys(parsed.contradictory_outcome, CONTRADICTION_KEYS);
    if (extraContra.length > 0) {
      return {
        ok: false,
        message: 'Contradictory outcome contains unsupported fields.',
      };
    }
    const observer = validIdentity(parsed.contradictory_outcome.observer);
    const summary = nonEmptyString(parsed.contradictory_outcome.summary);
    const at = validTimestamp(parsed.contradictory_outcome.at);
    if (!observer || !summary || !at) {
      return {
        ok: false,
        message:
          'Contradictory outcome requires a valid identity "observer", "summary", and valid calendar timestamp "at".',
      };
    }
    contradictory_outcome = { observer, summary, at };
  }

  let references: ReceiptReference[] | undefined;
  if (parsed.references !== undefined) {
    if (!Array.isArray(parsed.references)) {
      return { ok: false, message: '"references" must be an array when provided.' };
    }
    references = [];
    for (const entry of parsed.references) {
      if (!isRecord(entry)) {
        return { ok: false, message: 'Each reference must be an object with a readable "vault".' };
      }
      const extraRef = unknownKeys(entry, REF_KEYS);
      if (extraRef.length > 0) {
        return {
          ok: false,
          message: 'Reference contains unsupported fields.',
        };
      }
      const rv = nonEmptyString(entry.vault);
      if (!rv) return { ok: false, message: 'Each reference requires a non-empty "vault".' };
      const rn = entry.note === undefined ? undefined : nonEmptyString(entry.note);
      const rl = entry.line_id === undefined ? undefined : nonEmptyString(entry.line_id);
      if (entry.note !== undefined && !rn) {
        return { ok: false, message: 'Reference "note" must be a non-empty string when provided.' };
      }
      if (entry.line_id !== undefined && (!rl || !LINE_ID.test(rl))) {
        return {
          ok: false,
          message: 'Reference "line_id" must be a 12-hex line ID when provided.',
        };
      }
      references.push({ vault: rv, ...(rn ? { note: rn } : {}), ...(rl ? { line_id: rl } : {}) });
    }
  }

  return {
    ok: true,
    receipt: {
      schema: RECEIPT_SCHEMA,
      ...(transfer_id ? { transfer_id } : {}),
      task,
      citation: {
        vault,
        note,
        line_id,
        checksum,
        ...(destination ? { destination } : {}),
      },
      provenance: {
        reviewed_by,
        reviewed_at,
        source,
        ...(receipt_id ? { receipt_id } : {}),
      },
      ...(reported_action ? { reported_action } : {}),
      ...(independent_check ? { independent_check } : {}),
      ...(contradictory_outcome ? { contradictory_outcome } : {}),
      ...(references ? { references } : {}),
    },
  };
}

/**
 * Inspects a local JSON reviewed receipt against a single visible transfer.
 * Fails closed on hidden source references, duplicate keys, arbitrary JSON, mismatched
 * citation revisions or tasks, self-attestation, and missing verification context.
 */
export function inspectReceipt(rawJson: string, context: ReceiptContext): ReceiptInspectionResult {
  const { transfer, readable, expectedTask, expectedRevision } = context;
  const scope = new Set(readable);

  if (
    !scope.has(transfer.source.vault) ||
    (transfer.destination && !scope.has(transfer.destination.vault))
  ) {
    return {
      status: 'rejected',
      reason: 'hidden-reference',
      message: 'Receipt rejected: this transfer is outside your current readable vaults.',
    };
  }

  if (UTF8.encode(rawJson).byteLength > MAX_RECEIPT_BYTES) {
    return {
      status: 'invalid',
      message: 'Receipt JSON exceeds the 64 KB UTF-8 local inspection limit.',
    };
  }

  const trimmed = rawJson.trim();
  if (!trimmed) {
    return { status: 'invalid', message: 'Paste a reviewed receipt JSON object to inspect.' };
  }

  const keyScan = scanJsonDuplicateKeys(trimmed);
  if (keyScan === 'duplicate') {
    return {
      status: 'invalid',
      message: 'Receipt JSON contains duplicate object keys and cannot be inspected.',
    };
  }
  if (keyScan === 'depth') {
    return {
      status: 'invalid',
      message: 'Receipt JSON exceeds the maximum nesting depth.',
    };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return { status: 'invalid', message: 'Not valid JSON. Paste a reviewed receipt object.' };
  }

  if (!isRecord(parsed)) {
    return {
      status: 'invalid',
      message: 'Reviewed receipt must be a JSON object. Arbitrary values are rejected.',
    };
  }

  // Reject any out-of-scope or disallowed source reference before inspecting or displaying claims.
  if (hasHiddenSourceReference(parsed, scope)) {
    return {
      status: 'rejected',
      reason: 'hidden-reference',
      message: 'Receipt rejected: contains a source reference outside your readable vaults.',
    };
  }

  const validated = parseReceiptObject(parsed);
  if (!validated.ok) return { status: 'invalid', message: validated.message };
  const { receipt } = validated;

  const mismatches: string[] = [];
  const missingContext: string[] = [];

  const sourceLocation: 'matched' | 'mismatch' =
    receipt.citation.vault === transfer.source.vault &&
    receipt.citation.note === transfer.source.note
      ? 'matched'
      : 'mismatch';
  if (sourceLocation === 'mismatch') {
    mismatches.push('Source vault or note does not match this visible transfer.');
  }

  const sourceLine: 'matched' | 'mismatch' =
    receipt.citation.line_id === transfer.source.line_id ? 'matched' : 'mismatch';
  if (sourceLine === 'mismatch') {
    mismatches.push(
      `Source line ID mismatch: receipt cites ${receipt.citation.line_id}, visible transfer is ${transfer.source.line_id}.`,
    );
  }

  const expectedSource = liveSourceChecksum(transfer, expectedRevision);
  let sourceChecksum: 'matched' | 'mismatch' | 'missing-live-revision';
  if (!expectedSource) {
    sourceChecksum = 'missing-live-revision';
    missingContext.push(
      'This transfer has no recorded historical source revision; the receipt revision cannot be corroborated.',
    );
  } else if (expectedSource.basis !== 'served-revision') {
    // A currently loaded note checksum cannot prove which historical revision was cited.
    sourceChecksum = 'missing-live-revision';
    missingContext.push(
      receipt.citation.checksum === expectedSource.checksum
        ? 'No historical served revision (read-set) is recorded for this transfer; matching only the current note checksum cannot corroborate the cited revision.'
        : 'No historical served revision (read-set) is recorded for this transfer, and the receipt checksum also differs from the current note.',
    );
  } else if (receipt.citation.checksum !== expectedSource.checksum) {
    sourceChecksum = 'mismatch';
    mismatches.push(
      `Source revision mismatch: receipt checksum ${receipt.citation.checksum} does not match visible transfer revision ${expectedSource.checksum}.`,
    );
  } else if (lineChecksum(transfer, expectedRevision) !== expectedSource.checksum) {
    sourceChecksum = 'missing-live-revision';
    missingContext.push(
      'The note was served, but the visible records do not establish that this line was in that revision.',
    );
  } else {
    sourceChecksum = 'matched';
  }

  let destination: FieldCheckState = 'not-specified';
  if (receipt.citation.destination) {
    const dest = receipt.citation.destination;
    if (!transfer.destination) {
      destination = 'mismatch';
      mismatches.push('Receipt names a destination citation, but this transfer is a read only.');
    } else if (
      dest.vault !== transfer.destination.vault ||
      dest.note !== transfer.destination.note ||
      dest.line_id !== transfer.destination.line_id
    ) {
      destination = 'mismatch';
      mismatches.push(
        `Destination citation mismatch: receipt names ${dest.vault}/${dest.note}#${dest.line_id}, visible transfer has ${transfer.destination.vault}/${transfer.destination.note}#${transfer.destination.line_id}.`,
      );
    } else if (dest.checksum) {
      const liveDestChecksum = nonEmptyString(expectedRevision?.destinationChecksum);
      if (!liveDestChecksum) {
        destination = 'missing-live-revision';
        missingContext.push(
          'Current destination checksum unavailable. A historical destination revision cannot be checked.',
        );
      } else if (dest.checksum !== liveDestChecksum) {
        destination = 'mismatch';
        mismatches.push(
          `Current destination mismatch: receipt checksum ${dest.checksum} differs from the loaded destination note ${liveDestChecksum}.`,
        );
      } else {
        destination = 'matched';
      }
    } else {
      destination = 'matched';
    }
  }

  const confirmedReceiver = receiverName(transfer);
  const receiverOpaque = !confirmedReceiver;
  // Transfer IDs embed the actor. Even an equality check would reveal an opaque receiver.
  let transferId: ReceiptEvaluation['checks']['transferId'] = 'not-specified';
  if (receipt.transfer_id !== undefined) {
    if (receiverOpaque) {
      transferId = 'opaque';
    } else if (receipt.transfer_id === transfer.id) {
      transferId = 'matched';
    } else {
      transferId = 'mismatch';
      mismatches.push('Receipt transfer_id does not match this visible transfer.');
    }
  }

  const wantedTask = expectedTask.trim();
  let task: TaskCheckState;
  if (!wantedTask) {
    task = 'missing-expected-task';
    missingContext.push('Enter an expected task to match this receipt against a specific task.');
  } else if (receipt.task !== wantedTask) {
    task = 'mismatch';
    mismatches.push(`Task mismatch: receipt is for "${receipt.task}", expected "${wantedTask}".`);
  } else {
    task = 'matched';
  }

  // The last identity is the actor before alias resolution. Earlier identities include
  // the person the agent worked for.
  const matchesReceiver = (identity: string) =>
    !receiverOpaque &&
    (sameActor(identity, transfer.receiver.actor) ||
      sameActor(identity, transfer.receiver.chain.at(-1) ?? ''));
  if (receiverOpaque) {
    missingContext.push(
      'Transfer receiver is unconfirmed in live records; external receipts cannot be corroborated against an unknown receiver.',
    );
  }

  let actor: 'matched' | 'mismatch' | 'opaque' | 'not-specified' = 'not-specified';
  let selfReport: SelfReportResult;
  if (!receipt.reported_action) {
    selfReport = {
      state: 'missing',
      message: 'Missing · No reported action was included in this receipt.',
    };
  } else {
    const rep = receipt.reported_action;
    if (receiverOpaque) {
      actor = 'opaque';
    } else if (matchesReceiver(rep.actor)) {
      actor = 'matched';
    } else {
      actor = 'mismatch';
      mismatches.push(
        `Reported action actor "${rep.actor}" does not match this transfer's receiver (${confirmedReceiver}).`,
      );
    }
    selfReport = {
      state: 'present',
      actor: rep.actor,
      status: rep.status,
      summary: rep.summary,
      at: rep.at,
      actorMatch: actor,
    };
  }

  // Never compare user-controlled identities against an opaque receiver; doing so would
  // create an oracle for the hidden receiver identity.
  const isSelfAttesting = (identity: string): boolean =>
    matchesReceiver(identity) ||
    (receipt.reported_action !== undefined && sameActor(identity, receipt.reported_action.actor));

  const selfReviewed = isSelfAttesting(receipt.provenance.reviewed_by);

  let independentCheck: IndependentCheckResult;
  if (!receipt.independent_check) {
    independentCheck = {
      state: 'missing',
      message: 'Missing · No independent check was recorded in this receipt.',
    };
  } else {
    const check = receipt.independent_check;
    if (isSelfAttesting(check.checker)) {
      independentCheck = {
        state: 'self-attested',
        checker: check.checker,
        criterion: check.criterion,
        claimedOutcome: check.outcome,
        at: check.at,
        ...(check.summary ? { summary: check.summary } : {}),
        message:
          'Rejected as independent check (self-attestation): checker is not independent of the reporting actor or transfer receiver.',
      };
    } else if (check.outcome === 'failed') {
      independentCheck = {
        state: 'negative',
        checker: check.checker,
        criterion: check.criterion,
        at: check.at,
        ...(check.summary ? { summary: check.summary } : {}),
        message: 'Negative result (Failed)',
      };
    } else if (check.outcome === 'inconclusive') {
      independentCheck = {
        state: 'inconclusive',
        checker: check.checker,
        criterion: check.criterion,
        at: check.at,
        ...(check.summary ? { summary: check.summary } : {}),
        message: 'Inconclusive · Independent check recorded neither pass nor fail.',
      };
    } else {
      independentCheck = {
        state: 'passed',
        checker: check.checker,
        criterion: check.criterion,
        at: check.at,
        ...(check.summary ? { summary: check.summary } : {}),
        message: 'Passed',
      };
    }
  }

  // Keep contradictory outcomes strictly explicit rather than inferring contradiction from
  // a completed action whose separate independent check failed.
  const contradiction: ContradictionResult = receipt.contradictory_outcome
    ? { state: 'present', explicit: receipt.contradictory_outcome }
    : { state: 'none' };

  let verdict: ReceiptVerdict;
  if (mismatches.length > 0) {
    verdict = 'mismatch';
  } else if (missingContext.length > 0) {
    verdict = 'unverified-missing-context';
  } else if (independentCheck.state === 'self-attested' || selfReviewed) {
    verdict = 'self-attested';
  } else if (contradiction.state === 'present') {
    verdict = 'contradicted';
  } else if (independentCheck.state === 'negative') {
    verdict = 'negative';
  } else if (independentCheck.state === 'missing') {
    verdict = 'unverified-missing-check';
  } else if (independentCheck.state === 'inconclusive') {
    verdict = 'unverified-inconclusive-check';
  } else if (selfReport.state === 'missing') {
    verdict = 'independent-check-only';
  } else if (selfReport.status !== 'completed') {
    verdict = 'action-not-completed';
  } else {
    verdict = 'corroborated';
  }

  return {
    status: 'evaluated',
    verdict,
    receipt,
    ...(expectedSource ? { expectedSourceChecksum: expectedSource } : {}),
    checks: {
      sourceLocation,
      sourceLine,
      sourceChecksum,
      destination,
      transferId,
      task,
      actor,
      receiverOpaque,
      mismatches,
      missingContext,
    },
    provenance: { ...receipt.provenance, selfReviewed },
    selfReport,
    independentCheck,
    contradiction,
  };
}
