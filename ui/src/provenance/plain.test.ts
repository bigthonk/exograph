import { describe, expect, it } from 'vitest';

import type { Author, NoteLoc } from '../api/generated';
import {
  currentDay,
  replacedLater,
  currentSentence,
  currentText,
  driftText,
  handedThrough,
  headline,
  locatorText,
  meaning,
  nameOf,
  principalOf,
  standing,
  today,
} from './plain';
import { ADA, CURSOR, noteLoc } from './testing';

const by = (author: Author, provenance: 'stated' | 'inferred' | 'hunch' | null) => ({
  author,
  provenance,
});
/** A line with no stamp, in a note that names no author. */
const NOBODY: Author = {
  ...ADA,
  kind: 'unknown',
  actor: 'agent:unknown',
  chain: ['agent:unknown'],
  origin: 'implicit',
};

describe('whose words a line is', () => {
  it('tells a person’s statement from an assistant’s inference', () => {
    expect(headline(by(ADA, 'stated'))).toBe('ada stated this');
    expect(headline(by(CURSOR, 'inferred'))).toBe('cursor-ada, an AI assistant, inferred this');
    expect(headline(by(CURSOR, 'hunch'))).toBe(
      'cursor-ada, an AI assistant, wrote this as a hunch',
    );
    expect(headline(by(ADA, null))).toBe('ada wrote this without saying how it is known');
  });

  it('never says an assistant, or the person it acted for, stated a #stated line', () => {
    expect(headline(by(CURSOR, 'stated'), 'person:ada')).toBe(
      'cursor-ada, an AI assistant, recorded this as stated',
    );
    expect(meaning(by(CURSOR, 'stated'), 'person:ada')).toBe(
      'An AI assistant wrote this while acting for you and marked it as stated, not worked out or guessed. You did not write it.',
    );
    expect(meaning(by(CURSOR, 'inferred'))).toBe(
      'An AI assistant wrote this while acting for ada and marked it as worked out, not stated. ada did not write it.',
    );
  });

  it('says "you" only of the signed-in person, and only on an author record', () => {
    expect(headline(by(ADA, 'stated'), 'person:ada')).toBe('You stated this');
    expect(headline(by(ADA, 'stated'), 'person:ben')).toBe('ada stated this');
    // Anyone who edits the file can sign a line `ada`: the name is said, not vouched for.
    const signed: Author = { ...ADA, origin: 'implicit' };
    expect(headline(by(signed, 'stated'), 'person:ada')).toBe('ada stated this');
    expect(meaning(by(signed, 'stated'), 'person:ada')).toMatch(/no author record backs it\.$/);
    // An agent signed in as itself is not "you" to a reader.
    expect(headline(by(CURSOR, 'inferred'), 'agent:cursor-ada')).toMatch(/^cursor-ada, an AI/);
  });

  it('names the AI tool to the very person who used it', () => {
    const mixed: Author = { ...ADA, kind: 'mixed' };
    expect(headline(by(mixed, 'inferred'), 'person:ada')).toBe(
      'You, working through an AI tool, inferred this',
    );
    expect(meaning(by(mixed, 'inferred'), 'person:ada')).toBe(
      'You, working through an AI tool, wrote this and marked it as worked out, not stated.',
    );
    expect(headline(by(mixed, 'inferred'), 'person:ben')).toBe(
      'ada, a person working through an AI tool, inferred this',
    );
    // A name of `[legacy]` can be mixed, and is no person.
    const echo: Author = { ...NOBODY, kind: 'mixed', actor: 'agent:echo', chain: ['agent:echo'] };
    expect(headline(by(echo, 'inferred'))).toBe(
      'echo, recorded as part person, part AI, inferred this',
    );
    expect(meaning(by(echo, 'inferred'))).toMatch(/^A writer recorded as part person, part AI /);
  });

  it('does not guess a writer the record does not name', () => {
    expect(headline(by(NOBODY, 'stated'))).toBe('An unnamed writer recorded this as stated');
    expect(meaning(by(NOBODY, 'stated'))).toBe(
      'The writer wrote this and marked it as stated, not worked out or guessed. Nothing records whether that was a person or an AI.',
    );
    const alone: Author = { ...CURSOR, chain: ['agent:cursor-ada'], owners: {} };
    expect(principalOf(alone)).toBeUndefined();
    expect(meaning(by(alone, 'hunch'))).toMatch(/Nothing names whom it was acting for\.$/);
  });

  it('names the first identity of a chain as the one acted for, whatever it is', () => {
    const long = ['person:ada', 'agent:cursor-ada', 'agent:review-bot'];
    const bot = { ...CURSOR, actor: 'agent:review-bot', chain: long };
    expect(principalOf(bot)).toBe('person:ada');
    expect(handedThrough(bot)).toEqual(['agent:cursor-ada']);
    const forAgent = { ...CURSOR, chain: ['agent:triage', 'agent:cursor-ada'] };
    expect(nameOf(principalOf(forAgent) ?? '')).toBe('agent triage');
    expect(meaning(by(forAgent, 'hunch'))).toMatch(/ Agent triage did not write it\.$/);
  });
});

describe('whether a line is current', () => {
  const by1 = [noteLoc(10, 'a1b2c3d4e5f6')];
  const replaced = { valid: { from: '2026-11-01', to: '2026-11-28' }, superseded_by: by1 };

  it('says when a replaced line was current, and until when', () => {
    expect(standing(replaced, '2026-12-23', { raw: '- [fact] x' })).toEqual({
      state: 'replaced',
      text: 'Replaced on 2026-11-28. It was current from 2026-11-01 until then.',
    });
    // With the text unread, `to` may be the line's own end, so no day is named for it.
    expect(standing(replaced, '2026-12-23').text).toBe(
      'A newer line replaces this one: see Replacement. Its dates run from 2026-11-01 until 2026-11-28.',
    );
    expect(standing(replaced, '2026-11-10').state).toBe('current');
    // A start the note does give counts all the same, as in the list.
    expect(standing(replaced, '2026-11-10', { startOf: () => '2026-11-05' })).toEqual({
      state: 'replaced',
      text: 'Replaced on 2026-11-05.',
    });
  });

  it('keeps a line current until the day its replacement starts', () => {
    expect(standing(replaced, '2026-11-27', { raw: '- [fact] x' })).toEqual({
      state: 'current',
      text: 'Current since 2026-11-01. A newer line replaces it from 2026-11-28.',
    });
    expect(standing(replaced, '2026-11-28', { raw: '- [fact] x' }).state).toBe('replaced');
  });

  it('does not take the line’s own end for the day of its replacement', () => {
    const raw = '- [status] @effective[2026-11-01,2026-11-28) Cached #stated';
    const { state, text } = standing(replaced, '2026-12-23', { raw });
    expect(state).toBe('replaced');
    expect(text).toBe(
      'A newer line replaces this one: see Replacement. This line’s own dates run from 2026-11-01 until 2026-11-28.',
    );
    // Before that end, the start of a replacement in another note is not known: no day
    // is claimed, past or to come.
    expect(standing(replaced, '2026-11-10', { raw }).text).toBe(text);
    expect(standing(replaced, '2026-11-25', { raw, startOf: () => '2026-11-20' }).text).toBe(
      'Replaced on 2026-11-20.',
    );
    expect(standing(replaced, '2026-12-23', { raw, startOf: () => '2026-12-10' }).text).toBe(
      'Replaced on 2026-12-10. Its own dates had ended on 2026-11-28.',
    );
    const own = { valid: replaced.valid };
    expect(standing(own, '2026-12-23', { raw }).text).toBe(
      'Ended on 2026-11-28. It was current from 2026-11-01 until then.',
    );
    expect(standing(own, '2026-11-10', { raw }).text).toBe(
      'Current since 2026-11-01. It ends on 2026-11-28.',
    );
  });

  it('names a replacement that starts before the line’s own end', () => {
    const raw = '- [status] @effective[2026-11-01,2026-11-28) Cached #stated';
    expect(standing(replaced, '2026-11-10', { raw, startOf: () => '2026-11-20' })).toEqual({
      state: 'current',
      text: 'Current since 2026-11-01. A newer line replaces it from 2026-11-20.',
    });
  });

  it('counts the server’s day when it is ahead of the reader’s, and no other date', () => {
    const now = new Date(2026, 11, 23, 17);
    expect(currentDay(['2026-12-20', undefined], now)).toBe('2026-12-23');
    expect(currentDay(['2026-12-24'], now)).toBe('2026-12-24');
    expect(currentDay(['2026-12-25', '2027-06-01'], now)).toBe('2026-12-23');
    expect(currentDay(['2027-01-01'], new Date(2026, 11, 31))).toBe('2027-01-01');
  });

  it('gives the days of a replaced line without contradicting its standing', () => {
    const own = '- [status] @effective[2026-11-01,2026-11-28) Cached #stated';
    expect(currentText(replaced, { raw: '- [fact] x' })).toBe('2026-11-01 until 2026-11-28');
    expect(currentText(replaced, { raw: own })).toBe(
      '2026-11-01 until 2026-11-28 at the latest: a newer line replaces it',
    );
    // An undated replacement gives the line no end, and no date to promise.
    const undated = { valid: { from: '2026-11-01' }, superseded_by: by1 };
    expect(currentText(undated, { raw: '- [fact] x' })).toBe(
      'from 2026-11-01, until a newer line replaces it',
    );
    expect(standing(undated, '2026-12-23', { raw: '- [fact] x' }).text).toBe(
      'A newer line replaces this one: see Replacement. This line’s own dates run from 2026-11-01.',
    );
    expect(currentText({ valid: { from: '2026-11-01' } })).toBe('from 2026-11-01, with no end');
    expect(
      standing({ superseded_by: by1 }, '2026-12-23', { startOf: () => '2027-01-01' }).text,
    ).toBe('No date says when this became current. A newer line replaces it from 2027-01-01.');
  });

  it('says a line replaced before it would start is never current', () => {
    const early = { valid: { from: '2027-03-01', to: '2026-12-20' }, superseded_by: by1 };
    const raw = '- [plan] @effective:2027-03-01 Price goes to 20 #stated';
    expect(standing(early, '2026-12-23', { raw }).text).toBe(
      'Replaced on 2026-12-20. It was never current: it would have started on 2027-03-01.',
    );
    expect(standing(early, '2026-12-10', { raw }).text).toBe(
      'Not current, and not going to be: a newer line replaces it from 2026-12-20, and it would start on 2027-03-01.',
    );
    expect(currentText(early, { raw })).toBe(
      'never: a newer line replaces it from 2026-12-20, and it would start on 2027-03-01',
    );
    expect(currentSentence(early, { raw })).toBe(
      'Never current: a newer line replaces it from 2026-12-20, and it would start on 2027-03-01',
    );
  });

  it('says a line corrected the day it was written was replaced that day, not never current', () => {
    const same = { valid: { from: '2026-12-23', to: '2026-12-23' }, superseded_by: by1 };
    const raw = '- [fact] Price is 20 #inferred (2026-12-23)';
    expect(standing(same, '2026-12-23', { raw }).text).toBe(
      'Replaced on 2026-12-23, the day it started.',
    );
    expect(currentText(same, { raw })).toBe(
      'on 2026-12-23 only: a newer line replaces it that day',
    );
    expect(currentSentence(same, { raw })).toBe(
      'Current on 2026-12-23 only: a newer line replaces it that day',
    );
  });

  it('agrees with the dates themselves, for every order of start, end, replacement and day', () => {
    const days = ['2026-01-01', '2026-02-01', '2026-03-01', '2026-04-01', '2026-05-01'];
    let checked = 0;
    for (const from of days)
      for (const own of [undefined, ...days.filter((d) => d > from)])
        for (const start of [undefined, ...days])
          for (const day of days)
            for (const startOf of [undefined, () => start]) {
              // As the server fills them in (contract 4.2).
              const to = own ?? start;
              const line = {
                valid: { from, ...(to ? { to } : {}) },
                superseded_by: start ? by1 : [],
              };
              const raw = own ? `- [fact] @effective[${from},${own}) x` : `- [fact] x (${from})`;
              const { state, text } = standing(line, day, { raw, startOf });
              const at = `${from} own ${own ?? '-'} start ${start ?? '-'} on ${day}: ${text}`;
              checked += 1;
              const end = [own, start].filter((d) => d !== undefined).sort()[0];
              // A replacement in another note leaves its start unknown: no date is claimed.
              if (own && start && !startOf) {
                expect(text, at).not.toMatch(/Replaced on/);
              } else {
                expect(state === 'current', at).toBe(from <= day && (!end || day < end));
                expect(state === 'replaced', at).toBe(start !== undefined && start <= day);
                const never = start !== undefined && start < from;
                expect(/It starts on/.test(text), at).toBe(
                  day < from && state === 'later' && !never,
                );
                const claimed = /(?:Replaced on|replaces it from) ([\d-]+)/.exec(text)?.[1];
                if (claimed) expect(claimed, at).toBe(start);
              }
              const current = currentText(line, { raw, startOf });
              if (!(own && start && !startOf)) {
                // The Time section says "never", or a last day, exactly as the sentence has it.
                const early = start !== undefined && start < from;
                expect(current.startsWith('never'), at).toBe(early);
                expect(/never current|not going to be/.test(text), at).toBe(
                  early && (start <= day || day < from),
                );
                const last = / until ([\d-]+)$/.exec(current)?.[1];
                if (last) expect(last, at).toBe(end);
                if (/no end$/.test(current)) expect(end, at).toBeUndefined();
              }
              const range = /^([\d-]+) until ([\d-]+)/.exec(current);
              if (range) expect((range[1] ?? '') < (range[2] ?? ''), at).toBe(true);
            }
    expect(checked).toBe(900);
  });

  it('gives a day as the latest one when another replacement has no known start', () => {
    const raw = '- [plan] @effective[2026-03-01,2026-06-01) x';
    const [here, elsewhere] = [noteLoc(10, 'a1b2c3d4e5f6'), noteLoc(11, 'b2c3d4e5f6a1')];
    const line = {
      valid: { from: '2026-03-01', to: '2026-06-01' },
      superseded_by: [here, elsewhere],
    };
    const known = (start: string) => ({
      raw,
      startOf: (loc: NoteLoc) => (loc.line_id === here.line_id ? start : undefined),
    });
    expect(standing(line, '2026-04-15', known('2026-05-01')).text).toBe(
      'A newer line replaces this one: see Replacement. This line’s own dates run from 2026-03-01 until 2026-06-01.',
    );
    expect(currentText(line, known('2026-05-01'))).toBe(
      '2026-03-01 until 2026-05-01 at the latest: a newer line replaces it',
    );
    expect(currentText(line, known('2026-07-01'))).toBe(
      '2026-03-01 until 2026-06-01 at the latest: a newer line replaces it',
    );
    expect(currentText(line, known('2026-03-01'))).toBe(
      'on 2026-03-01 at most: a newer line replaces it that day',
    );
    // No other replacement can make a line current that this one replaced before it started.
    expect(currentText(line, known('2026-02-01'))).toBe(
      'never: a newer line replaces it from 2026-02-01, and it would start on 2026-03-01',
    );
    expect(standing(line, '2026-07-10', known('2026-05-01')).text).toBe(
      'Replaced on 2026-05-01 at the latest.',
    );
    // The line's own end says nothing of when the other one came.
    expect(standing(line, '2026-07-10', known('2026-06-01')).text).toBe(
      'Replaced on 2026-06-01 at the latest.',
    );
    // With the text unread, the same.
    const { startOf } = known('2026-05-01');
    expect(standing(line, '2026-04-15', { startOf }).text).toBe(
      'Current since 2026-03-01. It is current until 2026-05-01 at the latest: a newer line replaces it.',
    );
    expect(standing(line, '2026-02-15', { startOf }).text).toBe(
      'Not current yet. It starts on 2026-03-01. A newer line replaces it from 2026-05-01 at the latest.',
    );
  });

  it('claims no day that a second replacement, of unknown start, could make wrong', () => {
    const days = ['2026-01-01', '2026-02-01', '2026-03-01', '2026-04-01', '2026-05-01'];
    const by = [noteLoc(10, 'a1b2c3d4e5f6'), noteLoc(11, 'b2c3d4e5f6a1')];
    let checked = 0;
    for (const from of days)
      for (const own of [undefined, ...days.filter((d) => d > from)])
        for (const start of days)
          for (const hidden of days)
            for (const day of days)
              for (const read of [true, false]) {
                // As the server fills them in (contract 4.2).
                const first = start < hidden ? start : hidden;
                const to = own ?? first;
                const end = to < first ? to : first;
                const line = { valid: { from, to }, superseded_by: by };
                const raw = own ? `- [fact] @effective[${from},${own}) x` : `- [fact] x (${from})`;
                const known = {
                  raw: read ? raw : undefined,
                  startOf: (loc: NoteLoc) => (loc.line_id === by[0]?.line_id ? start : undefined),
                };
                const { state, text } = standing(line, day, known);
                const current = currentText(line, known);
                const at = `${from} own ${own ?? '-'} starts ${start}, ${hidden} on ${day}: ${text} / ${current}`;
                checked += 1;
                const never = /never|not going to be/;
                expect(never.test(`${current} ${text}`) && first >= from, at).toBe(false);
                // A day given plainly is the day; one given as the latest is no earlier.
                const claims = (said: string, pattern: RegExp, day: string) => {
                  const [, claimed, latest] = (never.test(said) ? null : pattern.exec(said)) ?? [];
                  if (claimed && latest) expect(claimed >= day, at).toBe(true);
                  else if (claimed) expect(claimed, at).toBe(day);
                };
                claims(text, /(?:Replaced on|replaces it from) ([\d-]+)( at the latest)?/, first);
                claims(current, /^(?:on|[\d-]+ until) ([\d-]+)( at )?/, end);
                // A plain last day in Time and the sentence above it agree on the day shown.
                const last = /^[\d-]+ until ([\d-]+)$/.exec(current)?.[1];
                if (last) expect(state === 'current', at).toBe(from <= day && day < last);
              }
    expect(checked).toBe(3750);
  });

  it('says when no date is known, when a line starts later, and when it is open', () => {
    expect(standing({}, '2026-12-23').state).toBe('undated');
    expect(standing({ valid: { from: '2027-01-01' } }, '2026-12-23')).toEqual({
      state: 'later',
      text: 'Not current yet. It starts on 2027-01-01.',
    });
    expect(standing({ valid: { from: '2026-11-20' } }, '2026-12-23').text).toBe(
      'Current since 2026-11-20.',
    );
  });

  it('writes today as a note does, in the reader’s own time zone', () => {
    expect(today(new Date(2026, 0, 5, 23, 59))).toBe('2026-01-05');
  });
});

describe('where evidence points', () => {
  it('reads each kind of locator, and each drift', () => {
    expect(locatorText('m14')).toBe('message 14');
    expect(locatorText('p.7')).toBe('page 7');
    expect(locatorText('2026-11-28')).toBe('dated 2026-11-28');
    expect(driftText('unresolved')).toMatch(/not available here/);
    expect(driftText('gone')).toMatch(/no longer exists/);
  });
});

describe('replacedLater', () => {
  const by = (id: string) => ({ vault: 'org', note: 'a.md', checksum: 'x', line_id: id });
  const raw = '- [decision] X #stated';
  const line = { valid: { from: '2026-12-01', to: '2027-01-14' }, superseded_by: [by('a')] };

  it('is the first day a line will be replaced, until that day', () => {
    expect(replacedLater(line, '2026-12-25', { raw })).toBe('2027-01-14');
    expect(replacedLater(line, '2027-01-13', { raw })).toBe('2027-01-14');
    expect(replacedLater(line, '2027-01-14', { raw })).toBeUndefined();
    expect(replacedLater({ valid: line.valid }, '2026-12-25', { raw })).toBeUndefined();
  });

  it('is not the end the line has of its own', () => {
    const own = '- [decision] @effective[2026-12-01,2027-01-14) X #stated';
    // Whether it was replaced already is not known, so no later day is claimed.
    expect(replacedLater(line, '2026-12-25', { raw: own })).toBeUndefined();
    const startOf = () => '2027-01-02';
    expect(replacedLater(line, '2026-12-25', { raw: own, startOf })).toBe('2027-01-02');
  });

  it('is never a day that has passed', () => {
    const cut = { ...line, valid: { from: '2026-12-01', to: '2026-12-20' } };
    const startOf = () => '2027-01-14';
    expect(replacedLater(cut, '2026-12-25', { raw, startOf })).toBeUndefined();
    // Nor without the text, where the end leaves the line no day and so is not its own.
    const never = { ...line, valid: { from: '2026-12-01', to: '2026-11-20' } };
    expect(replacedLater(never, '2026-12-25', { startOf })).toBeUndefined();
  });

  it('is undefined once one of several has started', () => {
    const valid = { from: '2026-12-01', to: '2026-12-20' };
    const two = { valid, superseded_by: [by('a'), by('b')] };
    const starts: Record<string, string> = { a: '2026-12-20', b: '2027-01-14' };
    const startOf = (loc: { line_id?: string }) => starts[loc.line_id ?? ''];
    expect(replacedLater(two, '2026-12-19', { raw, startOf })).toBe('2026-12-20');
    expect(replacedLater(two, '2026-12-25', { raw, startOf })).toBeUndefined();
  });
});
