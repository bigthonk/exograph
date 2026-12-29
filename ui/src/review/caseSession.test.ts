import { afterEach, describe, expect, it, vi } from 'vitest';

import { ALICE, WRITER } from '../compose/testing';
import {
  applyPresentationOrder,
  CASE_SESSION_PREFIX,
  caseSessionScopeKey,
  caseSessionStorageKey,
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
    expect(recordAssignedOrder(ada, scope, [H3, H1])).toBe(true);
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
    expect(recordAssignedOrder(ada, scope, [H1, H2, H3])).toBe(true);
    expect(readCaseSession(ada, scope).session.order).toEqual([H3, H1, H2]);
  });

  it('records shown candidates and skips separately from verdicts and isolates callers', () => {
    expect(recordShownCandidates(ada, scope, [H1, H2])).toBe(true);
    expect(setCandidateSkipped(ada, scope, H1, true)).toBe(true);
    expect(setActiveCandidate(ada, scope, H2)).toBe(true);

    const adaState = readCaseSession(ada, scope).session;
    expect(adaState.shown).toEqual([H1, H2]);
    expect(adaState.skipped).toEqual([H1]);
    expect(adaState.active).toBe(H2);

    // Unskipping removes only that handle and never touches shown or order.
    expect(setCandidateSkipped(ada, scope, H1, false)).toBe(true);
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
    expect(recordAssignedOrder(ada, scope, ['not-a-handle', H1])).toBe(true);
    expect(readCaseSession(ada, scope).session.order).toEqual([H1]);
    expect(setCandidateSkipped(ada, scope, 'bad', true)).toBe(false);

    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    expect(recordShownCandidates(ada, scope, [H2])).toBe(false);
    const fallback = readCaseSession(ada, scope);
    expect(fallback.kept).toBe(false);
    expect(fallback.session.shown).toEqual([H2]);
    expect(
      Object.keys(window.localStorage).filter((k) => k.startsWith(CASE_SESSION_PREFIX)),
    ).toHaveLength(1);
  });
});
