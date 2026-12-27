import { afterEach, describe, expect, it, vi } from 'vitest';

import { ALICE, WRITER } from '../compose/testing';
import {
  callerKey,
  clearCorrectionProgress,
  correctionKey,
  dependentStatus,
  isValidDependentKey,
  MAX_CALLERS,
  MAX_CORRECTIONS,
  MAX_DEPENDENTS,
  MAX_STORAGE_BYTES,
  progressStorageKey,
  readInspected,
  resetImpactProgress,
  setDependentInspected,
  STORAGE_PREFIX,
  summarizeProgress,
  toggleDependentInspected,
  utf8Bytes,
  type CorrectionScope,
} from './impactProgress';

const scopeOrg: CorrectionScope = {
  project: 'org',
  note: 'capacity.md',
  line: 'abcdef123456',
  correction: 'feedfacecafe',
};

const scopeOtherProject: CorrectionScope = {
  ...scopeOrg,
  project: 'team/ops',
};

const scopeReplacement: CorrectionScope = {
  ...scopeOrg,
  line: 'feedfacecafe',
  correction: 'cafebabedead',
};

const ada = callerKey(WRITER);
const alice = callerKey(ALICE);
const depA = JSON.stringify(['seats.md', '111111111111']);
const depB = JSON.stringify(['tickets.md', '222222222222']);
const depC = JSON.stringify(['chairs.md', '333333333333']);
const rev1 = `sha256:${'1'.repeat(64)}`;
const rev2 = `sha256:${'2'.repeat(64)}`;

function allProgressKeys(): string[] {
  const keys: string[] = [];
  for (let i = 0; i < window.localStorage.length; i++) {
    const key = window.localStorage.key(i);
    if (key?.startsWith(STORAGE_PREFIX)) keys.push(key);
  }
  return keys;
}

function totalStoredUtf8Bytes(): number {
  return allProgressKeys().reduce(
    (sum, key) => sum + utf8Bytes(key) + utf8Bytes(window.localStorage.getItem(key) ?? ''),
    0,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  resetImpactProgress();
});

describe('impactProgress', () => {
  it('keys progress by project, caller, correction and dependent revision', () => {
    const corrOrg = correctionKey(scopeOrg);
    const corrOtherProject = correctionKey(scopeOtherProject);
    const corrReplacement = correctionKey(scopeReplacement);

    setDependentInspected(ada, corrOrg, depA, rev1, true);

    expect(readInspected(ada, corrOrg)).toEqual({ [depA]: rev1 });
    expect(readInspected(alice, corrOrg)).toEqual({});
    expect(readInspected(ada, corrOtherProject)).toEqual({});
    expect(readInspected(ada, corrReplacement)).toEqual({});

    // Same actor with a different chain or mode is a distinct caller.
    const adaAgent = callerKey({
      mode: 'local',
      caller: { ...WRITER.caller, chain: ['person:ada', 'agent:helper'] },
    });
    const adaHosted = callerKey({
      mode: 'hosted',
      caller: { ...WRITER.caller, identity_trust: 'credential' },
    });
    expect(readInspected(adaAgent, corrOrg)).toEqual({});
    expect(readInspected(adaHosted, corrOrg)).toEqual({});

    // Dependent status distinguishes pending, inspected and reopened on revision change.
    const saved = readInspected(ada, corrOrg);
    expect(dependentStatus(saved, depA, rev1)).toBe('inspected');
    expect(dependentStatus(saved, depA, rev2)).toBe('reopened');
    expect(dependentStatus(saved, depB, rev1)).toBe('pending');
    expect(dependentStatus(saved, depA, '')).toBe('pending');
  });

  it('toggles off at the same revision, re-marks at a new revision and prunes empty storage', () => {
    const corr = correctionKey(scopeOrg);

    toggleDependentInspected(ada, corr, depA, rev1);
    expect(allProgressKeys()).toHaveLength(1);

    // Toggling a reopened dependent updates its saved revision rather than removing it.
    toggleDependentInspected(ada, corr, depA, rev2);
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev2 });

    // Toggling at the matching revision unmarks it and removes the empty storage key.
    toggleDependentInspected(ada, corr, depA, rev2);
    expect(readInspected(ada, corr)).toEqual({});
    expect(allProgressKeys()).toEqual([]);
  });

  it('stores distinct callers and corrections under independent storage keys', () => {
    const corr1 = correctionKey(scopeOrg);
    const corr2 = correctionKey(scopeReplacement);

    setDependentInspected(ada, corr1, depA, rev1, true);
    setDependentInspected(ada, corr2, depA, rev1, true);
    setDependentInspected(alice, corr1, depB, rev1, true);

    expect(progressStorageKey(ada, corr1)).not.toBe(progressStorageKey(alice, corr1));
    expect(progressStorageKey(ada, corr1)).not.toBe(progressStorageKey(ada, corr2));
    expect(allProgressKeys()).toHaveLength(3);

    clearCorrectionProgress(ada, corr1);

    expect(readInspected(ada, corr1)).toEqual({});
    expect(readInspected(ada, corr2)).toEqual({ [depA]: rev1 });
    expect(readInspected(alice, corr1)).toEqual({ [depB]: rev1 });
  });

  it('summarizes loaded, reopened and outside-loaded saved checks accurately', () => {
    const corr = correctionKey(scopeOrg);
    setDependentInspected(ada, corr, depA, rev1, true);
    setDependentInspected(ada, corr, depB, rev1, true);

    // Only depA is on page 1, and it changed to rev2; depB is still on unread page 2.
    const summary = summarizeProgress([{ key: depA, revision: rev2 }], readInspected(ada, corr));
    expect(summary).toEqual({
      total: 1,
      inspected: 0,
      reopened: 1,
      remaining: 1,
      savedTotal: 2,
      savedOutsideLoaded: 1,
    });
  });

  it('recovers cleanly from malformed storage and rejects non-contract keys or revisions', () => {
    const corr = correctionKey(scopeOrg);
    const key = progressStorageKey(ada, corr);
    window.localStorage.setItem(key, '{not json');
    expect(readInspected(ada, corr)).toEqual({});

    const badLineIdKey = JSON.stringify(['seats.md', 'Set out 80 chairs']);
    const badSpanKey = JSON.stringify(['seats.md', [0, -1]]);
    expect(isValidDependentKey(depA)).toBe(true);
    expect(isValidDependentKey(JSON.stringify(['plan.md', [7, 7]]))).toBe(true);
    expect(isValidDependentKey(JSON.stringify(['plan.md', null]))).toBe(true);
    expect(isValidDependentKey(badLineIdKey)).toBe(false);
    expect(isValidDependentKey(badSpanKey)).toBe(false);

    // Writing invalid identifiers or revisions is ignored.
    setDependentInspected(ada, corr, badLineIdKey, rev1, true);
    setDependentInspected(ada, corr, depA, 'Set out 80 chairs', true);
    expect(readInspected(ada, corr)).toEqual({});
    expect(dependentStatus({ [depA]: 'Set out 80 chairs' }, depA, 'Set out 80 chairs')).toBe(
      'pending',
    );

    window.localStorage.setItem(
      key,
      JSON.stringify({
        v: 1,
        t: 1,
        items: {
          [depA]: rev1,
          [depB]: 'Set out 80 chairs',
          [badLineIdKey]: rev1,
        },
      }),
    );
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
    expect(dependentStatus(readInspected(ada, corr), 'toString', rev1)).toBe('pending');
  });

  it('preserves explicit unmark and clear intentions when getItem fails transiently', () => {
    const corr = correctionKey(scopeOrg);
    setDependentInspected(ada, corr, depA, rev1, true);
    setDependentInspected(ada, corr, depB, rev1, true);
    setDependentInspected(alice, corr, depC, rev1, true);

    let failReads = true;
    const origGetItem = Storage.prototype.getItem.bind(window.localStorage);
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation((k: string) => {
      if (failReads) throw new DOMException('blocked', 'SecurityError');
      return origGetItem(k);
    });
    const setSpy = vi.spyOn(Storage.prototype, 'setItem');

    // Transient read failure on explicit unmark records removal rather than reversing into a mark.
    setDependentInspected(ada, corr, depA, rev1, false);
    expect(setSpy).not.toHaveBeenCalled();

    // Recover reads and explicitly unmark/flush: depA is removed, depB and Alice remain intact.
    failReads = false;
    setDependentInspected(ada, corr, depC, rev1, true);
    expect(readInspected(ada, corr)).toEqual({ [depB]: rev1, [depC]: rev1 });
    expect(readInspected(alice, corr)).toEqual({ [depC]: rev1 });

    // Transient read failure on explicit clear records removals for the known keys.
    failReads = true;
    clearCorrectionProgress(ada, corr, [depB, depC]);
    failReads = false;
    // Another mutation flushes the pending removals cleanly.
    setDependentInspected(ada, corr, depA, rev1, true);
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
  });

  it('does not erase another tab’s newer progress when a pending clear recovers', () => {
    const corr = correctionKey(scopeOrg);
    const key = progressStorageKey(ada, corr);
    setDependentInspected(ada, corr, depA, rev1, true);

    let failWrites = true;
    const origSetItem = Storage.prototype.setItem.bind(window.localStorage);
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation((k: string, value: string) => {
      if (failWrites) throw new DOMException('quota exceeded', 'QuotaExceededError');
      origSetItem(k, value);
    });
    const origRemoveItem = Storage.prototype.removeItem.bind(window.localStorage);
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation((k: string) => {
      if (failWrites) throw new DOMException('quota exceeded', 'QuotaExceededError');
      origRemoveItem(k);
    });

    // Tab 1 clears progress (knowing depA) while storage refuses writes.
    clearCorrectionProgress(ada, corr, [depA]);
    expect(readInspected(ada, corr)).toEqual({});

    // Tab 2 later writes depB to the same correction after storage frees up.
    failWrites = false;
    origSetItem(
      key,
      JSON.stringify({ v: 1, t: Date.now(), items: { [depA]: rev1, [depB]: rev1 } }),
    );

    // Tab 1 marks depC and reconciles: depA is removed, depB from Tab 2 is preserved, depC is saved.
    setDependentInspected(ada, corr, depC, rev1, true);
    expect(readInspected(ada, corr)).toEqual({ [depB]: rev1, [depC]: rev1 });
  });

  it('bounds persistent storage by dependents, corrections, callers and UTF-8 bytes', () => {
    const corr = correctionKey(scopeOrg);
    for (let i = 0; i < MAX_DEPENDENTS + 10; i++) {
      const id = i.toString(16).padStart(12, '0');
      setDependentInspected(ada, corr, JSON.stringify([`dep-${String(i)}.md`, id]), rev1, true);
    }
    const savedDeps = Object.keys(readInspected(ada, corr));
    expect(savedDeps).toHaveLength(MAX_DEPENDENTS);
    expect(savedDeps).not.toContain(JSON.stringify(['dep-0.md', '000000000000']));

    for (let i = 0; i < MAX_CORRECTIONS + 5; i++) {
      const c = correctionKey({ ...scopeOrg, correction: i.toString(16).padStart(12, '0') });
      setDependentInspected(ada, c, depA, rev1, true);
    }
    expect(readInspected(ada, correctionKey({ ...scopeOrg, correction: '000000000000' }))).toEqual(
      {},
    );

    for (let i = 0; i < MAX_CALLERS + 5; i++) {
      const caller = callerKey({
        mode: 'hosted',
        caller: {
          actor: `person:user-${String(i)}`,
          chain: [`person:user-${String(i)}`, `agent:bot-${String(i)}`],
          identity_trust: 'credential',
        },
      });
      setDependentInspected(caller, corr, depA, rev1, true);
    }
    const oldestCaller = callerKey({
      mode: 'hosted',
      caller: {
        actor: 'person:user-0',
        chain: ['person:user-0', 'agent:bot-0'],
        identity_trust: 'credential',
      },
    });
    expect(readInspected(oldestCaller, corr)).toEqual({});

    // Multibyte CJK note paths stay within MAX_STORAGE_BYTES in true UTF-8 byte length.
    const cjkPath = '決'.repeat(900);
    for (let i = 0; i < 150; i++) {
      const id = i.toString(16).padStart(12, '0');
      setDependentInspected(
        ada,
        correctionKey({ ...scopeOrg, correction: id }),
        JSON.stringify([`${cjkPath}-${String(i)}.md`, id]),
        rev1,
        true,
      );
    }
    expect(totalStoredUtf8Bytes()).toBeLessThanOrEqual(MAX_STORAGE_BYTES);
  });

  it('bounds in-page fallback memory under sustained storage failure', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });

    for (let i = 0; i < MAX_CORRECTIONS + 5; i++) {
      const c = correctionKey({ ...scopeOrg, correction: i.toString(16).padStart(12, '0') });
      setDependentInspected(ada, c, depA, rev1, true);
    }
    expect(readInspected(ada, correctionKey({ ...scopeOrg, correction: '000000000000' }))).toEqual(
      {},
    );
    expect(
      readInspected(
        ada,
        correctionKey({
          ...scopeOrg,
          correction: (MAX_CORRECTIONS + 4).toString(16).padStart(12, '0'),
        }),
      ),
    ).toEqual({ [depA]: rev1 });

    const corr = correctionKey(scopeOrg);
    for (let i = 0; i < MAX_CALLERS + 5; i++) {
      const caller = callerKey({
        mode: 'hosted',
        caller: {
          actor: `person:offline-${String(i)}`,
          chain: [`person:offline-${String(i)}`],
          identity_trust: 'credential',
        },
      });
      setDependentInspected(caller, corr, depA, rev1, true);
    }
    const oldestOffline = callerKey({
      mode: 'hosted',
      caller: {
        actor: 'person:offline-0',
        chain: ['person:offline-0'],
        identity_trust: 'credential',
      },
    });
    expect(readInspected(oldestOffline, corr)).toEqual({});
  });
});
