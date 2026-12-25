import { act, renderHook } from '@testing-library/react';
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
  restoreGap,
  restoreTheme,
  updateChoices,
  useChoices,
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
    expect(isThemeDismissed(choices, { ...frost, latest: '2026-03-06' })).toBe(false);
    expect(isThemeDismissed(restoreTheme(choices, frost), frost)).toBe(false);
  });

  it('brings a theme back for a new line of a source it was on before', () => {
    const more = {
      ...SESSIONS,
      Later: ['[idea] Frost candles #stated (by:scout 2026-03-09) src:[[Session 2026-02-02]]'],
    };
    const [again] = findThemes(reading(more), { day: DAY }).themes as [Theme];
    expect(again).toMatchObject({ last: frost.last, latest: '2026-03-09' });
    expect(isThemeDismissed(dismissTheme(NO_CHOICES, frost), again)).toBe(false);
  });

  it('stays through a repeat of an older line, though it cites a new source', () => {
    const more = {
      ...SESSIONS,
      Later: [
        '[idea] Try straw between the rows when frost is forecast #stated (by:scout 2026-03-09) src:[[Session 9]] (2026-03-09)',
      ],
    };
    const [again] = findThemes(reading(more), { day: DAY }).themes as [Theme];
    expect(again.repeats).toBe(1);
    expect(isThemeDismissed(dismissTheme(NO_CHOICES, frost), again)).toBe(true);
  });

  it('stays through a repeat that rearranges which lines count as one', () => {
    const line = (day: number, text: string, rest: string) =>
      `[fact] ${text} #stated (by:noor 2026-03-0${String(day)}) ${rest} (2026-03-0${String(day)})`;
    const before = [
      line(1, 'Frost damaged fruit trees', ''),
      line(2, 'Frost damaged young fruit trees', ''),
      line(3, 'Insure against frost', 'src:[[A]]'),
      line(4, 'Frost alarms failed', 'src:[[B]]'),
    ];
    const themeOf = (lines: string[]) =>
      findThemes(reading({ Trees: lines }), { day: DAY }).themes.find(
        (theme) => theme.key === 'frost',
      ) as Theme;
    const choices = dismissTheme(NO_CHOICES, themeOf(before));
    const repeats = [
      line(5, 'Frost damaged trees', ''),
      line(6, 'Frost damaged young fruit trees', 'src:[[C]]'),
    ];
    expect(isThemeDismissed(choices, themeOf([...before, ...repeats]))).toBe(true);
    const news = line(7, 'Frost candles are sold out', 'src:[[C]]');
    expect(isThemeDismissed(choices, themeOf([...before, ...repeats, news]))).toBe(false);
  });

  it('holds for a gap whose question was copied to a note listed before it', () => {
    const ask = '[question] Which pump survives salty water? #stated';
    const [first] = findGaps(reading({ B: [ask] }), { day: DAY }).gaps;
    const [copied] = findGaps(reading({ A: [ask], B: [ask] }), { day: DAY }).gaps;
    if (!first || !copied) throw new Error('no gap');
    const choices = dismissGap(NO_CHOICES, first);
    expect(isGapDismissed(choices, copied)).toBe(true);
    expect(isGapDismissed(restoreGap(choices, copied), copied)).toBe(false);
  });

  it('keeps one finding per question, whichever copy it was dismissed under', () => {
    const ask = '[question] Which pump survives salty water? #stated';
    const test =
      '[fact] Bronze pump survives salty water #stated (by:scout 2026-03-02) src:[[Test 1]]';
    const gapOf = (notes: Record<string, string[]>) => {
      const [gap] = findGaps(reading(notes), { day: DAY }).gaps;
      if (!gap) throw new Error('no gap');
      return gap;
    };
    const missing = dismissGap(NO_CHOICES, gapOf({ B: [ask] }));
    const thin = gapOf({ A: [ask], B: [ask], Tests: [test] });
    const both = dismissGap(missing, thin);
    expect(isGapDismissed(both, thin)).toBe(true);
    expect(both.gaps).toHaveLength(1);
    // The test result is gone again: that is another finding than the one dismissed last.
    expect(isGapDismissed(both, gapOf({ A: [ask], B: [ask] }))).toBe(false);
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
      choices = dismissTheme(choices, { key: `k${String(i)}`, latest: DAY });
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

  it('gives way to what another tab stored, so what was forgotten there stays so', () => {
    // The panel need not be on the page when the other tab writes.
    const hook = renderHook(() => useChoices(ACTOR, VAULT));
    const refuse = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    act(() => {
      hook.result.current.update((c) => excludeTopic(c, frost));
    });
    expect(hook.result.current.choices.excluded).toHaveLength(1);
    refuse.mockRestore();
    hook.unmount();
    window.dispatchEvent(new StorageEvent('storage', { key: STORAGE_KEY }));
    const again = renderHook(() => useChoices(ACTOR, VAULT));
    expect(again.result.current.choices).toBe(NO_CHOICES);
    updateChoices(OTHER, VAULT, (c) => excludeTopic(c, { key: 'pump', label: 'pump' }));
    expect(window.localStorage.getItem(STORAGE_KEY)).not.toContain('frost');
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
