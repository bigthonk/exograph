import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  MAX_KEPT,
  NO_CHOICES,
  STORAGE_KEY,
  choicesOf,
  dismissGap,
  dismissTheme,
  excludeTopic,
  forgetChoices,
  includeTopic,
  isGapDismissed,
  isThemeDismissed,
  parseChoices,
  restoreTheme,
  updateChoices,
} from './choices';
import { findGaps } from './gaps';
import { DAY, SESSIONS, VAULT, reading } from './testing';
import { findThemes, type Theme } from './themes';

const ACTOR = 'person:robin';
const OTHER = 'person:noor';
const [frost] = findThemes(reading(SESSIONS), { day: DAY }).themes as [Theme];
const [gap] = findGaps(reading({ A: ['[goal] Harvest without hired pickers #stated'] }), {
  day: DAY,
}).gaps;

afterEach(() => {
  vi.restoreAllMocks();
  forgetChoices(ACTOR);
  forgetChoices(OTHER);
});

describe('dismissing', () => {
  it('hides a theme until a line from a later day has it', () => {
    const choices = dismissTheme(NO_CHOICES, frost);
    expect(isThemeDismissed(choices, frost)).toBe(true);
    expect(isThemeDismissed(choices, { ...frost, last: '2026-03-06' })).toBe(false);
    expect(isThemeDismissed(restoreTheme(choices, frost), frost)).toBe(false);
  });

  it('holds when the theme goes by another name since', () => {
    const renamed = { ...frost, key: 'late frost', also: ['frost'] };
    const choices = dismissTheme(NO_CHOICES, frost);
    expect(isThemeDismissed(choices, renamed)).toBe(true);
    expect(isThemeDismissed(restoreTheme(choices, renamed), renamed)).toBe(false);
  });

  it('hides a gap until its verdict changes', () => {
    if (!gap) throw new Error('no gap');
    const choices = dismissGap(NO_CHOICES, gap);
    expect(isGapDismissed(choices, gap)).toBe(true);
    expect(isGapDismissed(choices, { ...gap, verdict: 'stale' })).toBe(false);
  });

  it('keeps the newest dismissals, and every exclusion', () => {
    let choices = NO_CHOICES;
    for (let i = 0; i <= MAX_KEPT; i += 1) {
      choices = dismissTheme(choices, { key: `k${String(i)}`, last: DAY });
      choices = excludeTopic(choices, { key: `k${String(i)}`, label: 'K' });
    }
    expect(choices.themes).toHaveLength(MAX_KEPT);
    expect(choices.themes[0]?.[0]).toBe('k1');
    expect(parseChoices(JSON.parse(JSON.stringify(choices)))).toEqual(choices);
    expect(choices.excluded).toHaveLength(MAX_KEPT + 1);
  });
});

describe('the store', () => {
  it('keeps choices per identity and vault, and forgets one identity whole', () => {
    updateChoices(ACTOR, VAULT, (c) => excludeTopic(c, frost));
    updateChoices(OTHER, VAULT, (c) => dismissTheme(c, frost));
    expect(choicesOf(ACTOR, VAULT).excluded).toEqual([['frost', 'frost']]);
    expect(choicesOf(ACTOR, 'team/other')).toBe(NO_CHOICES);
    expect(choicesOf(OTHER, VAULT).excluded).toEqual([]);
    forgetChoices(ACTOR);
    expect(choicesOf(ACTOR, VAULT)).toBe(NO_CHOICES);
    expect(choicesOf(OTHER, VAULT).themes).toHaveLength(1);
    forgetChoices(OTHER);
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
  });

  it('stores no line, title or note of a theme', () => {
    updateChoices(ACTOR, VAULT, (c) => dismissTheme(excludeTopic(c, frost), frost));
    expect(window.localStorage.getItem(STORAGE_KEY)).toBe(
      JSON.stringify({
        v: 1,
        callers: {
          [ACTOR]: {
            [VAULT]: {
              excluded: [['frost', 'frost']],
              themes: [['frost', '2026-03-05']],
              gaps: [],
            },
          },
        },
      }),
    );
  });

  it('adds to what another tab wrote', () => {
    updateChoices(ACTOR, VAULT, (c) => excludeTopic(c, { key: 'pump', label: 'pump' }));
    const text = window.localStorage.getItem(STORAGE_KEY) ?? '';
    window.localStorage.setItem(STORAGE_KEY, text.replaceAll('pump', 'levy'));
    updateChoices(ACTOR, VAULT, (c) => excludeTopic(c, frost));
    expect(choicesOf(ACTOR, VAULT).excluded.map(([key]) => key)).toEqual(['levy', 'frost']);
  });

  it('lasts as long as the page when storage refuses it', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    updateChoices(ACTOR, VAULT, (c) => excludeTopic(c, frost));
    expect(choicesOf(ACTOR, VAULT).excluded).toHaveLength(1);
    updateChoices(ACTOR, VAULT, (c) => includeTopic(c, 'frost'));
    expect(choicesOf(ACTOR, VAULT).excluded).toEqual([]);
  });

  it.each([
    '',
    'null',
    '[]',
    '{"v":2}',
    '{"v":1,"callers":[]}',
    '{"v":1,"callers":{"person:robin":4}}',
  ])('starts from nothing on %j', (text) => {
    window.localStorage.setItem(STORAGE_KEY, text);
    expect(choicesOf(ACTOR, VAULT)).toBe(NO_CHOICES);
  });

  it('leaves out what is not a choice', () => {
    expect(
      parseChoices({
        excluded: ['frost', ['pump', 'Pump'], ['x', ''], [1, 'a']],
        themes: [
          ['a', 'soon'],
          ['b', '2026-03-01'],
        ],
        gaps: [
          ['c', 'gone'],
          ['d', 'thin'],
        ],
      }),
    ).toEqual({
      excluded: [['pump', 'Pump']],
      themes: [['b', '2026-03-01']],
      gaps: [['d', 'thin']],
    });
  });
});
