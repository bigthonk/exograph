import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  EMPTY,
  MAX_PINS,
  MAX_SEEN,
  STORAGE_KEY,
  forgetMemory,
  parseMemory,
  rememberOpened,
  rememberScope,
  rememberVisit,
  resetMemory,
  seenKey,
  togglePin,
  toggleSeen,
  updateMemory,
  vaultMemory,
  visitWindow,
} from './memory';
import { scopeKey } from './scope';

const ALICE = 'person:alice';
const PROJECT = { vault: 'team/harbor', folder: 'decisions' };
const REF = { note: 'decisions/harbor-refunds.md', line: 'c850201323f6' };

function stored(): unknown {
  return JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null');
}

beforeEach(() => {
  resetMemory();
});
afterEach(() => {
  resetMemory();
});

describe('the window a visit opens on', () => {
  it('starts from yesterday when no visit is remembered', () => {
    expect(visitWindow(undefined, '2026-03-11')).toEqual({
      since: '2026-03-10',
      basis: 'yesterday',
      next: { day: '2026-03-11', previous: null },
    });
  });

  it('starts on the day of the last visit, that day included', () => {
    expect(visitWindow({ day: '2026-03-09', previous: '2026-03-02' }, '2026-03-11')).toEqual({
      since: '2026-03-09',
      basis: 'last-visit',
      next: { day: '2026-03-11', previous: '2026-03-09' },
    });
  });

  it('keeps the same window when opened again the same day', () => {
    const first = visitWindow({ day: '2026-03-09', previous: null }, '2026-03-11');
    const again = visitWindow(first.next, '2026-03-11');
    expect(again.since).toBe(first.since);
    expect(again.basis).toBe('last-visit');
    expect(again.next).toEqual(first.next);
    // A first visit, opened again: still from yesterday.
    const fresh = visitWindow(visitWindow(undefined, '2026-03-11').next, '2026-03-11');
    expect(fresh).toMatchObject({ since: '2026-03-10', basis: 'yesterday' });
  });

  it('does not start in the future when the clock went back', () => {
    const window = visitWindow({ day: '2026-03-15', previous: '2026-03-14' }, '2026-03-11');
    expect(window).toMatchObject({ since: '2026-03-10', basis: 'yesterday' });
  });
});

describe('what the browser keeps', () => {
  it('holds references and days, and no text', () => {
    updateMemory(ALICE, (m) => rememberScope(m, PROJECT));
    updateMemory(ALICE, (m) => rememberVisit(m, PROJECT, { day: '2026-03-11', previous: null }));
    updateMemory(ALICE, (m) => togglePin(m, PROJECT.vault, REF));
    updateMemory(ALICE, (m) => toggleSeen(m, PROJECT.vault, 'change', REF));
    updateMemory(ALICE, (m) => rememberOpened(m, PROJECT.vault, 'change', REF));
    expect(stored()).toEqual({
      v: 1,
      callers: {
        [ALICE]: {
          last: PROJECT,
          visits: { [scopeKey(PROJECT)]: { day: '2026-03-11', previous: null } },
          vaults: {
            'team/harbor': {
              pins: [REF],
              seen: [seenKey('change', REF)],
              opened: { ...REF, group: 'change' },
            },
          },
        },
      },
    });
  });

  it('keeps one identity apart from another', () => {
    updateMemory(ALICE, (m) => togglePin(m, PROJECT.vault, REF));
    let bob = EMPTY;
    updateMemory('person:bob', (m) => {
      bob = m;
      return m;
    });
    expect(vaultMemory(bob, PROJECT.vault).pins).toEqual([]);
  });

  it('pins and unpins, marks and unmarks', () => {
    const pinned = togglePin(EMPTY, 'v', REF);
    expect(vaultMemory(pinned, 'v').pins).toEqual([REF]);
    expect(vaultMemory(togglePin(pinned, 'v', REF), 'v').pins).toEqual([]);
    const seen = toggleSeen(EMPTY, 'v', 'stale', REF);
    expect(vaultMemory(seen, 'v').seen).toEqual([seenKey('stale', REF)]);
    expect(vaultMemory(toggleSeen(seen, 'v', 'stale', REF), 'v').seen).toEqual([]);
    // Seen in one group is not seen in another: the same line can wait in two.
    expect(vaultMemory(seen, 'v').seen).not.toContain(seenKey('change', REF));
  });

  it('drops the oldest pin and seen mark past its limit', () => {
    let memory = EMPTY;
    for (let i = 0; i <= MAX_PINS; i += 1) {
      memory = togglePin(memory, 'v', { note: 'n.md', line: `l${String(i)}` });
    }
    const { pins } = vaultMemory(memory, 'v');
    expect(pins).toHaveLength(MAX_PINS);
    expect(pins[0]).toEqual({ note: 'n.md', line: 'l1' });
    for (let i = 0; i <= MAX_SEEN; i += 1) {
      memory = toggleSeen(memory, 'v', 'change', { note: 'n.md', line: `l${String(i)}` });
    }
    expect(vaultMemory(memory, 'v').seen).toHaveLength(MAX_SEEN);
  });

  it('changes nothing when told what it already holds', () => {
    const memory = rememberScope(EMPTY, PROJECT);
    expect(rememberScope(memory, { ...PROJECT })).toBe(memory);
    const visited = rememberVisit(memory, PROJECT, { day: '2026-03-11', previous: null });
    expect(rememberVisit(visited, PROJECT, { day: '2026-03-11', previous: null })).toBe(visited);
    const opened = rememberOpened(visited, 'v', 'change', REF);
    expect(rememberOpened(opened, 'v', 'change', { ...REF })).toBe(opened);
  });

  it('forgets one identity and leaves the other', () => {
    updateMemory(ALICE, (m) => togglePin(m, PROJECT.vault, REF));
    updateMemory('person:bob', (m) => rememberScope(m, PROJECT));
    forgetMemory(ALICE);
    expect(stored()).toEqual({
      v: 1,
      callers: { 'person:bob': { last: PROJECT, visits: {}, vaults: {} } },
    });
    forgetMemory('person:bob');
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it('reads anything that may be stored without failing', () => {
    expect(parseMemory(null)).toEqual(EMPTY);
    expect(parseMemory('pins')).toEqual(EMPTY);
    expect(parseMemory([1, 2])).toEqual(EMPTY);
    expect(
      parseMemory({
        last: { vault: '', folder: 3 },
        visits: { a: { day: '2026-02-30' }, b: { day: '2026-03-01', previous: 'soon' } },
        vaults: {
          v: {
            pins: [REF, { note: 'x' }, 7, { note: '', line: 'y' }],
            seen: ['k', 4],
            opened: { ...REF, group: 'elsewhere' },
          },
          w: 'nothing',
        },
      }),
    ).toEqual({
      last: null,
      visits: { b: { day: '2026-03-01', previous: null } },
      vaults: {
        v: { pins: [REF], seen: ['k'], opened: null },
        w: { pins: [], seen: [], opened: null },
      },
    });
  });

  it('starts from nothing when what is stored is not its own', () => {
    window.localStorage.setItem(STORAGE_KEY, '{"v":2,"callers":{"person:alice":{"last":{}}}}');
    resetMemory();
    let seen = EMPTY;
    updateMemory(ALICE, (m) => {
      seen = m;
      return m;
    });
    expect(seen).toEqual(EMPTY);
    window.localStorage.setItem(STORAGE_KEY, 'not json');
    resetMemory();
    updateMemory(ALICE, (m) => togglePin(m, 'v', REF));
    expect(stored()).toMatchObject({ v: 1 });
  });

  it('lasts as long as the page when the browser refuses to store', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('denied', 'SecurityError');
    });
    updateMemory(ALICE, (m) => togglePin(m, 'v', REF));
    let held = EMPTY;
    updateMemory(ALICE, (m) => {
      held = m;
      return m;
    });
    expect(vaultMemory(held, 'v').pins).toEqual([REF]);
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
  });
});
