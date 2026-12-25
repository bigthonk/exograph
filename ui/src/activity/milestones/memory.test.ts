import { afterEach, describe, expect, it, vi } from 'vitest';

import { HARBOR, OPTIONS, SESSION } from './fixture';
import {
  EMPTY,
  forgetMilestones,
  isNew,
  readMemory,
  resetMemory,
  STORAGE_KEY,
  updateMemory,
  viewerKey,
  withShown,
} from './memory';
import { milestonesOf } from './milestones';
import type { Milestone } from './types';

const { scope } = HARBOR;
const ALICE = viewerKey(SESSION);

function years(level: number, day = '2026-01-01'): Milestone {
  const like = milestonesOf(HARBOR, OPTIONS).milestones.find((m) => m.kind === 'years');
  if (!like) throw new Error('the fixture has no years');
  return { ...like, id: `years:${String(level)}`, level, day };
}

afterEach(() => {
  vi.restoreAllMocks();
  resetMemory();
});

describe('what was shown', () => {
  it('is kept by kind and level: a new date is not news, and neither is a lower level', () => {
    const memory = withShown(EMPTY, scope, years(3));
    expect(isNew(memory, scope, years(3, '2025-12-31'))).toBe(false);
    expect(isNew(memory, scope, years(2))).toBe(false);
    expect(isNew(memory, scope, years(4))).toBe(true);
    expect(withShown(memory, scope, years(2))).toBe(memory);
  });

  it('is kept for each scope and each viewer', () => {
    updateMemory(ALICE, (m) => withShown(m, scope, years(3)));
    expect(isNew(readMemory(ALICE), { ...scope, folder: 'decisions' }, years(3))).toBe(true);
    const agent = viewerKey({
      ...SESSION,
      caller: { ...SESSION.caller, chain: ['person:alice', 'agent:scout'] },
    });
    for (const other of [agent, viewerKey({ ...SESSION, mode: 'hosted' })]) {
      expect(isNew(readMemory(other), scope, years(3))).toBe(true);
    }
  });

  it('is stored with no path of a note, line id or day', () => {
    for (const m of milestonesOf(HARBOR, OPTIONS).milestones) {
      updateMemory(ALICE, (memory) => withShown(memory, scope, m));
    }
    expect(JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? '')).toEqual({
      v: 1,
      viewers: {
        [ALICE]: {
          off: false,
          sizes: false,
          shown: { '["team/harbor",null]': { conflict: 0, connection: 0, handoff: 0, years: 3 } },
        },
      },
    });
  });
});

describe('the store', () => {
  it('keeps what another tab wrote meanwhile', () => {
    updateMemory(ALICE, (m) => ({ ...m, sizes: true }));
    window.localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ v: 1, viewers: { [ALICE]: { off: true }, other: { off: true } } }),
    );
    updateMemory(ALICE, (m) => withShown(m, scope, years(1)));
    expect(readMemory(ALICE)).toMatchObject({
      off: true,
      shown: { '["team/harbor",null]': { years: 1 } },
    });
    expect(readMemory('other').off).toBe(true);
  });

  it('forgets one viewer, and keeps nothing once nobody is left', () => {
    updateMemory(ALICE, (m) => ({ ...m, off: true }));
    updateMemory('other', (m) => ({ ...m, sizes: true }));
    forgetMilestones(ALICE);
    expect(readMemory(ALICE)).toEqual(EMPTY);
    expect(readMemory('other').sizes).toBe(true);
    forgetMilestones('other');
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it('starts from nothing when something else is there', () => {
    for (const text of ['{', '[]', '{"v":2}', JSON.stringify({ v: 1, viewers: { [ALICE]: 7 } })]) {
      window.localStorage.setItem(STORAGE_KEY, text);
      expect(readMemory(ALICE)).toEqual(EMPTY);
    }
    const odd = { off: 'yes', shown: { a: 3, b: { years: 'x', other: 1, size: 25 } } };
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ v: 1, viewers: { [ALICE]: odd } }));
    expect(readMemory(ALICE)).toEqual({
      off: false,
      sizes: false,
      shown: { a: {}, b: { size: 25 } },
    });
  });

  it('lasts as long as the page when storage refuses', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full');
    });
    updateMemory(ALICE, (m) => ({ ...m, off: true }));
    expect(readMemory(ALICE).off).toBe(true);
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
  });
});
