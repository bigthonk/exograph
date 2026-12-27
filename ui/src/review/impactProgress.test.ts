import { afterEach, describe, expect, it, vi } from 'vitest';

import { ALICE, WRITER } from '../compose/testing';
import {
  callerKey,
  clearCorrectionProgress,
  correctionKey,
  dependentStatus,
  MAX_CALLERS,
  MAX_CORRECTIONS,
  MAX_DEPENDENTS,
  MAX_STORAGE_BYTES,
  readInspected,
  resetImpactProgress,
  STORAGE_KEY,
  summarizeProgress,
  toggleDependentInspected,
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
const rev1 = `sha256:${'1'.repeat(64)}`;
const rev2 = `sha256:${'2'.repeat(64)}`;

afterEach(() => {
  vi.restoreAllMocks();
  resetImpactProgress();
});

describe('impactProgress', () => {
  it('keys progress by project, caller, correction and dependent revision', () => {
    const corrOrg = correctionKey(scopeOrg);
    const corrOtherProject = correctionKey(scopeOtherProject);
    const corrReplacement = correctionKey(scopeReplacement);

    toggleDependentInspected(ada, corrOrg, depA, rev1);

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
    expect(window.localStorage.getItem(STORAGE_KEY)).not.toBeNull();

    // Toggling a reopened dependent updates its saved revision rather than removing it.
    toggleDependentInspected(ada, corr, depA, rev2);
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev2 });

    // Toggling at the matching revision unmarks it and removes the empty storage key.
    toggleDependentInspected(ada, corr, depA, rev2);
    expect(readInspected(ada, corr)).toEqual({});
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it('clears one correction for one caller without disturbing other callers or corrections', () => {
    const corr1 = correctionKey(scopeOrg);
    const corr2 = correctionKey(scopeReplacement);

    toggleDependentInspected(ada, corr1, depA, rev1);
    toggleDependentInspected(ada, corr2, depA, rev1);
    toggleDependentInspected(alice, corr1, depB, rev1);

    clearCorrectionProgress(ada, corr1);

    expect(readInspected(ada, corr1)).toEqual({});
    expect(readInspected(ada, corr2)).toEqual({ [depA]: rev1 });
    expect(readInspected(alice, corr1)).toEqual({ [depB]: rev1 });
  });

  it('summarizes loaded, reopened and outside-loaded saved checks accurately', () => {
    const corr = correctionKey(scopeOrg);
    toggleDependentInspected(ada, corr, depA, rev1);
    toggleDependentInspected(ada, corr, depB, rev1);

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

  it('recovers cleanly from malformed storage and ignores invalid entries', () => {
    window.localStorage.setItem(STORAGE_KEY, '{not json');
    expect(readInspected(ada, correctionKey(scopeOrg))).toEqual({});

    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        v: 1,
        callers: {
          [ada]: {
            [correctionKey(scopeOrg)]: {
              [depA]: rev1,
              [depB]: '',
              badNumber: 42,
            },
          },
        },
      }),
    );
    expect(readInspected(ada, correctionKey(scopeOrg))).toEqual({ [depA]: rev1 });
    // Prototype property names never match as inspected.
    expect(dependentStatus(readInspected(ada, correctionKey(scopeOrg)), 'toString', rev1)).toBe(
      'pending',
    );
  });

  it('bounds stored dependents and corrections to prevent unbounded growth', () => {
    const corr = correctionKey(scopeOrg);
    for (let i = 0; i < MAX_DEPENDENTS + 10; i++) {
      toggleDependentInspected(ada, corr, JSON.stringify([`dep-${String(i)}.md`, String(i)]), rev1);
    }
    const savedDeps = Object.keys(readInspected(ada, corr));
    expect(savedDeps).toHaveLength(MAX_DEPENDENTS);
    expect(savedDeps).not.toContain(JSON.stringify(['dep-0.md', '0']));
    expect(savedDeps).toContain(
      JSON.stringify([`dep-${String(MAX_DEPENDENTS + 9)}.md`, String(MAX_DEPENDENTS + 9)]),
    );

    for (let i = 0; i < MAX_CORRECTIONS + 5; i++) {
      const c = correctionKey({ ...scopeOrg, correction: `corr-${String(i)}` });
      toggleDependentInspected(ada, c, depA, rev1);
    }
    expect(readInspected(ada, correctionKey({ ...scopeOrg, correction: 'corr-0' }))).toEqual({});
    expect(
      readInspected(
        ada,
        correctionKey({ ...scopeOrg, correction: `corr-${String(MAX_CORRECTIONS + 4)}` }),
      ),
    ).toEqual({ [depA]: rev1 });
  });

  it('falls back to in-page memory when localStorage refuses writes and reconciles without overwriting another caller', () => {
    const corr = correctionKey(scopeOrg);
    const depC = JSON.stringify(['chairs.md', '333333333333']);

    // 1. Ada marks depA while storage rejects writes (quota full).
    let failWrites = true;
    const origSetItem = Storage.prototype.setItem.bind(window.localStorage);
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation((key: string, value: string) => {
      if (failWrites) throw new DOMException('quota exceeded', 'QuotaExceededError');
      origSetItem(key, value);
    });

    toggleDependentInspected(ada, corr, depA, rev1);
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();

    // 2. Space frees up and another tab writes Alice's progress directly to storage.
    failWrites = false;
    origSetItem(
      STORAGE_KEY,
      JSON.stringify({ v: 1, callers: { [alice]: { [corr]: { [depB]: rev1 } } } }),
    );

    // 3. Ada marks depC; reconciliation keeps Alice's persisted entry and flushes Ada's pending delta.
    toggleDependentInspected(ada, corr, depC, rev1);
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev1, [depC]: rev1 });
    expect(readInspected(alice, corr)).toEqual({ [depB]: rev1 });

    // Clearing Ada's progress still leaves Alice's persisted progress untouched.
    clearCorrectionProgress(ada, corr);
    expect(readInspected(ada, corr)).toEqual({});
    expect(readInspected(alice, corr)).toEqual({ [depB]: rev1 });
  });

  it('does not overwrite persistent storage when getItem fails transiently', () => {
    const corr = correctionKey(scopeOrg);
    toggleDependentInspected(alice, corr, depB, rev1);
    const before = window.localStorage.getItem(STORAGE_KEY);
    expect(before).not.toBeNull();

    let failReads = true;
    const origGetItem = Storage.prototype.getItem.bind(window.localStorage);
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation((key: string) => {
      if (failReads) throw new DOMException('blocked', 'SecurityError');
      return origGetItem(key);
    });
    const setSpy = vi.spyOn(Storage.prototype, 'setItem');

    // Transient read failure keeps Ada's mark in-page without clobbering Alice in localStorage.
    toggleDependentInspected(ada, corr, depA, rev1);
    expect(setSpy).not.toHaveBeenCalled();
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });

    // Once reads work again, Alice's persisted progress is still intact and merges cleanly.
    failReads = false;
    expect(readInspected(alice, corr)).toEqual({ [depB]: rev1 });
    toggleDependentInspected(ada, corr, depB, rev1);
    expect(readInspected(alice, corr)).toEqual({ [depB]: rev1 });
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev1, [depB]: rev1 });
  });

  it('bounds stored callers and total serialized storage size across distinct callers', () => {
    const corr = correctionKey(scopeOrg);
    for (let i = 0; i < MAX_CALLERS + 5; i++) {
      const caller = callerKey({
        mode: 'hosted',
        caller: {
          actor: `person:user-${String(i)}`,
          chain: [`person:user-${String(i)}`, `agent:bot-${String(i)}`],
          identity_trust: 'credential',
        },
      });
      toggleDependentInspected(caller, corr, depA, rev1);
    }
    const oldest = callerKey({
      mode: 'hosted',
      caller: {
        actor: 'person:user-0',
        chain: ['person:user-0', 'agent:bot-0'],
        identity_trust: 'credential',
      },
    });
    const newest = callerKey({
      mode: 'hosted',
      caller: {
        actor: `person:user-${String(MAX_CALLERS + 4)}`,
        chain: [`person:user-${String(MAX_CALLERS + 4)}`, `agent:bot-${String(MAX_CALLERS + 4)}`],
        identity_trust: 'credential',
      },
    });
    expect(readInspected(oldest, corr)).toEqual({});
    expect(readInspected(newest, corr)).toEqual({ [depA]: rev1 });

    // Large note paths across callers still stay within MAX_STORAGE_BYTES.
    const raw = window.localStorage.getItem(STORAGE_KEY) ?? '';
    expect(raw.length).toBeLessThanOrEqual(MAX_STORAGE_BYTES);
    const bigNote = 'a'.repeat(1800);
    for (let c = 0; c < 10; c++) {
      const caller = callerKey({
        mode: 'local',
        caller: {
          actor: `person:heavy-${String(c)}`,
          chain: [`person:heavy-${String(c)}`],
          identity_trust: 'local',
        },
      });
      for (let d = 0; d < 20; d++) {
        toggleDependentInspected(
          caller,
          correctionKey({ ...scopeOrg, correction: `heavy-${String(c)}-${String(d)}` }),
          JSON.stringify([`${bigNote}-${String(d)}.md`, String(d).padStart(12, '0')]),
          rev1,
        );
      }
    }
    expect((window.localStorage.getItem(STORAGE_KEY) ?? '').length).toBeLessThanOrEqual(
      MAX_STORAGE_BYTES,
    );
  });

  it('rejects non-SHA-256 revision strings in toggles, status checks and persisted storage', () => {
    const corr = correctionKey(scopeOrg);
    toggleDependentInspected(ada, corr, depA, 'Set out 80 chairs');
    expect(readInspected(ada, corr)).toEqual({});
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(dependentStatus({ [depA]: 'Set out 80 chairs' }, depA, 'Set out 80 chairs')).toBe(
      'pending',
    );

    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({
        v: 1,
        callers: {
          [ada]: {
            [corr]: { [depA]: 'Set out 80 chairs', [depB]: rev1 },
          },
        },
      }),
    );
    expect(readInspected(ada, corr)).toEqual({ [depB]: rev1 });
  });
});
