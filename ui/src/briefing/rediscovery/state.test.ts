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
  parseState,
  putBack,
  rememberShown,
  resetRediscovery,
  setExcluded,
  shownOn,
  snooze,
  snoozeOf,
  updateRediscovery,
  type RediscoveryState,
} from './state';

const V = 'team/lantern';
const SCOPE = { vault: V, folder: null };
const FOLDER = { vault: V, folder: 'decisions' };
const P = scopeKey(SCOPE);
const F = scopeKey(FOLDER);
const A = { note: 'a.md', line: 'aaaaaaaaaaaa' };
const B = { note: 'b.md', line: 'bbbbbbbbbbbb' };
const ALICE = 'person:alice';
const BOB = 'person:bob';

const stored = () => JSON.parse(window.localStorage.getItem(REDISCOVERY_KEY) ?? 'null') as unknown;
const put = (value: unknown) => {
  window.localStorage.setItem(REDISCOVERY_KEY, JSON.stringify(value));
};
/** The state of a viewer as the card would read it. */
const stateOf = (viewer: string): RediscoveryState => {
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

  it('gives a line back the snooze it had, which may be all that speaks for it', () => {
    const due = snooze(START, V, A, '2026-12-10');
    const before = snoozeOf(due, V, A);
    for (const changed of [dismiss(due, V, A), snooze(due, V, A, '2026-12-20')]) {
      const back = putBack(changed, V, A, before);
      expect(choicesOf(back, V)).toEqual(choicesOf(due, V));
      expect(dueSince(back, V, P, '2026-12-13', A)).toBe('2026-12-10');
    }
  });

  it('takes a dismissal and a snooze back', () => {
    let state = dismiss(snooze(START, V, A, '2026-12-17'), V, A);
    expect(choicesOf(state, V)).toMatchObject({ dismissed: [A], snoozed: [] });
    state = putBack(dismiss(state, V, B), V, A);
    expect(choicesOf(state, V).dismissed).toEqual([B]);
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
    updateRediscovery(BOB, (s) => ({ ...s, off: true }));
    expect(stored()).toEqual({
      v: 1,
      callers: {
        [ALICE]: {
          off: false,
          onThisDay: true,
          shown: { [P]: [{ day: '2026-12-10', ...A }] },
          vaults: {
            [V]: {
              dismissed: [A],
              snoozed: [{ ...B, until: '2026-12-17' }],
              notes: [],
              folders: [],
            },
          },
        },
        [BOB]: { off: true, onThisDay: true, shown: {}, vaults: {} },
      },
    });
    forgetRediscovery(ALICE);
    expect(stored()).toEqual({ v: 1, callers: { [BOB]: expect.anything() as unknown } });
    forgetRediscovery(BOB);
    expect(stored()).toBeNull();
  });

  it('is read whatever is there, and only what is well formed is used', () => {
    expect(parseState(null)).toBe(START);
    expect(parseState([1])).toBe(START);
    expect(
      parseState({
        off: 'yes',
        onThisDay: false,
        shown: { [P]: [{ day: '2026-02-30', ...A }, { day: '2026-12-10', ...A }, 7], q: 'x' },
        vaults: {
          [V]: { dismissed: [A, { note: 'a.md' }], snoozed: [{ ...B, until: 5 }], notes: ['', 3] },
          w: null,
        },
      }),
    ).toEqual({
      off: false,
      onThisDay: false,
      shown: { [P]: [{ day: '2026-12-10', ...A }], q: [] },
      vaults: { [V]: { dismissed: [A], snoozed: [], notes: [], folders: [] } },
    });
    for (const broken of ['{', '7', '{"v":2,"callers":{}}']) {
      window.localStorage.setItem(REDISCOVERY_KEY, broken);
      resetRediscovery();
      expect(stateOf(ALICE)).toEqual(START);
    }
  });

  it('does not write over what another tab chose a moment ago', () => {
    updateRediscovery(ALICE, (s) => dismiss(s, V, A));
    // The other tab left a folder out; its event has not arrived here.
    const other = setExcluded(stateOf(ALICE), V, 'folders', 'people', true);
    put({ v: 1, callers: { [ALICE]: other } });
    updateRediscovery(ALICE, (s) => dismiss(s, V, B));
    expect(choicesOf(stateOf(ALICE), V)).toMatchObject({ folders: ['people'], dismissed: [A, B] });
  });

  it('is read again when nothing on this page was listening while it changed', () => {
    updateRediscovery(ALICE, (s) => dismiss(s, V, A));
    put({ v: 1, callers: { [ALICE]: { ...stateOf(ALICE), off: true } } });
    expect(stateOf(ALICE).off).toBe(true);
  });

  it('keeps both changes when two tabs write over each other', () => {
    // The other tab read before this one wrote, and writes after it.
    const granted: Array<() => void> = [];
    vi.stubGlobal('navigator', {
      locks: {
        request: (_name: string, run: () => void) => {
          granted.push(run);
          return Promise.resolve();
        },
      },
    });
    const theirs = rememberShown(START, SCOPE, '2026-12-10', B);
    updateRediscovery(ALICE, (s) => setExcluded(s, V, 'folders', 'people', true));
    updateRediscovery(ALICE, (s) => dismiss(s, V, A));
    updateRediscovery(ALICE, (s) => putBack(s, V, A));
    put({ v: 1, callers: { [ALICE]: theirs, [BOB]: { off: true } } });
    expect(choicesOf(stateOf(ALICE), V).folders).toEqual([]);
    expect(granted).toHaveLength(1);
    granted[0]?.();
    expect(stateOf(ALICE).shown).toEqual(theirs.shown);
    expect(choicesOf(stateOf(ALICE), V)).toMatchObject({ folders: ['people'], dismissed: [] });
    expect(stateOf(BOB).off).toBe(true);
    // A change that changes nothing asks for no lock.
    updateRediscovery(ALICE, (s) => setExcluded(s, V, 'folders', 'people', true));
    expect(granted).toHaveLength(1);
    vi.unstubAllGlobals();
  });

  it('holds for the page when the browser refuses to store it', () => {
    updateRediscovery(ALICE, (s) => dismiss(s, V, A));
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    updateRediscovery(ALICE, (s) => dismiss(s, V, B));
    updateRediscovery(ALICE, (s) => ({ ...s, off: true }));
    expect(stateOf(ALICE)).toMatchObject({ off: true });
    expect(choicesOf(stateOf(ALICE), V).dismissed).toEqual([A, B]);
  });
});
