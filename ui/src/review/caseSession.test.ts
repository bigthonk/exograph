import { afterEach, describe, expect, it, vi } from 'vitest';

import { ALICE, WRITER } from '../compose/testing';
import {
  applyPresentationOrder,
  CASE_SESSION_PREFIX,
  caseSessionScopeKey,
  caseSessionStorageKey,
  MAX_HANDLES_PER_CASE,
  readCaseSession,
  recordAssignedOrder,
  recordShownCandidates,
  resetCaseSession,
  setActiveCandidate,
  setCandidateSkipped,
} from './caseSession';
import { callerKey } from './impactProgress';

const H1 = '1'.repeat(64);
const H2 = '2'.repeat(64);
const H3 = '3'.repeat(64);
const H4 = '4'.repeat(64);
const EVENT = 'e'.repeat(64);

const scope = caseSessionScopeKey({ project: 'fair', scope: 'org', event: EVENT });
const ada = callerKey(WRITER);
const alice = callerKey(ALICE);

afterEach(() => {
  vi.restoreAllMocks();
  window.localStorage.clear();
  resetCaseSession();
});

describe('caseSession', () => {
  it('preserves assigned presentation order across interruptions and pagination appends', () => {
    expect(recordAssignedOrder(ada, scope, [H3, H1])).toEqual({
      kept: true,
      truncated: false,
      applied: true,
    });
    // Simulate reload / interruption by clearing only in-memory state.
    resetCaseSession();

    const loaded = readCaseSession(ada, scope);
    expect(loaded.kept).toBe(true);
    expect(loaded.session.order).toEqual([H3, H1]);

    // Server returns items in a different order plus a new page handle H2.
    const items = [H1, H2, H3, H4].map((handle) => ({ candidate: { revision: { handle } } }));
    const ordered = applyPresentationOrder(items, loaded.session.order);
    expect(ordered.map((x) => x.candidate.revision.handle)).toEqual([H3, H1, H2, H4]);

    // Appending newly arrived handles keeps earlier order intact.
    expect(recordAssignedOrder(ada, scope, [H1, H2, H3])).toEqual({
      kept: true,
      truncated: false,
      applied: true,
    });
    expect(readCaseSession(ada, scope).session.order).toEqual([H3, H1, H2]);
  });

  it('records shown candidates and skips separately from verdicts and isolates callers', () => {
    expect(recordShownCandidates(ada, scope, [H1, H2])).toEqual({
      kept: true,
      truncated: false,
      applied: true,
    });
    expect(setCandidateSkipped(ada, scope, H1, true)).toEqual({
      kept: true,
      truncated: false,
      applied: true,
    });
    expect(setActiveCandidate(ada, scope, H2)).toEqual({
      kept: true,
      truncated: false,
      applied: true,
    });

    const adaState = readCaseSession(ada, scope).session;
    expect(adaState.shown).toEqual([H1, H2]);
    expect(adaState.skipped).toEqual([H1]);
    expect(adaState.active).toBe(H2);

    // Unskipping removes only that handle and never touches shown or order.
    expect(setCandidateSkipped(ada, scope, H1, false)).toEqual({
      kept: true,
      truncated: false,
      applied: true,
    });
    const afterUnskip = readCaseSession(ada, scope).session;
    expect(afterUnskip.skipped).toEqual([]);
    expect(afterUnskip.shown).toEqual([H1, H2]);
    expect(afterUnskip.order).toEqual([H1, H2]);

    // Another caller sees an empty session.
    expect(readCaseSession(alice, scope).session).toEqual({
      order: [],
      shown: [],
      skipped: [],
    });

    // Stored payload contains only opaque handles — never verdicts or note text.
    const raw = window.localStorage.getItem(caseSessionStorageKey(ada, scope)) ?? '';
    expect(raw).not.toMatch(/revise|retain|uncertain|verdict|seating\.md/i);
  });

  it('rejects malformed handles and falls back cleanly when browser storage is blocked', () => {
    expect(recordAssignedOrder(ada, scope, ['not-a-handle', H1])).toEqual({
      kept: true,
      truncated: false,
      applied: true,
    });
    expect(readCaseSession(ada, scope).session.order).toEqual([H1]);
    expect(setCandidateSkipped(ada, scope, 'bad', true)).toEqual({
      kept: false,
      truncated: false,
      applied: false,
    });

    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    expect(recordShownCandidates(ada, scope, [H2])).toEqual({
      kept: false,
      truncated: false,
      applied: true,
    });
    const fallback = readCaseSession(ada, scope);
    expect(fallback.kept).toBe(false);
    expect(fallback.session.shown).toEqual([H2]);
    expect(
      Object.keys(window.localStorage).filter((k) => k.startsWith(CASE_SESSION_PREFIX)),
    ).toHaveLength(1);
  });

  it('explicitly reports truncation at MAX_HANDLES_PER_CASE instead of silently succeeding', () => {
    const handles = Array.from({ length: MAX_HANDLES_PER_CASE + 1 }, (_, i) =>
      i.toString(16).padStart(64, '0'),
    );
    const orderRes = recordAssignedOrder(ada, scope, handles);
    expect(orderRes.truncated).toBe(true);
    expect(readCaseSession(ada, scope).session.order).toHaveLength(MAX_HANDLES_PER_CASE);

    // Seed MAX_HANDLES_PER_CASE skips directly in storage, then verify the next skip reports applied: false.
    const key = caseSessionStorageKey(ada, scope);
    const fullHandles = handles.slice(0, MAX_HANDLES_PER_CASE);
    window.localStorage.setItem(
      key,
      JSON.stringify({ v: 1, t: 10, order: fullHandles, shown: [], skipped: fullHandles }),
    );
    resetCaseSession();

    const overflowHandle = handles[MAX_HANDLES_PER_CASE] ?? H1;
    const skipRes = setCandidateSkipped(ada, scope, overflowHandle, true);
    expect(skipRes.applied).toBe(false);
    expect(skipRes.truncated).toBe(true);
    expect(readCaseSession(ada, scope).session.skipped).not.toContain(overflowHandle);
  });
});
