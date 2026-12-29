import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ALICE, WRITER } from '../compose/testing';
import {
  callerKey,
  clearCorrectionProgress,
  correctionKey,
  dependentStatus,
  dependentStorageKey,
  isValidDependentKey,
  MAX_CALLERS,
  MAX_CORRECTIONS,
  MAX_DEPENDENTS,
  MAX_STORAGE_BYTES,
  readInspected,
  resetImpactProgress,
  setDependentInspected,
  STORAGE_PREFIX,
  summarizeProgress,
  toggleDependentInspected,
  useImpactProgress,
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

const independentEncoder = new TextEncoder();

function allProgressKeys(): string[] {
  const keys: string[] = [];
  for (let i = 0; i < window.localStorage.length; i++) {
    const key = window.localStorage.key(i);
    if (key?.startsWith(STORAGE_PREFIX)) keys.push(key);
  }
  return keys;
}

/** Measures UTF-8 bytes independently of production helpers. */
function independentStoredUtf8Bytes(): number {
  return allProgressKeys().reduce((sum, key) => {
    const value = window.localStorage.getItem(key) ?? '';
    return (
      sum + independentEncoder.encode(key).byteLength + independentEncoder.encode(value).byteLength
    );
  }, 0);
}

afterEach(() => {
  vi.restoreAllMocks();
  resetImpactProgress();
});

describe('impactProgress', () => {
  it('warns when an individual check cannot fit and leaves it unresolved', () => {
    const { result } = renderHook(() => useImpactProgress(WRITER, scopeOrg));
    const oversized = JSON.stringify(['x'.repeat(MAX_STORAGE_BYTES), null]);
    act(() => result.current.setInspected(oversized, rev1, true));
    expect(result.current.kept).toBe(false);
    expect(result.current.inspected).toEqual({});
    expect(allProgressKeys()).toHaveLength(0);
    act(() => result.current.setInspected(depA, rev1, true));
    expect(result.current.kept).toBe(true);
  });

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

  it('stores each (caller, correction, dependent) under an independent key so concurrent writes never collide', () => {
    const corr1 = correctionKey(scopeOrg);
    const corr2 = correctionKey(scopeReplacement);

    // Two tabs for the same caller & same correction write independent keys with no shared RMW.
    setDependentInspected(ada, corr1, depA, rev1, true);
    setDependentInspected(ada, corr1, depB, rev1, true);
    setDependentInspected(ada, corr2, depA, rev1, true);
    setDependentInspected(alice, corr1, depB, rev1, true);

    expect(dependentStorageKey(ada, corr1, depA)).not.toBe(dependentStorageKey(ada, corr1, depB));
    expect(dependentStorageKey(ada, corr1, depB)).not.toBe(dependentStorageKey(alice, corr1, depB));
    expect(allProgressKeys()).toHaveLength(4);

    clearCorrectionProgress(ada, corr1);

    expect(readInspected(ada, corr1)).toEqual({});
    expect(readInspected(ada, corr2)).toEqual({ [depA]: rev1 });
    expect(readInspected(alice, corr1)).toEqual({ [depB]: rev1 });
  });

  it('summarizes loaded, reopened and outside-loaded saved checks accurately', () => {
    const corr = correctionKey(scopeOrg);
    setDependentInspected(ada, corr, depA, rev1, true);
    setDependentInspected(ada, corr, depB, rev1, true);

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
    const key = dependentStorageKey(ada, corr, depA);
    window.localStorage.setItem(key, '{not json');
    expect(readInspected(ada, corr)).toEqual({});
    setDependentInspected(ada, corr, depB, rev1, true);
    expect(window.localStorage.getItem(key)).toBeNull();
    setDependentInspected(ada, corr, depB, rev1, false);

    const badLineIdKey = JSON.stringify(['seats.md', 'Set out 80 chairs']);
    const badSpanKey = JSON.stringify(['seats.md', [0, -1]]);
    expect(isValidDependentKey(depA)).toBe(true);
    expect(isValidDependentKey(JSON.stringify(['plan.md', [7, 7]]))).toBe(true);
    expect(isValidDependentKey(JSON.stringify(['plan.md', null]))).toBe(true);
    expect(isValidDependentKey(badLineIdKey)).toBe(false);
    expect(isValidDependentKey(badSpanKey)).toBe(false);
    expect(isValidDependentKey(JSON.stringify(['seats.md', 111111111111]))).toBe(false);

    // Writing invalid identifiers or revisions is ignored.
    setDependentInspected(ada, corr, badLineIdKey, rev1, true);
    setDependentInspected(ada, corr, depA, 'Set out 80 chairs', true);
    expect(readInspected(ada, corr)).toEqual({});
    expect(dependentStatus({ [depA]: 'Set out 80 chairs' }, depA, 'Set out 80 chairs')).toBe(
      'pending',
    );

    window.localStorage.setItem(key, JSON.stringify({ v: 1, t: 1, r: 'Set out 80 chairs' }));
    expect(readInspected(ada, corr)).toEqual({});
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
    clearCorrectionProgress(ada, corr, { [depB]: rev1, [depC]: rev1 });
    failReads = false;
    // Another mutation flushes the pending removals cleanly.
    setDependentInspected(ada, corr, depA, rev1, true);
    resetImpactProgress();
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
  });

  it('preserves newer revisions from another tab when a clear fails and storage later recovers', () => {
    const corr = correctionKey(scopeOrg);
    setDependentInspected(ada, corr, depA, rev1, true);

    let failWrites = true;
    const origSetItem = Storage.prototype.setItem.bind(window.localStorage);
    const origRemoveItem = Storage.prototype.removeItem.bind(window.localStorage);
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation((k: string, value: string) => {
      if (failWrites) throw new DOMException('quota exceeded', 'QuotaExceededError');
      origSetItem(k, value);
    });
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation((k: string) => {
      if (failWrites) throw new DOMException('quota exceeded', 'QuotaExceededError');
      origRemoveItem(k);
    });

    // Tab 1 clears depA@rev1 while storage writes fail.
    clearCorrectionProgress(ada, corr, { [depA]: rev1 });
    expect(readInspected(ada, corr)).toEqual({});

    // Tab 2 inspects depA at a newer revision rev2 (and depB at rev1) after storage recovers.
    failWrites = false;
    origSetItem(
      dependentStorageKey(ada, corr, depA),
      JSON.stringify({ v: 1, t: Date.now(), r: rev2 }),
    );
    origSetItem(
      dependentStorageKey(ada, corr, depB),
      JSON.stringify({ v: 1, t: Date.now(), r: rev1 }),
    );

    // Tab 1 marks depC: Tab 2's newer depA@rev2 and depB@rev1 are both preserved.
    setDependentInspected(ada, corr, depC, rev1, true);
    expect(readInspected(ada, corr)).toEqual({ [depA]: rev2, [depB]: rev1, [depC]: rev1 });
  });

  it('does not resurrect cleared inspections when saturated persistent storage encounters a failed clear and a new mark', () => {
    const corr = correctionKey(scopeOrg);
    const persisted: Record<string, string> = {};
    for (let i = 0; i < MAX_DEPENDENTS; i++) {
      const id = i.toString(16).padStart(12, '0');
      const dep = JSON.stringify([`dep-${String(i)}.md`, id]);
      setDependentInspected(ada, corr, dep, rev1, true);
      persisted[dep] = rev1;
    }
    expect(Object.keys(readInspected(ada, corr))).toHaveLength(MAX_DEPENDENTS);

    // Block storage writes while reads stay available.
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('quota exceeded', 'QuotaExceededError');
    });
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new DOMException('quota exceeded', 'QuotaExceededError');
    });

    // Clear all 250 persisted inspections, then mark 1 unseen dependent.
    clearCorrectionProgress(ada, corr, persisted);
    expect(readInspected(ada, corr)).toEqual({});

    const unseen = JSON.stringify(['dep-new.md', 'ffffffffffff']);
    setDependentInspected(ada, corr, unseen, rev1, true);
    expect(readInspected(ada, corr)).toEqual({ [unseen]: rev1 });
  });

  it('clears a mixture of saved and page-only checks even if reads fail during clear', () => {
    const corr = correctionKey(scopeOrg);
    for (let i = 0; i < MAX_DEPENDENTS; i++) {
      const dep = JSON.stringify([`saved-${String(i)}.md`, null]);
      window.localStorage.setItem(
        dependentStorageKey(ada, corr, dep),
        JSON.stringify({ v: 1, t: Date.now(), r: rev1 }),
      );
    }
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('quota exceeded', 'QuotaExceededError');
    });
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    for (let i = 0; i < 10; i++) {
      setDependentInspected(
        ada,
        corr,
        JSON.stringify([`temporary-${String(i)}.md`, null]),
        rev1,
        true,
      );
    }
    const visible = readInspected(ada, corr);
    expect(Object.keys(visible)).toHaveLength(MAX_DEPENDENTS + 10);
    const get = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    clearCorrectionProgress(ada, corr, visible);
    get.mockRestore();
    expect(readInspected(ada, corr)).toEqual({});
    vi.restoreAllMocks();
    setDependentInspected(ada, corr, depC, rev2, true);
    resetImpactProgress();
    expect(readInspected(ada, corr)).toEqual({ [depC]: rev2 });
  });

  it('unmarks a temporary check that also exists on disk once storage recovers', () => {
    const corr = correctionKey(scopeOrg);
    setDependentInspected(ada, corr, depA, rev1, true);
    const blocked = vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    expect(readInspected(ada, corr)).toEqual({});
    setDependentInspected(ada, corr, depA, rev1, true);
    blocked.mockRestore();
    setDependentInspected(ada, corr, depA, rev1, false);
    resetImpactProgress();
    expect(readInspected(ada, corr)).toEqual({});
  });

  /** Blocks every read and write of browser storage until the returned function is called. */
  function blockStorage(): () => void {
    const spies = (['getItem', 'setItem', 'removeItem'] as const).map((method) =>
      vi.spyOn(Storage.prototype, method).mockImplementation(() => {
        throw new DOMException('blocked', 'SecurityError');
      }),
    );
    return () => {
      for (const spy of spies) spy.mockRestore();
    };
  }

  /** Refuses any access to browser storage, also to a count of its keys, until the returned function is called. */
  function refuseStorage(): () => void {
    const spy = vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });
    return () => {
      spy.mockRestore();
    };
  }

  /** Each action answers whether the removal was taken. */
  const undo = {
    unmark: (corr: string, dep: string, revision: string) =>
      setDependentInspected(ada, corr, dep, revision, false),
    clear: (corr: string, dep: string, revision: string) =>
      clearCorrectionProgress(ada, corr, { [dep]: revision }),
  };

  /**
   * A second page saves a check and is closed: the record is in storage, and this page
   * gets the storage event unless `announced` is false. Answers the stored value.
   */
  function saveOnAnotherPage(corr: string, dep: string, t: number, announced = true): string {
    const key = dependentStorageKey(ada, corr, dep);
    const newValue = JSON.stringify({ v: 1, t, r: rev1 });
    window.localStorage.setItem(key, newValue);
    if (announced) announce(key, newValue);
    return newValue;
  }

  function announce(key: string | null, newValue: string | null = null) {
    window.dispatchEvent(
      new StorageEvent('storage', { key, newValue, storageArea: window.localStorage }),
    );
  }

  /** The time of the saved check of a dependent. */
  function savedTime(corr: string, dep: string): number {
    const raw = window.localStorage.getItem(dependentStorageKey(ada, corr, dep));
    return (JSON.parse(raw ?? '{}') as { t: number }).t;
  }

  /** A and B are inspected, on this page and after a restart, and both are saved. */
  function expectBothKept(corr: string) {
    const both = { [depA]: rev1, [depB]: rev1 };
    expect(readInspected(ada, corr)).toEqual(both);
    resetImpactProgress();
    expect(readInspected(ada, corr)).toEqual(both);
    expect(allProgressKeys().sort()).toEqual(
      [dependentStorageKey(ada, corr, depA), dependentStorageKey(ada, corr, depB)].sort(),
    );
  }

  describe.each(['unmark', 'clear'] as const)(
    '%s of a temporary check while storage is blocked, on a page that read the saved checks before',
    (action) => {
      it('also removes the saved check of the same revision after recovery, the next edit and a restart', () => {
        const corr = correctionKey(scopeOrg);
        setDependentInspected(ada, corr, depA, rev1, true);
        resetImpactProgress();
        // Reopened: the page reads the saved check.
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });

        // Reads and writes are blocked: the saved check is invisible, so A is marked again.
        const restore = blockStorage();
        expect(readInspected(ada, corr)).toEqual({});
        setDependentInspected(ada, corr, depA, rev1, true);
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
        expect(undo[action](corr, depA, rev1)).toBe(true);
        expect(readInspected(ada, corr)).toEqual({});

        // Recovery: the saved copy of the same revision must not come back.
        restore();
        expect(readInspected(ada, corr)).toEqual({});
        // The next edit.
        setDependentInspected(ada, corr, depB, rev1, true);
        expect(readInspected(ada, corr)).toEqual({ [depB]: rev1 });
        // Restart.
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ [depB]: rev1 });
        expect(allProgressKeys()).toEqual([dependentStorageKey(ada, corr, depB)]);
      });

      it('keeps a newer revision saved by another tab and the checks of other corrections and callers', () => {
        const corr = correctionKey(scopeOrg);
        const other = correctionKey(scopeReplacement);
        setDependentInspected(ada, corr, depA, rev1, true);
        setDependentInspected(ada, other, depA, rev1, true);
        setDependentInspected(alice, corr, depA, rev1, true);
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });

        const restore = blockStorage();
        setDependentInspected(ada, corr, depA, rev1, true);
        expect(undo[action](corr, depA, rev1)).toBe(true);
        restore();

        // Another tab inspects A at a newer revision before this page edits again.
        window.localStorage.setItem(
          dependentStorageKey(ada, corr, depA),
          JSON.stringify({ v: 1, t: Date.now(), r: rev2 }),
        );
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev2 });
        setDependentInspected(ada, corr, depB, rev1, true);
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev2, [depB]: rev1 });
        expect(readInspected(ada, other)).toEqual({ [depA]: rev1 });
        expect(readInspected(alice, corr)).toEqual({ [depA]: rev1 });
      });

      it('lets a mark of the same revision that is saved afterwards stand', () => {
        const corr = correctionKey(scopeOrg);
        setDependentInspected(ada, corr, depA, rev1, true);
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });

        const restore = blockStorage();
        setDependentInspected(ada, corr, depA, rev1, true);
        expect(undo[action](corr, depA, rev1)).toBe(true);
        restore();

        // Writes recover before reads do, and A is marked again: this one is saved.
        const reads = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
          throw new DOMException('blocked', 'SecurityError');
        });
        expect(setDependentInspected(ada, corr, depA, rev1, true)).toBe(true);
        reads.mockRestore();
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
        setDependentInspected(ada, corr, depB, rev1, true);
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1, [depB]: rev1 });
      });

      it('removes the 250 checks it had read, and keeps ten that another tab saved unseen', () => {
        const corr = correctionKey(scopeOrg);
        const dep = (kind: string, i: number) => JSON.stringify([`${kind}-${String(i)}.md`, null]);
        const seed = (name: string) => {
          window.localStorage.setItem(
            dependentStorageKey(ada, corr, name),
            JSON.stringify({ v: 1, t: Date.now(), r: rev1 }),
          );
        };
        for (let i = 0; i < MAX_DEPENDENTS; i++) seed(dep('saved', i));
        const known = readInspected(ada, corr);
        expect(Object.keys(known)).toHaveLength(MAX_DEPENDENTS);

        // The clear of the saved checks fails.
        let restore = blockStorage();
        expect(clearCorrectionProgress(ada, corr, known)).toBe(true);
        restore();
        // Another tab saves ten more checks. Here they are marked and undone unseen.
        const unseen: Record<string, string> = {};
        for (let i = 0; i < 10; i++) {
          seed(dep('overlap', i));
          unseen[dep('overlap', i)] = rev1;
        }
        restore = blockStorage();
        for (let i = 0; i < 10; i++) {
          setDependentInspected(ada, corr, dep('overlap', i), rev1, true);
          expect(undo[action](corr, dep('overlap', i), rev1)).toBe(true);
        }
        restore();
        // The ten are not this page's to remove, and they displaced no waiting removal.
        expect(readInspected(ada, corr)).toEqual(unseen);
        setDependentInspected(ada, corr, depC, rev2, true);
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ ...unseen, [depC]: rev2 });
      });

      it('bounds the retries kept to the newest of one correction', () => {
        const corr = correctionKey(scopeOrg);
        const total = MAX_DEPENDENTS + 10;
        const dep = (i: number) => JSON.stringify([`dep-${String(i)}.md`, null]);
        for (let i = 0; i < total; i++) {
          window.localStorage.setItem(
            dependentStorageKey(ada, corr, dep(i)),
            JSON.stringify({ v: 1, t: Date.now(), r: rev1 }),
          );
        }
        expect(Object.keys(readInspected(ada, corr))).toHaveLength(total);
        const restore = blockStorage();
        for (let i = 0; i < total; i++) {
          setDependentInspected(ada, corr, dep(i), rev1, true);
          expect(undo[action](corr, dep(i), rev1)).toBe(true);
        }
        restore();
        setDependentInspected(ada, corr, depC, rev2, true);
        resetImpactProgress();
        // Only the ten oldest retries were dropped: those checks stay saved and visible.
        const left = Object.keys(readInspected(ada, corr)).filter((key) => key !== depC);
        expect(left.sort()).toEqual(Array.from({ length: 10 }, (_, i) => dep(i)).sort());
      });
    },
  );

  describe.each(['unmark', 'clear'] as const)(
    '%s on a page that has not read the saved checks',
    (action) => {
      it.each(['empty storage', 'a saved check'])(
        'removes nothing, keeps nothing for later and leaves the mark, starting with %s',
        (start) => {
          const corr = correctionKey(scopeOrg);
          if (start === 'a saved check') setDependentInspected(ada, corr, depA, rev1, true);
          const before = window.localStorage.getItem(dependentStorageKey(ada, corr, depA));
          resetImpactProgress();

          // Opened while storage cannot be read. A is marked for this page only.
          const restore = refuseStorage();
          expect(readInspected(ada, corr)).toEqual({});
          setDependentInspected(ada, corr, depA, rev1, true);
          expect(undo[action](corr, depA, rev1)).toBe(false);
          expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });

          // Recovery, the next edit and a restart: what was saved is untouched.
          restore();
          expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
          setDependentInspected(ada, corr, depB, rev1, true);
          expect(readInspected(ada, corr)).toEqual({ [depA]: rev1, [depB]: rev1 });
          expect(window.localStorage.getItem(dependentStorageKey(ada, corr, depA))).toBe(before);
          resetImpactProgress();
          expect(readInspected(ada, corr)).toEqual(
            before === null ? { [depB]: rev1 } : { [depA]: rev1, [depB]: rev1 },
          );
        },
      );

      it('removes the check when asked again once the saved checks can be read', () => {
        const corr = correctionKey(scopeOrg);
        setDependentInspected(ada, corr, depA, rev1, true);
        resetImpactProgress();
        const restore = refuseStorage();
        setDependentInspected(ada, corr, depA, rev1, true);
        expect(undo[action](corr, depA, rev1)).toBe(false);
        restore();

        expect(undo[action](corr, depA, rev1)).toBe(true);
        expect(readInspected(ada, corr)).toEqual({});
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({});
        expect(allProgressKeys()).toEqual([]);
      });

      it('does not go by what it read before its own later save, if it cannot read after it', () => {
        const corr = correctionKey(scopeOrg);
        setDependentInspected(ada, corr, depA, rev1, true);
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });

        // Reads fail and writes work: A is saved again, and the page cannot read it back.
        const reads = vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
          throw new DOMException('blocked', 'SecurityError');
        });
        expect(setDependentInspected(ada, corr, depA, rev1, true)).toBe(true);
        expect(undo[action](corr, depA, rev1)).toBe(false);
        reads.mockRestore();

        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
        setDependentInspected(ada, corr, depB, rev1, true);
        expectBothKept(corr);
      });

      it('knows only the corrections it read most recently', () => {
        const corr = (i: number) =>
          correctionKey({ ...scopeOrg, correction: i.toString(16).padStart(12, '0') });
        for (let i = 0; i <= MAX_CORRECTIONS; i++) {
          window.localStorage.setItem(
            dependentStorageKey(ada, corr(i), depA),
            JSON.stringify({ v: 1, t: Date.now(), r: rev1 }),
          );
        }
        for (let i = 0; i <= MAX_CORRECTIONS; i++) readInspected(ada, corr(i));
        const restore = blockStorage();
        expect(undo[action](corr(0), depA, rev1)).toBe(false);
        expect(undo[action](corr(1), depA, rev1)).toBe(true);
        restore();
        setDependentInspected(ada, corr(0), depB, rev1, true);
        setDependentInspected(ada, corr(1), depB, rev1, true);
        resetImpactProgress();
        expect(readInspected(ada, corr(0))).toEqual({ [depA]: rev1, [depB]: rev1 });
        expect(readInspected(ada, corr(1))).toEqual({ [depB]: rev1 });
      });
    },
  );

  // What tells this page of the later save, before its next edit.
  const tellings = [
    'no storage event and no read',
    'a storage event',
    'a read',
    'a storage event that comes after the next edit, as after a return from the back/forward cache',
  ] as const;

  describe.each(['unmark', 'clear'] as const)(
    '%s during an outage, when another page saves the check again at the same revision',
    (action) => {
      describe.each(['empty storage', 'a saved check'])('starting with %s', (start) => {
        describe.each(['that read the saved checks before the outage', 'opened during the outage'])(
          'on a page %s',
          (page) => {
            it.each(tellings)(
              'keeps the later save through the next edit and a restart: %s',
              (told) => {
                const corr = correctionKey(scopeOrg);
                const key = dependentStorageKey(ada, corr, depA);
                const known = page === 'that read the saved checks before the outage';
                if (start === 'a saved check') setDependentInspected(ada, corr, depA, rev1, true);
                const first = start === 'a saved check' ? savedTime(corr, depA) : Date.now();
                resetImpactProgress();
                if (known)
                  expect(readInspected(ada, corr)).toEqual(
                    start === 'a saved check' ? { [depA]: rev1 } : {},
                  );

                // With storage out of reach, A is marked and the mark is undone.
                const restore = refuseStorage();
                setDependentInspected(ada, corr, depA, rev1, true);
                expect(undo[action](corr, depA, rev1)).toBe(known);
                expect(readInspected(ada, corr)).toEqual(known ? {} : { [depA]: rev1 });
                restore();

                // A second page saves A at the same revision and is closed.
                const later = saveOnAnotherPage(corr, depA, first + 1, told === 'a storage event');
                if (told === 'a read') expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
                // The next edit on this page.
                setDependentInspected(ada, corr, depB, rev1, true);
                if (told === tellings[3]) announce(key, later);
                expect(window.localStorage.getItem(key)).toBe(later);
                expectBothKept(corr);
                expect(window.localStorage.getItem(key)).toBe(later);
              },
            );
          },
        );
      });

      it('keeps the check a second page saves after it emptied storage', () => {
        const corr = correctionKey(scopeOrg);
        setDependentInspected(ada, corr, depA, rev1, true);
        const first = savedTime(corr, depA);
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
        const restore = blockStorage();
        setDependentInspected(ada, corr, depA, rev1, true);
        expect(undo[action](corr, depA, rev1)).toBe(true);
        restore();

        // Only the event of the emptying arrives here.
        window.localStorage.clear();
        announce(null);
        saveOnAnotherPage(corr, depA, first + 1, false);
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
        setDependentInspected(ada, corr, depB, rev1, true);
        expectBothKept(corr);
      });

      it('still removes the saved check when another page writes other keys', () => {
        const corr = correctionKey(scopeOrg);
        setDependentInspected(ada, corr, depA, rev1, true);
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
        const restore = blockStorage();
        setDependentInspected(ada, corr, depA, rev1, true);
        expect(undo[action](corr, depA, rev1)).toBe(true);
        restore();

        saveOnAnotherPage(corr, depB, Date.now());
        window.localStorage.setItem('theme', 'dark');
        announce('theme');
        expect(readInspected(ada, corr)).toEqual({ [depB]: rev1 });
        setDependentInspected(ada, corr, depC, rev1, true);
        resetImpactProgress();
        expect(readInspected(ada, corr)).toEqual({ [depB]: rev1, [depC]: rev1 });
      });

      it('keeps a later save of a check it could read, without a storage event', () => {
        const corr = correctionKey(scopeOrg);
        setDependentInspected(ada, corr, depA, rev1, true);
        const first = savedTime(corr, depA);

        // Reads work and writes fail: the removal is for the record that is saved now.
        const writes = (['setItem', 'removeItem'] as const).map((method) =>
          vi.spyOn(Storage.prototype, method).mockImplementation(() => {
            throw new DOMException('quota exceeded', 'QuotaExceededError');
          }),
        );
        expect(undo[action](corr, depA, rev1)).toBe(true);
        for (const spy of writes) spy.mockRestore();

        // Storage is not read here between the removal and the later save.
        saveOnAnotherPage(corr, depA, first + 1, false);
        expect(readInspected(ada, corr)).toEqual({ [depA]: rev1 });
        setDependentInspected(ada, corr, depB, rev1, true);
        expectBothKept(corr);
      });
    },
  );

  it('bounds persistent storage across dependents, corrections, callers, clock rollbacks and UTF-8 bytes', () => {
    const corr = correctionKey(scopeOrg);
    for (let i = 0; i < MAX_DEPENDENTS + 10; i++) {
      const id = i.toString(16).padStart(12, '0');
      setDependentInspected(ada, corr, JSON.stringify([`dep-${String(i)}.md`, id]), rev1, true);
    }
    const savedDeps = Object.keys(readInspected(ada, corr));
    expect(savedDeps).toHaveLength(MAX_DEPENDENTS);
    expect(savedDeps).not.toContain(JSON.stringify(['dep-0.md', '000000000000']));

    // Simulate 100 corrections, then roll the system clock backward before saving correction 101.
    const nowSpy = vi.spyOn(Date, 'now').mockReturnValue(2_000_000);
    for (let i = 0; i < MAX_CORRECTIONS; i++) {
      nowSpy.mockReturnValue(2_000_000 + i * 1000);
      const c = correctionKey({ ...scopeOrg, correction: i.toString(16).padStart(12, '0') });
      setDependentInspected(ada, c, depA, rev1, true);
    }
    // Roll back wall clock earlier than existing entries and save a 101st correction.
    resetImpactProgress();
    nowSpy.mockReturnValue(1_000_000);
    const corr101 = correctionKey({ ...scopeOrg, correction: 'abcdef000101' });
    setDependentInspected(ada, corr101, depA, rev1, true);
    const adaCorrections = new Set(
      allProgressKeys()
        .map((k) => k.slice(STORAGE_PREFIX.length).split('\n'))
        .filter(([c]) => c === ada)
        .map(([, c]) => c),
    );
    expect(adaCorrections.size).toBe(MAX_CORRECTIONS);
    expect(adaCorrections.has(correctionKey({ ...scopeOrg, correction: '000000000000' }))).toBe(
      false,
    );
    expect(readInspected(ada, corr101)).toEqual({ [depA]: rev1 });

    // Caller cap also holds across clock rollback.
    for (let i = 0; i < MAX_CALLERS + 5; i++) {
      if (i === MAX_CALLERS) resetImpactProgress();
      nowSpy.mockReturnValue(i >= MAX_CALLERS ? 500_000 : 3_000_000 + i * 1000);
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
    const distinctCallers = new Set(
      allProgressKeys().map((k) => k.slice(STORAGE_PREFIX.length).split('\n')[0]),
    );
    expect(distinctCallers.size).toBe(MAX_CALLERS);
    expect([...distinctCallers].some((key) => key?.includes('person:user-0"'))).toBe(false);

    // Multibyte CJK note paths stay within MAX_STORAGE_BYTES measured independently in UTF-8.
    nowSpy.mockRestore();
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
    expect(independentStoredUtf8Bytes()).toBeLessThanOrEqual(MAX_STORAGE_BYTES);
  });

  it('bounds in-page fallback memory across dependents, corrections, callers and multibyte UTF-8 bytes under sustained storage failure', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    });

    const corr = correctionKey(scopeOrg);
    // 1. Dependent cap in fallback mode.
    for (let i = 0; i < MAX_DEPENDENTS + 10; i++) {
      const id = i.toString(16).padStart(12, '0');
      setDependentInspected(ada, corr, JSON.stringify([`fb-dep-${String(i)}.md`, id]), rev1, true);
    }
    expect(Object.keys(readInspected(ada, corr))).toHaveLength(MAX_DEPENDENTS);

    // 2. Correction cap in fallback mode.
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

    // 3. Caller cap in fallback mode.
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

    // 4. Multibyte UTF-8 byte cap in fallback mode.
    const cjkPath = '決'.repeat(900);
    let keptFallback = 0;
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
    for (let i = 0; i < 150; i++) {
      const id = i.toString(16).padStart(12, '0');
      const items = readInspected(ada, correctionKey({ ...scopeOrg, correction: id }));
      keptFallback += Object.keys(items).length;
    }
    // Each CJK entry is > 2,700 UTF-8 bytes, so well under 150 entries can fit in 256 KiB.
    expect(keptFallback).toBeGreaterThan(0);
    expect(keptFallback).toBeLessThan(100);
  });
});
