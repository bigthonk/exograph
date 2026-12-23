import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  EMPTY,
  MAX_PINS,
  MAX_PROJECTS,
  MAX_SEEN,
  STORAGE_KEY,
  forgetMemory,
  parseMemory,
  rememberOpened,
  rememberUnfinished,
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
      visited: null,
      next: { day: '2026-03-11', previous: null, since: '2026-03-10' },
    });
  });

  it('starts on the day of the last visit, that day included', () => {
    const visit = { day: '2026-03-09', previous: '2026-03-02', since: '2026-03-02' };
    expect(visitWindow(visit, '2026-03-11')).toEqual({
      since: '2026-03-09',
      basis: 'last-visit',
      visited: '2026-03-09',
      next: { day: '2026-03-11', previous: '2026-03-09', since: '2026-03-09' },
    });
  });

  it('keeps the same window when opened again the same day', () => {
    const first = visitWindow({ day: '2026-03-09', previous: null, since: null }, '2026-03-11');
    const again = visitWindow(first.next, '2026-03-11');
    expect(again).toEqual({ ...first, next: first.next });
    // A first visit, opened again: still from yesterday.
    const fresh = visitWindow(visitWindow(undefined, '2026-03-11').next, '2026-03-11');
    expect(fresh).toMatchObject({ since: '2026-03-10', basis: 'yesterday', visited: null });
    // What an earlier version stored, without the window's start.
    const old = visitWindow(
      { day: '2026-03-11', previous: '2026-03-09', since: null },
      '2026-03-11',
    );
    expect(old).toMatchObject({ since: '2026-03-09', basis: 'last-visit' });
  });

  it('does not start in the future when the clock went back', () => {
    const visit = { day: '2026-03-15', previous: '2026-03-14', since: '2026-03-14' };
    expect(visitWindow(visit, '2026-03-11')).toMatchObject({
      since: '2026-03-10',
      basis: 'yesterday',
    });
  });

  it('starts a day earlier where the server’s day may be behind', () => {
    // Berlin, 08:30 on the 11th; the server, on the Pacific coast, is still on the 10th and
    // goes on stamping lines with it. A visit remembered as the 11th must not hide them.
    const visit = { day: '2026-03-11', previous: '2026-03-09', since: '2026-03-08' };
    const next = visitWindow(visit, '2026-03-13', { margin: 1 });
    expect(next).toMatchObject({ since: '2026-03-10', basis: 'last-visit', visited: '2026-03-11' });
    // Opened again on the 13th: the window it had, not a day earlier each time.
    expect(visitWindow(next.next, '2026-03-13', { margin: 1 })).toMatchObject({
      since: '2026-03-10',
      basis: 'last-visit',
      visited: '2026-03-11',
    });
    // With no visit to start before, yesterday covers the server's today.
    expect(visitWindow(undefined, '2026-03-13', { margin: 1 }).since).toBe('2026-03-12');
  });

  it('never starts after a briefing that could not be read whole', () => {
    // Monday the 9th: no visit, and the reading was short. Thursday the 12th: the window
    // still starts where Monday's did, and does not fall back to Wednesday.
    const thursday = visitWindow(undefined, '2026-03-12', { unfinished: '2026-03-08' });
    expect(thursday).toEqual({
      since: '2026-03-08',
      basis: 'unfinished',
      visited: null,
      next: { day: '2026-03-12', previous: null, since: '2026-03-08' },
    });
    // Read whole on Thursday, and opened again: the same window, for the same reason.
    expect(visitWindow(thursday.next, '2026-03-12')).toMatchObject({
      since: '2026-03-08',
      basis: 'unfinished',
    });
    // With a visit remembered, the earlier of the two starts.
    const visit = { day: '2026-03-10', previous: null, since: '2026-03-09' };
    expect(visitWindow(visit, '2026-03-12', { unfinished: '2026-03-08' }).since).toBe('2026-03-08');
    expect(visitWindow(visit, '2026-03-12', { unfinished: '2026-03-11' })).toMatchObject({
      since: '2026-03-10',
      basis: 'last-visit',
    });
  });

  it('remembers where an unfinished briefing started until one is read whole', () => {
    let memory = rememberUnfinished(EMPTY, PROJECT, '2026-03-08');
    expect(memory.unfinished).toEqual({ [scopeKey(PROJECT)]: '2026-03-08' });
    // A later start does not move it; an earlier one does.
    expect(rememberUnfinished(memory, PROJECT, '2026-03-10')).toBe(memory);
    expect(rememberUnfinished(memory, PROJECT, '2026-03-08')).toBe(memory);
    memory = rememberUnfinished(memory, PROJECT, '2026-03-05');
    expect(memory.unfinished[scopeKey(PROJECT)]).toBe('2026-03-05');
    // Another project keeps its own.
    memory = rememberUnfinished(memory, { vault: 'team/harbor', folder: null }, '2026-03-07');
    const next = { day: '2026-03-12', previous: null, since: '2026-03-05' };
    memory = rememberVisit(memory, PROJECT, next);
    expect(memory.unfinished).toEqual({
      [scopeKey({ vault: 'team/harbor', folder: null })]: '2026-03-07',
    });
    expect(memory.visits[scopeKey(PROJECT)]).toEqual(next);
  });
});

describe('what the browser keeps', () => {
  it('holds references and days, and no text', () => {
    updateMemory(ALICE, (m) => rememberScope(m, PROJECT));
    updateMemory(ALICE, (m) =>
      rememberVisit(m, PROJECT, { day: '2026-03-11', previous: null, since: '2026-03-10' }),
    );
    updateMemory(ALICE, (m) =>
      rememberUnfinished(m, { vault: 'team/harbor', folder: 'ops' }, '2026-03-08'),
    );
    updateMemory(ALICE, (m) => togglePin(m, PROJECT.vault, REF));
    updateMemory(ALICE, (m) => toggleSeen(m, PROJECT.vault, 'change:current', REF));
    updateMemory(ALICE, (m) => rememberOpened(m, PROJECT.vault, 'change', REF));
    expect(stored()).toEqual({
      v: 1,
      callers: {
        [ALICE]: {
          last: PROJECT,
          visits: {
            [scopeKey(PROJECT)]: { day: '2026-03-11', previous: null, since: '2026-03-10' },
          },
          unfinished: { [scopeKey({ vault: 'team/harbor', folder: 'ops' })]: '2026-03-08' },
          vaults: {
            'team/harbor': {
              pins: [REF],
              seen: [seenKey('change:current', REF)],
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
    // Seen in one group is not seen in another: the same line can wait in two. And a
    // change seen before it took effect is not seen once it has.
    expect(vaultMemory(seen, 'v').seen).not.toContain(seenKey('change:current', REF));
    expect(seenKey('change:scheduled', REF)).not.toBe(seenKey('change:current', REF));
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
      memory = toggleSeen(memory, 'v', 'change:current', { note: 'n.md', line: `l${String(i)}` });
    }
    expect(vaultMemory(memory, 'v').seen).toHaveLength(MAX_SEEN);
  });

  it('keeps a visit and an unfinished window for the latest projects only', () => {
    let memory = EMPTY;
    for (let i = 0; i <= MAX_PROJECTS; i += 1) {
      const scope = { vault: 'v', folder: `f${String(i)}` };
      memory = rememberVisit(memory, scope, { day: '2026-03-11', previous: null, since: null });
      memory = rememberUnfinished(memory, { vault: 'w', folder: `f${String(i)}` }, '2026-03-08');
    }
    expect(Object.keys(memory.visits)).toHaveLength(MAX_PROJECTS);
    expect(memory.visits[scopeKey({ vault: 'v', folder: 'f0' })]).toBeUndefined();
    expect(memory.visits[scopeKey({ vault: 'v', folder: 'f1' })]).toBeDefined();
    expect(Object.keys(memory.unfinished)).toHaveLength(MAX_PROJECTS);
    expect(memory.unfinished[scopeKey({ vault: 'w', folder: 'f0' })]).toBeUndefined();
  });

  it('changes nothing when told what it already holds', () => {
    const memory = rememberScope(EMPTY, PROJECT);
    expect(rememberScope(memory, { ...PROJECT })).toBe(memory);
    const visit = { day: '2026-03-11', previous: null, since: '2026-03-10' };
    const visited = rememberVisit(memory, PROJECT, visit);
    expect(rememberVisit(visited, PROJECT, { ...visit })).toBe(visited);
    const opened = rememberOpened(visited, 'v', 'change', REF);
    expect(rememberOpened(opened, 'v', 'change', { ...REF })).toBe(opened);
  });

  it('forgets one identity and leaves the other', () => {
    updateMemory(ALICE, (m) => togglePin(m, PROJECT.vault, REF));
    updateMemory('person:bob', (m) => rememberScope(m, PROJECT));
    forgetMemory(ALICE);
    expect(stored()).toEqual({
      v: 1,
      callers: { 'person:bob': { last: PROJECT, visits: {}, unfinished: {}, vaults: {} } },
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
        visits: {
          a: { day: '2026-02-30' },
          b: { day: '2026-03-01', previous: 'soon', since: '2026-02-27' },
        },
        unfinished: { a: '2026-03-01', b: 'last week', c: 5 },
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
      visits: { b: { day: '2026-03-01', previous: null, since: '2026-02-27' } },
      unfinished: { a: '2026-03-01' },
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
