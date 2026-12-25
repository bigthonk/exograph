import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { scopeKey } from '../scope';
import {
  REDISCOVERY_KEY,
  REST_DAYS,
  START,
  choicesOf,
  dismiss,
  dueSince,
  forgetOld,
  forgetRediscovery,
  isResting,
  isSnoozed,
  notesToRead,
  rememberShown,
  resetRediscovery,
  setExcluded,
  shownOn,
  snooze,
  stateOf,
  stands,
  takeBack,
  updateRediscovery,
  type RediscoveryState,
} from './state';
import { storedEntries } from './testing';

const V = 'team/lantern';
const SCOPE = { vault: V, folder: null };
const FOLDER = { vault: V, folder: 'decisions' };
const P = scopeKey(SCOPE);
const F = scopeKey(FOLDER);
const A = { note: 'a.md', line: 'aaaaaaaaaaaa' };
const B = { note: 'b.md', line: 'bbbbbbbbbbbb' };
const ALICE = 'person:alice';
const BOB = 'person:bob';

/** The entries of the card in storage, without what their names begin with. */
const stored = () =>
  Object.fromEntries(
    storedEntries()
      .filter(([key]) => key.startsWith(REDISCOVERY_KEY))
      .map(([key, value]): [string, unknown] => {
        // A mark that says nothing but which writing of the entry it is.
        expect(value).toMatch(/^\S+ [0-9a-z]{1,8}$/);
        return [key.slice(REDISCOVERY_KEY.length + 1), value.split(' ')[0]];
      }),
  );
const nameOf = (viewer: string, ...parts: string[]) =>
  `${JSON.stringify(viewer)}:${JSON.stringify(parts)}`;
/** Another tab writes an entry; its event has not arrived here. */
const put = (viewer: string, parts: string[], value: string) => {
  window.localStorage.setItem(`${REDISCOVERY_KEY}:${nameOf(viewer, ...parts)}`, value);
};
/** The state of a viewer as the card would read it. */
const seenBy = (viewer: string): RediscoveryState => {
  let seen = START;
  updateRediscovery(viewer, (state) => {
    seen = state;
    return state;
  });
  return seen;
};

beforeEach(() => {
  resetRediscovery();
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe('the line of a day', () => {
  it('is the first one shown, for each day and project', () => {
    let state = rememberShown(START, SCOPE, '2026-12-10', A);
    expect(rememberShown(state, SCOPE, '2026-12-10', B)).toBe(state);
    state = rememberShown(state, SCOPE, '2026-12-11', B);
    state = rememberShown(state, FOLDER, '2026-12-10', B);
    expect(shownOn(state, P, '2026-12-10')).toMatchObject(A);
    expect(shownOn(state, P, '2026-12-11')).toMatchObject(B);
    expect(shownOn(state, F, '2026-12-10')).toMatchObject(B);
    expect(shownOn(state, P, '2026-12-12')).toBeUndefined();
    expect(notesToRead(state, SCOPE, '2026-12-10')).toEqual(['a.md']);
    expect(notesToRead(state, SCOPE, '2026-12-12')).toEqual([]);
  });

  it('rests for thirty days before and after, and is then forgotten', () => {
    const state = rememberShown(START, SCOPE, '2026-12-10', A);
    expect(isResting(state, P, '2026-12-10', A)).toBe(false);
    expect(isResting(state, P, '2026-12-11', A)).toBe(true);
    expect(isResting(state, P, '2027-01-09', A)).toBe(true);
    expect(isResting(state, P, '2027-01-10', A)).toBe(false);
    // Flown west, or a clock set back: the day shown is ahead of today.
    expect(isResting(state, P, '2026-12-09', A)).toBe(true);
    expect(isResting(state, P, '2026-12-11', B)).toBe(false);
    expect(isResting(state, F, '2026-12-11', A)).toBe(false);
    const later = rememberShown(state, SCOPE, '2027-01-10', B);
    expect(later.shown[P]).toEqual([{ day: '2027-01-10', ...B }]);
    expect(REST_DAYS).toBe(30);
  });

  it('is not recorded once the card is off', () => {
    const off = { ...START, off: true };
    expect(rememberShown(off, SCOPE, '2026-12-10', A)).toBe(off);
  });
});

describe('what a person decides', () => {
  it('holds a snooze until its day, and calls it due until the line was shown again', () => {
    let state = snooze(rememberShown(START, SCOPE, '2026-12-10', A), V, A, '2026-12-17');
    expect(isSnoozed(state, V, '2026-12-16', A)).toBe(true);
    expect(dueSince(state, V, P, '2026-12-16', A)).toBeUndefined();
    expect(isSnoozed(state, V, '2026-12-17', A)).toBe(false);
    expect(dueSince(state, V, P, '2026-12-19', A)).toBe('2026-12-17');
    state = rememberShown(state, SCOPE, '2026-12-19', A);
    // Still due on that day, so that a refresh says the same; not on the next.
    expect(dueSince(state, V, P, '2026-12-19', A)).toBe('2026-12-17');
    expect(dueSince(state, V, P, '2026-12-20', A)).toBeUndefined();
  });

  it('counts a line as back on either side of today, for a reader who flies west', () => {
    // Back on the 18th in Paris; at that moment it is still the 17th in London.
    let state = snooze(rememberShown(START, SCOPE, '2026-12-10', A), V, A, '2026-12-17');
    state = rememberShown(state, SCOPE, '2026-12-18', A);
    expect(dueSince(state, V, P, '2026-12-17', A)).toBeUndefined();
    expect(isResting(state, P, '2026-12-17', A)).toBe(true);
    // The day it came back on stays as it was.
    expect(dueSince(state, V, P, '2026-12-18', A)).toBe('2026-12-17');
    // A day before the snooze was over is no return.
    const early = snooze(state, V, A, '2026-12-25');
    expect(dueSince(early, V, P, '2026-12-25', A)).toBe('2026-12-25');
  });

  it('ends a snooze once the line came back, also when that day is long forgotten', () => {
    let state = snooze(START, V, A, '2026-12-17');
    state = rememberShown(state, SCOPE, '2026-12-17', A);
    expect(choicesOf(state, V).snoozed).toHaveLength(1);
    state = rememberShown(state, SCOPE, '2027-02-20', B);
    expect(choicesOf(state, V).snoozed).toEqual([]);
    expect(dueSince(state, V, P, '2027-02-21', A)).toBeUndefined();
    // One that is still running, or was never shown again, stays.
    let waiting = snooze(snooze(START, V, A, '2027-03-01'), V, B, '2026-12-17');
    waiting = rememberShown(waiting, SCOPE, '2027-02-20', { note: 'c.md', line: 'c' });
    expect(choicesOf(waiting, V).snoozed).toHaveLength(2);
  });

  it('is forgotten after its rest in every project, not only in the one that is used', () => {
    let state = rememberShown(START, SCOPE, '2026-12-10', A);
    state = rememberShown(state, FOLDER, '2027-01-10', B);
    expect(state.shown).toEqual({ [F]: [{ day: '2027-01-10', ...B }] });
    expect(forgetOld(state, '2027-02-09')).toBe(state);
    expect(forgetOld(state, '2027-02-10').shown).toEqual({});
    // What the person decided is not old.
    const decided = dismiss(setExcluded(state, V, 'folders', 'people', true), V, A);
    expect(forgetOld(decided, '2028-01-01').vaults).toEqual(decided.vaults);
  });

  it('gives a line back the choice before, a snooze that is over included', () => {
    // That snooze may be all that speaks for the line.
    for (const start of [snooze(START, V, A, '2026-12-10'), dismiss(START, V, B)]) {
      for (const change of [
        (s: RediscoveryState) => dismiss(s, V, A),
        (s: RediscoveryState) => snooze(s, V, A, '2026-12-20'),
      ]) {
        updateRediscovery(ALICE, () => start);
        const written = updateRediscovery(ALICE, change);
        expect(choicesOf(seenBy(ALICE), V)).not.toEqual(choicesOf(start, V));
        expect(takeBack(ALICE, written)).toBe(true);
        expect(choicesOf(seenBy(ALICE), V)).toEqual(choicesOf(start, V));
        // Once.
        expect(takeBack(ALICE, written)).toBe(false);
        forgetRediscovery(ALICE);
      }
    }
    const due = snooze(START, V, A, '2026-12-10');
    expect(dueSince(due, V, P, '2026-12-13', A)).toBe('2026-12-10');
  });

  it('leaves notes and folders out, each once, per vault', () => {
    let state = setExcluded(START, V, 'folders', 'people', true);
    state = setExcluded(state, V, 'folders', 'people', true);
    state = setExcluded(state, V, 'notes', 'a.md', true);
    expect(choicesOf(state, V)).toMatchObject({ folders: ['people'], notes: ['a.md'] });
    expect(choicesOf(state, 'org')).toMatchObject({ folders: [], notes: [] });
    expect(choicesOf(setExcluded(state, V, 'notes', 'a.md', false), V).notes).toEqual([]);
  });
});

describe('what the browser keeps', () => {
  it('is references and days, by identity, and goes with Forget', () => {
    // An item of the page carries more than its reference; none of that is stored.
    const item = { ...A, words: 'the stipend is 40 euros', title: 'Volunteers' };
    updateRediscovery(ALICE, (s) => rememberShown(s, SCOPE, '2026-12-10', item));
    updateRediscovery(ALICE, (s) => dismiss(s, V, item));
    updateRediscovery(ALICE, (s) => snooze(s, V, { ...B, ...{ words: 'secret' } }, '2026-12-17'));
    updateRediscovery(ALICE, (s) => setExcluded(s, V, 'folders', 'people', true));
    updateRediscovery(ALICE, (s) => setExcluded(s, V, 'notes', 'c.md', true));
    updateRediscovery(ALICE, (s) => ({ ...s, onThisDay: false }));
    updateRediscovery(BOB, (s) => ({ ...s, off: true }));
    const bob = { [nameOf(BOB, 'off')]: 'yes' };
    expect(stored()).toEqual({
      [nameOf(ALICE, 'on this day')]: 'no',
      [nameOf(ALICE, 'shown', P, '2026-12-10', 'a.md', 'aaaaaaaaaaaa')]: 'yes',
      [nameOf(ALICE, 'dismissed', V, 'a.md', 'aaaaaaaaaaaa')]: 'yes',
      [nameOf(ALICE, 'snoozed', V, 'b.md', 'bbbbbbbbbbbb')]: '2026-12-17',
      [nameOf(ALICE, 'folder', V, 'people')]: 'out',
      [nameOf(ALICE, 'note', V, 'c.md')]: 'out',
      ...bob,
    });
    // It is read back as it was.
    const before = seenBy(ALICE);
    resetRediscovery();
    expect(seenBy(ALICE)).toEqual(before);
    expect(before).toEqual({
      off: false,
      onThisDay: false,
      shown: { [P]: [{ day: '2026-12-10', ...A }] },
      vaults: {
        [V]: {
          dismissed: [A],
          snoozed: [{ ...B, until: '2026-12-17' }],
          notes: ['c.md'],
          folders: ['people'],
        },
      },
    });
    // Forget takes along what it cannot read, too.
    put(ALICE, ['dismissed', V], 'yes');
    forgetRediscovery(ALICE);
    expect(stored()).toEqual(bob);
    forgetRediscovery(BOB);
    expect(stored()).toEqual({});
  });

  it('is read whatever is there, and only what is well formed is used', () => {
    expect(stateOf(new Map())).toBe(START);
    const entry = (value: string, ...parts: string[]): [string, string] => [
      JSON.stringify(parts),
      value,
    ];
    const broken = new Map([
      ['', 'yes'],
      ['{', 'yes'],
      ['["off",1]', 'yes'],
      entry('maybe', 'off'),
      entry('yes', 'shown', P, '2026-12-10'),
      entry('yes', 'shown', P, '2026-12-10', 'a.md'),
      entry('yes', 'shown', P, '2026-02-30', 'a.md', 'x'),
      entry('yes', 'shown', P, '2026-12-10', 'a.md', 'x', 'y'),
      entry('yes', 'dismissed', V, 'a.md'),
      entry('soon', 'snoozed', V, 'a.md', 'x'),
      entry('out', 'folder', V),
      entry('out', 'folder', V, ''),
      entry('yes', 'dismissed', V, 'a.md', 'x', 'y'),
    ]);
    expect(stateOf(broken)).toEqual(START);
  });

  it('keeps what two tabs decide in the same moment', () => {
    // This tab has read the state and records the line of the day; before it writes, the
    // other one turns the card off, leaves a folder out and dismisses a line.
    updateRediscovery(ALICE, (s) => dismiss(s, V, B));
    updateRediscovery(ALICE, (s) => {
      const after = rememberShown(s, SCOPE, '2026-12-10', B);
      put(ALICE, ['off'], 'yes');
      put(ALICE, ['folder', V, 'people'], 'out');
      put(ALICE, ['dismissed', V, 'a.md', 'aaaaaaaaaaaa'], 'yes');
      // And it takes a dismissal back.
      const back = nameOf(ALICE, 'dismissed', V, 'b.md', 'bbbbbbbbbbbb');
      window.localStorage.removeItem(`${REDISCOVERY_KEY}:${back}`);
      return after;
    });
    expect(seenBy(ALICE)).toMatchObject({ off: true, shown: { [P]: [B] } });
    expect(choicesOf(seenBy(ALICE), V)).toMatchObject({ folders: ['people'], dismissed: [A] });
  });

  it('knows a choice from the same one made again', () => {
    for (const [make, unmake] of [
      [
        (s: RediscoveryState) => setExcluded(s, V, 'folders', 'people', true),
        (s: RediscoveryState) => setExcluded(s, V, 'folders', 'people', false),
      ],
      [(s: RediscoveryState) => dismiss(s, V, A), () => START],
    ] as const) {
      const written = updateRediscovery(ALICE, make);
      expect(stands(ALICE, written)).toBe(true);
      updateRediscovery(ALICE, (s) => dismiss(s, V, B));
      expect(stands(ALICE, written)).toBe(true);
      updateRediscovery(ALICE, unmake);
      expect(stands(ALICE, written)).toBe(false);
      updateRediscovery(ALICE, make);
      expect(stands(ALICE, written)).toBe(false);
      forgetRediscovery(ALICE);
    }
    expect(
      stands(
        ALICE,
        updateRediscovery(ALICE, (s) => s),
      ),
    ).toBe(false);
  });

  it('gives a day one line when two tabs offer one in the same moment, whoever wrote last', () => {
    const seen = [A, B].map((theirs) => {
      window.localStorage.clear();
      updateRediscovery(ALICE, (s) => {
        const ours = theirs === A ? B : A;
        put(ALICE, ['shown', P, '2026-12-10', theirs.note, theirs.line], 'yes');
        return rememberShown(s, SCOPE, '2026-12-10', ours);
      });
      // Both were seen, so both rest.
      expect(isResting(seenBy(ALICE), P, '2026-12-11', A)).toBe(true);
      expect(isResting(seenBy(ALICE), P, '2026-12-11', B)).toBe(true);
      return shownOn(seenBy(ALICE), P, '2026-12-10');
    });
    expect(seen[0]).toEqual({ day: '2026-12-10', ...A });
    expect(seen[1]).toEqual(seen[0]);
  });

  it('holds for the page when the browser refuses to store it', () => {
    updateRediscovery(ALICE, (s) => dismiss(s, V, A));
    const full = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    updateRediscovery(ALICE, (s) => dismiss(s, V, B));
    expect(choicesOf(seenBy(ALICE), V).dismissed).toEqual([A, B]);
    full.mockRestore();
    // What another tab could store is seen all the same.
    put(ALICE, ['off'], 'yes');
    expect(seenBy(ALICE).off).toBe(true);
    expect(choicesOf(seenBy(ALICE), V).dismissed).toEqual([A, B]);
    // And a change made here later leaves it alone.
    updateRediscovery(ALICE, (s) => setExcluded(s, V, 'notes', 'a.md', true));
    expect(seenBy(ALICE).off).toBe(true);
  });
});
