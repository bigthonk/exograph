import { describe, expect, it } from 'vitest';

import {
  excludesCategory,
  excludesPath,
  excludesTarget,
  excludesText,
  rulesOf,
} from './exclusions';

describe('exclusions', () => {
  it('leaves out a note, a folder and all below it, and nothing beside it', () => {
    const rules = rulesOf({ notes: ['people/pay.md'], folders: ['/hr/'] });
    expect(excludesPath(rules, 'people/pay.md')).toBe(true);
    expect(excludesPath(rules, 'people/pay')).toBe(true);
    expect(excludesPath(rules, 'people/payroll.md')).toBe(false);
    expect(excludesPath(rules, 'hr/a.md')).toBe(true);
    expect(excludesPath(rules, 'hr/deep/a.md')).toBe(true);
    expect(excludesPath(rules, 'hrx/a.md')).toBe(false);
  });

  it('finds a word in any case, inside another, and in full-width letters', () => {
    const rules = rulesOf({ words: [' Salary '] });
    expect(excludesText(rules, 'the SALARY')).toBe(true);
    expect(excludesText(rules, 'presalary talk')).toBe(true);
    expect(excludesText(rules, 'ｓａｌａｒｙ')).toBe(true);
    expect(excludesText(rules, 'celery')).toBe(false);
    expect(excludesPath(rules, 'talks/salary-2026.md')).toBe(true);
  });

  it('does not take an empty entry for a rule about everything', () => {
    const rules = rulesOf({ words: ['', '  '], folders: ['', '/'], notes: [''], categories: [''] });
    expect(excludesText(rules, 'anything')).toBe(false);
    expect(excludesPath(rules, 'a.md')).toBe(false);
    expect(excludesCategory(rules, 'fact')).toBe(false);
  });

  it('finds an excluded source by its path or its file’s name', () => {
    const rules = rulesOf({ notes: ['sources/Talk with Bo.md'], folders: ['sources/hr'] });
    expect(excludesTarget(rules, 'Talk with Bo')).toBe(true);
    expect(excludesTarget(rules, 'sources/Talk with Bo')).toBe(true);
    expect(excludesTarget(rules, 'sources/hr/x')).toBe(true);
    expect(excludesTarget(rules, 'Another talk')).toBe(false);
  });

  it('is one rule from several, with one key for the same rules', () => {
    const a = rulesOf({ words: ['a', 'b'] }, { notes: ['x.md'] });
    const b = rulesOf({ notes: ['x.md'] }, { words: ['b'] }, { words: ['A'] });
    expect(a.key).toBe(b.key);
    expect(excludesCategory(rulesOf({ categories: ['Salary'] }), 'salary')).toBe(true);
  });

  it('finds a word with or without the marks a script may leave out, whichever has them', () => {
    for (const [bare, marked] of [
      // Arabic: vowels, a doubled letter, the small alef, and a stretched word.
      ['راتب', 'رَاتِب'],
      ['مرتب', 'مُرَتَّبٌ'],
      ['هذا', 'هٰذا'],
      ['راتب', 'راتـــب'],
      // Hebrew and Syriac.
      ['שכר', 'שָׂכָר'],
      ['ܫܠܡܐ', 'ܫܠܳܡܳܐ'],
    ] as const) {
      expect(marked).not.toContain(bare);
      expect(excludesText(rulesOf({ words: [bare] }), `x ${marked} y`), marked).toBe(true);
      expect(excludesText(rulesOf({ words: [marked] }), `x ${bare} y`), marked).toBe(true);
      expect(excludesPath(rulesOf({ words: [bare] }), `talks/${marked}.md`), marked).toBe(true);
    }
    // Where a mark makes another word it counts: pay and homeland, umbrella and bowl.
    expect(excludesText(rulesOf({ words: ['वेतन'] }), 'वतन')).toBe(false);
    expect(excludesText(rulesOf({ words: ['かさ'] }), 'がさ')).toBe(false);
    // Marks alone are no word.
    expect(excludesText(rulesOf({ words: ['\u064e', '\u0640'] }), 'anything')).toBe(false);
  });

  it('finds a word in letters whose small form depends on what follows', () => {
    const rules = rulesOf({ words: ['ΑΣΦΑΛΙΣ', 'straße'] });
    for (const text of [
      'Η ΑΣΦΑΛΙΣΗ μας',
      'η ασφάλιση',
      'ασφαλις',
      'STRASSE 4',
      'STRAẞE',
      'stra\u00adße',
    ]) {
      expect(excludesText(rules, text), text).toBe(true);
    }
  });
});
