import { afterEach, describe, expect, it, vi } from 'vitest';

import { ALICE, WRITER } from '../compose/testing';
import {
  callerKey,
  clearCorrectionProgress,
  correctionKey,
  dependentStatus,
  MAX_CORRECTIONS,
  MAX_DEPENDENTS,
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

  it('falls back to in-page memory when localStorage refuses writes', () => {
    const corr = correctionKey(scopeOrg);
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });

    toggleDependentInspected(ada, corr, depA, rev1);
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });

    clearCorrectionProgress(ada, corr);
    expect(readInspected(ada, corr)).toEqual({});
  });
});
