import { describe, expect, it } from 'vitest';

import type { Loaded } from '../load';
import { harborRead, REFUNDS, SHIPPING, VAULT as HARBOR_VAULT } from '../testing';
import { textByLine } from '../../provenance';
import { DAY, LOOP, SESSIONS, VAULT, noteOf, reading, type Line } from './testing';
import { findThemes } from './themes';

const themesOf = (loaded: Loaded, excluded: string[] = [], day = DAY) =>
  findThemes(loaded, { day, excluded });
const keys = (loaded: Loaded, excluded: string[] = []) =>
  themesOf(loaded, excluded).themes.map((theme) => theme.key);

/** A line of a person about `text`, on a day of March, with a session of that day as source. */
const said = (text: string, day: number, source = `Session ${String(day)}`): string => {
  const date = `2026-03-${String(day).padStart(2, '0')}`;
  return `[fact] ${text} #stated (by:noor ${date}) src:[[${source}]] (${date})`;
};

describe('a theme repeated from independent sessions', () => {
  const [theme, ...others] = themesOf(reading(SESSIONS)).themes;

  it('is found across notes, days and sources, and nothing else is', () => {
    expect(others).toEqual([]);
    expect(theme).toMatchObject({
      key: 'frost',
      label: 'frost',
      days: 4,
      first: '2026-02-02',
      last: '2026-03-05',
      lines: 4,
      repeats: 0,
    });
  });

  it('shows each source with its line, newest first', () => {
    expect(theme?.occasions.map(({ day, origin }) => [day, origin.kind])).toEqual([
      ['2026-03-05', 'source'],
      ['2026-02-20', 'source'],
      ['2026-02-11', 'person'],
      ['2026-02-02', 'source'],
    ]);
    expect(theme?.occasions[0]?.lines).toEqual([
      expect.objectContaining({
        vault: VAULT,
        note: 'notes/Budget.md',
        words: 'The insurer does not pay for frost damage',
      }),
    ]);
  });
});

describe('what does not make a theme', () => {
  it('a bot loop, with or without a log of its own to cite for each run', () => {
    const { themes, repeats, lines } = themesOf(reading(LOOP));
    expect(themes).toEqual([]);
    expect(lines).toBe(24);
    // The nightly lines are told as repeats, not dropped without a word.
    const nightly = { lines: 12, first: '2026-03-01', last: '2026-03-12' };
    expect(repeats).toEqual([expect.objectContaining(nightly), expect.objectContaining(nightly)]);
  });

  it('a log whose lines differ in a number and an outcome', () => {
    const outcomes = ['passed', 'failed', 'hung', 'skipped'];
    const lines = Array.from({ length: 8 }, (_, i) =>
      said(
        `Nightly build ${String(400 + i)} ${outcomes[i % 4] ?? ''} with ${String(i)} warnings`,
        i + 1,
      ),
    );
    const { themes, repeats } = themesOf(reading({ Build: lines }));
    expect(themes).toEqual([]);
    expect(repeats).toEqual([expect.objectContaining({ lines: 8 })]);
  });

  it('but short lines that share a subject are not taken for a repeat', () => {
    const { repeats } = themesOf(
      reading({
        A: [
          said('Pump A rusted in salty water', 1),
          said('Bronze pumps like salty water', 1),
          said('Which pump survives salty water?', 1),
        ],
      }),
    );
    expect(repeats).toEqual([]);
  });

  it('an agent that says it in new words every day, citing nothing', () => {
    const lines = [
      'The pump runs hot at night',
      'Somebody oiled the pump, noise is gone',
      'Pump filter looks clogged by leaves',
      'A spare pump would cost less than repairs',
    ].map((text, i) => `[fact] ${text} #inferred (by:scout 2026-03-0${String(i + 1)})`);
    expect(keys(reading({ Pump: lines }))).toEqual([]);
    // The same words from a person on separate days are a person coming back to it.
    const person = lines.map((line) => line.replace('by:scout', 'by:noor'));
    expect(keys(reading({ Pump: person }))).toEqual(['pump']);
  });

  it('an agent that gives a person’s word for it, always from the same place', () => {
    const lines = [
      'The pump runs hot at night',
      'Pump filter looks clogged',
      'Somebody oiled the pump',
    ];
    const fiat = (where: (i: number) => string) =>
      reading({
        Pump: lines.map(
          (text, i) =>
            `[fact] ${text} #stated (by:scout 2026-03-0${String(i + 1)}) (unsourced - owner fiat, ${where(i)})`,
        ),
      });
    expect(keys(fiat(() => 'a call'))).toEqual([]);
    expect(keys(fiat((i) => `call ${String(i)}`))).toEqual(['pump']);
  });

  it('lines that name no writer: they are one source, and are not called an agent’s', () => {
    const lines = ['The pump runs hot', 'Pump filter looks clogged', 'Somebody oiled the pump'].map(
      (text, i) => `[fact] ${text} #stated (2026-03-0${String(i + 1)})`,
    );
    expect(keys(reading({ Pump: lines }))).toEqual([]);
    const [theme] = themesOf(
      reading({ Pump: [...lines, said('Pump seal', 4), said('Pump house', 5)] }),
    ).themes;
    expect(theme?.occasions.map(({ origin }) => origin.kind)).toEqual([
      'source',
      'source',
      'unnamed',
    ]);
  });

  it('one source cited for a week, in several notes', () => {
    const lines = [
      'Pump is loud',
      'Order a pump seal',
      'Neighbours heard the pump',
      'Pump house roof leaks',
    ];
    const cited = (source: (i: number) => string) =>
      reading({
        One: lines.slice(0, 2).map((text, i) => said(text, i + 1, source(i))),
        Two: lines.slice(2).map((text, i) => said(text, i + 3, source(i + 2))),
      });
    expect(keys(cited(() => 'Session 1'))).toEqual([]);
    // Its title and its path are one source too.
    expect(keys(cited((i) => (i % 2 ? 'Session 1' : 'sources/meetings/session-1.md')))).toEqual([]);
    expect(keys(cited((i) => `Session ${String(i)}`))).toEqual(['pump']);
  });

  it('copies of one line in other notes', () => {
    const copy = 'Frost nets go up in April';
    expect(
      keys(
        reading({ A: [said(copy, 1)], B: [said(copy, 2)], C: [said(copy, 3)], D: [said(copy, 4)] }),
      ),
    ).toEqual([]);
  });

  it('two days, however many sources', () => {
    expect(
      keys(
        reading({
          A: [
            said('Frost took the plums', 1, 'A'),
            said('Heaters against frost', 1, 'B'),
            said('Frost alarm is broken', 2, 'C'),
            said('Nobody saw the frost coming', 2, 'D'),
          ],
        }),
      ),
    ).toEqual([]);
  });

  it('a source that is not there: the line counts for its writer', () => {
    const lines = ['Pump is loud', 'Order a pump seal', 'Pump house roof leaks'].map(
      (text, i) =>
        `[fact] ${text} #stated (by:scout 2026-03-0${String(i + 1)}) src:[[Lost ${String(i)}]]`,
    );
    expect(keys(reading({ A: lines }))).toEqual([]);
  });

  it('a person who cites one source that is not there, again and again', () => {
    const lost = (source: (i: number) => string) =>
      reading({
        A: ['Pump runs hot at night', 'Replace the pump filter', 'Neighbours heard the pump'].map(
          (text, i) => said(text, i + 1, source(i)),
        ),
      });
    expect(keys(lost(() => 'Lost test'))).toEqual([]);
    const [theme] = themesOf(lost((i) => `Lost test ${String(i)}`)).themes;
    expect(theme?.occasions.map(({ origin }) => origin.kind)).toEqual(['lost', 'lost', 'lost']);
  });

  it('a source that one line finds and another does not: it is one source', () => {
    const lines = [
      said('Pump runs hot at night', 1, 'Lost test'),
      said('Replace the pump filter', 2, 'sources/lost-test.md'),
      said('Neighbours heard the pump', 3),
    ];
    expect(keys(reading({ A: lines }))).toEqual([]);
  });

  it('a person’s name, or the name of the project', () => {
    const about = (word: string) =>
      reading({
        A: [
          said(`${word} likes plums`, 1),
          said(`Ladders belong to ${word}`, 2),
          said(`${word} closes at noon`, 3),
          said('Unrelated line', 4),
        ].map((line) => line.replace('by:noor', 'by:scout')),
        // Noor is known as a writer from a line without a word that could be a topic.
        B: [said('Done', 5)],
      });
    expect(keys(about('Noor'))).toEqual([]);
    expect(keys(about('Orchard'))).toEqual([]);
    expect(keys(about('Plumcot'))).toEqual(['plumcot']);
  });

  it('a line without a day', () => {
    const found = themesOf(
      reading({
        A: [
          said('Frost took the plums', 1),
          said('Heaters against frost', 2),
          '[fact] Frost alarm is broken #stated src:[[Session 9]]',
          '[fact] Nobody saw the frost coming #stated src:[[Session 8]] (2026-02)',
        ],
      }),
    );
    expect(found.themes).toEqual([]);
    expect(found.undated).toBe(2);
  });

  it('and such a line does not make a word common either', () => {
    const vowels = 'aeiou';
    const odd = (i: number) => `gr${vowels[i % 5] ?? ''}b${vowels[Math.floor(i / 5)] ?? ''}k`;
    const found = themesOf(
      reading({
        A: [
          said('Frost took the plums', 1),
          said('Heaters stand ready against frost', 2),
          said('Nobody saw the frost coming', 3),
          ...Array.from(
            { length: 24 },
            (_, i) => `[fact] ${odd(i)} ${i % 2 ? 'frost' : 'rain'} #stated`,
          ),
        ],
      }),
    );
    expect(found).toMatchObject({ common: [], undated: 24, themes: [{ key: 'frost', lines: 3 }] });
  });
});

describe('a sparse project', () => {
  it('has no theme, and says how little there is', () => {
    expect(themesOf(reading({ A: [said('Frost took the plums', 1)] }))).toMatchObject({
      themes: [],
      repeats: [],
      lines: 1,
      days: 1,
    });
    expect(themesOf(reading({}))).toMatchObject({ themes: [], lines: 0, days: 0 });
  });

  it('is what the captured Harbor project is: two meetings and a call make no theme', () => {
    const notes = [REFUNDS, SHIPPING].map((path) => {
      const read = harborRead(path);
      return {
        vault: HARBOR_VAULT,
        path,
        title: path,
        lines: read.lines ?? [],
        text: textByLine(read),
      };
    });
    const loaded = { ...reading({}), scope: { vault: HARBOR_VAULT, folder: null }, notes };
    expect(themesOf(loaded, [], '2026-03-11').themes).toEqual([]);
  });
});

describe('grouping', () => {
  it('names topics of the same lines as one theme, by the phrase where that is as common', () => {
    const [theme, ...others] = themesOf(
      reading({
        A: [
          said('Raise the water levy', 1),
          said('The water levy hurts small growers', 2),
          said('Council votes on a water levy', 3),
        ],
      }),
    ).themes;
    expect(others).toEqual([]);
    expect(theme?.label).toBe('water levy');
    expect(theme?.also).toEqual(['levy', 'water']);
    expect(theme?.near).toEqual(['levy', 'water']);
  });

  it('keeps two themes apart that share a line', () => {
    expect(
      keys(
        reading({
          A: [
            said('Frost took the plums', 1),
            said('Heaters against frost', 2),
            said('Frost broke a pump', 3),
            said('Pump is loud', 4),
            said('Order a new pump seal', 5),
          ],
        }),
      ).sort(),
    ).toEqual(['frost', 'pump']);
  });

  it('keeps a theme apart that shares one line with each of two others', () => {
    const found = themesOf(
      reading({
        A: [
          said('Frost damages water pipes', 1),
          said('Protect seedlings from frost', 2),
          said('Overnight frost forecast', 3),
          said('Pump moves water', 4),
          said('Replace pump seal', 5),
          said('Pump motor overheats', 6),
          said('Water rates increased', 7),
        ],
      }),
    ).themes;
    expect(found.map((theme) => theme.key).sort()).toEqual(['frost', 'pump', 'water']);
    expect(found.flatMap((theme) => theme.also)).toEqual([]);
  });

  it('takes no repeat for a new day, though it cites a new source', () => {
    const twoDays = [
      said('Frost took the plums', 1),
      said('Heaters against frost', 1),
      said('Frost alarm is broken', 2),
    ];
    const copy = said('Heaters against frost', 9);
    expect(keys(reading({ A: [copy, ...twoDays] }))).toEqual([]);
  });

  it('counts an echo of the same day as the meeting it repeats', () => {
    const loaded = reading({
      A: [
        '[fact] Frost took the plums #inferred (by:scout 2026-03-02)',
        said('Frost took the plums', 2),
        said('Heaters against frost', 3),
        said('Frost alarm is broken', 4),
      ],
    });
    expect(themesOf(loaded).themes[0]).toMatchObject({
      key: 'frost',
      days: 3,
      lines: 3,
      repeats: 1,
    });
    // The agent that echoes it is no source beside it.
    expect(themesOf(loaded).themes[0]?.occasions).toHaveLength(3);
  });

  describe('copies of one day, whichever note is listed first', () => {
    const line = (text: string, day: number, rest: string, by = 'noor') =>
      `[fact] ${text} #stated (by:${by} 2026-03-0${String(day)}) ${rest} (2026-03-0${String(day)})`;
    /** The themes with the two copies in notes A and B, then in B and A. */
    const bothWays = (one: string, two: string, rest: readonly string[]) =>
      [
        { A: [one], B: [two], C: rest },
        { A: [two], B: [one], C: rest },
      ].map((notes) => themesOf(reading(notes)).themes);

    it('counts what each copy cites on that day, with the line that cites it', () => {
      const alpha = line('Pump rattles', 1, 'src:[[Alpha]]');
      const beta = line('Pump rattles', 1, 'src:[[Beta]]');
      const gamma = line('Pump motor overheats', 3, 'src:[[Gamma]]');
      // Beta is on the first day already, so its line of the second day is no new source.
      const again = line('Replace the pump filter', 2, 'src:[[Beta]]');
      expect(bothWays(alpha, beta, [again, gamma])).toEqual([[], []]);

      const delta = line('Replace the pump filter', 2, 'src:[[Delta]]');
      const shown = bothWays(alpha, beta, [delta, gamma]).map(([theme]) => ({
        key: theme?.key,
        days: theme?.days,
        first: theme?.occasions
          .filter(({ day }) => day === '2026-03-01')
          .map(({ origin, lines }) => [
            'title' in origin ? origin.title : origin.kind,
            lines.map(({ title }) => title),
          ]),
      }));
      const as = (first: unknown) => ({ key: 'pump', days: 3, first });
      expect(shown).toEqual([
        as([
          ['Alpha', ['A']],
          ['Beta', ['B']],
        ]),
        as([
          ['Alpha', ['B']],
          ['Beta', ['A']],
        ]),
      ]);
    });

    it('counts a copy only for a topic that it has itself', () => {
      // The second line is like the first and does not say "alarm", so Beta says that anew.
      const notes = {
        A: [line('Alarm rattles all night by the old orchard gate', 1, 'src:[[Alpha]]')],
        B: [line('It rattles all night by the old orchard gate', 1, 'src:[[Beta]]')],
        C: [
          line('Replace the alarm battery', 2, 'src:[[Beta]]'),
          line('False alarm again', 3, 'src:[[Gamma]]'),
        ],
      };
      const [theme] = themesOf(reading(notes)).themes;
      expect(theme).toMatchObject({ key: 'alarm', days: 3, repeats: 1 });
      expect(theme?.occasions).toHaveLength(3);
    });

    describe('a source that had the topic among copies is not new the next day', () => {
      const SAME = 'rattles all night by the old orchard gate';
      const at = (day: number) => ({
        // Beta says "alarm" on this day. The other lines are like it, with and without the
        // word, and in order of their words come before and after it.
        beta: line(`The alarm ${SAME}`, day, 'src:[[Beta]]'),
        copies: [
          line(`Alarm ${SAME}`, day, 'src:[[Alpha]]'),
          line(`It ${SAME}`, day, 'src:[[Beta]]'),
          line(`Again ${SAME}`, day, 'src:[[Beta]]'),
          line(`Again it ${SAME}`, day, 'src:[[Alpha]]'),
          line(`Alarm ${SAME}`, day, ''),
        ],
      });
      const next = (day: number, source: string) => [
        line('Replace the alarm battery', day + 1, `src:[[${source}]]`),
        line('False alarm again', day + 2, 'src:[[Gamma]]'),
      ];
      /** Every choice of the copies, each with the first line before and after them. */
      const choices = (day: number) => {
        const { beta, copies } = at(day);
        return Array.from({ length: 2 ** copies.length }, (_, bits) =>
          copies.filter((_copy, i) => (bits >> i) % 2 === 1),
        ).flatMap((some) => [
          { A: [beta], B: some },
          { A: some, B: [beta] },
          { A: [...some].reverse(), B: [beta] },
        ]);
      };
      const alarms = (notes: Record<string, string[]>) =>
        themesOf(reading(notes)).themes.filter(({ key, also }) => [key, ...also].includes('alarm'));

      it.each([
        ['on the first day', 1, []],
        // The group then starts with a line that does not say "alarm".
        ['a day after a line like them without it', 2, [line(`It ${SAME}`, 1, 'src:[[Alpha]]')]],
        ['a day after Beta said it without the word', 2, [line(`It ${SAME}`, 1, 'src:[[Beta]]')]],
      ])('%s', (_, day, before) => {
        for (const notes of choices(day)) {
          expect(alarms({ ...notes, C: before, D: next(day, 'Beta') })).toEqual([]);
          // With a source of its own, the same line makes it three days.
          const [theme, ...more] = alarms({ ...notes, C: before, D: next(day, 'Delta') });
          expect(more).toEqual([]);
          expect(theme).toMatchObject({ days: 3, lines: 3, first: `2026-03-0${String(day)}` });
          const lines = theme?.occasions.flatMap((occasion) => occasion.lines) ?? [];
          expect(lines.filter(({ words }) => !/alarm/i.test(words))).toEqual([]);
        }
      });

      it('nor is one that was not found when it had the topic', () => {
        const notes = {
          A: [
            line(`The alarm ${SAME}`, 1, 'src:[[Lost test]]'),
            line(`Alarm ${SAME}`, 1, 'src:[[Alpha]]'),
          ],
          D: next(1, 'sources/lost-test.md'),
        };
        expect(alarms(notes)).toEqual([]);
      });

      it('but a repeat on a later day is no line of its own, so the next one is', () => {
        const notes = {
          A: [line(`Alarm ${SAME}`, 1, 'src:[[Alpha]]')],
          B: [at(2).beta],
          D: next(2, 'Beta'),
        };
        expect(alarms(notes)[0]?.occasions.map(({ day }) => day)).toEqual([
          '2026-03-04',
          '2026-03-03',
          '2026-03-01',
        ]);
      });
    });

    it('dates a source by its first line, though a group that began earlier has it later', () => {
      const like = 'rattles all night by the old orchard gate';
      const lines = [
        line(`It ${like}`, 1, 'src:[[Alpha]]'),
        line('Replace the alarm battery', 2, 'src:[[Beta]]'),
        line('Alarm is off at last', 2, 'src:[[Delta]]'),
        line('False alarm again', 3, 'src:[[Gamma]]'),
        line(`Alarm ${like}`, 4, 'src:[[Beta]]'),
      ];
      expect(keys(reading({ A: lines }))).toEqual([]);
      const more = line('Test every alarm monthly', 5, 'src:[[Epsilon]]');
      const [theme] = themesOf(reading({ A: [...lines, more] })).themes;
      expect(theme).toMatchObject({ key: 'alarm', days: 3 });
      expect(
        theme?.occasions.map(({ day, origin }) => ['title' in origin && origin.title, day]),
      ).toEqual([
        ['Epsilon', '2026-03-05'],
        ['Gamma', '2026-03-03'],
        ['Beta', '2026-03-02'],
        ['Delta', '2026-03-02'],
      ]);
    });

    it('takes the same one of two wordings to hold later lines against', () => {
      // The line of the second day is like the first wording and not like the second.
      const [one, two] = bothWays(
        line('Pump rattles loudly near orchard gate', 1, 'src:[[Alpha]]'),
        line('Pump rattles loudly near orchard barn', 1, 'src:[[Alpha]]'),
        [
          line('Pump rattles loudly near gate again', 2, 'src:[[Beta]]'),
          line('Buy another pump', 3, 'src:[[Gamma]]'),
        ],
      ).map((themes) => themes.map(({ key, days, lines }) => ({ key, days, lines })));
      expect(one).toEqual(two);
    });

    it('puts a line with the first group it is like, whatever later lines say', () => {
      // The third line is like both before it, which are not like each other.
      const lines = [
        line('Pump rattles loudly near orchard gate', 1, 'src:[[Alpha]]'),
        line('Pump rattles loudly near alarm barn', 2, 'src:[[Beta]]'),
        line('Pump rattles loudly near orchard alarm', 3, 'src:[[Gamma]]'),
        line('False alarm again', 4, 'src:[[Delta]]'),
      ];
      const later = ['Prune the orchard', 'Fence round the orchard', 'Orchard map is lost'].map(
        (text) => line(text, 5, 'src:[[Epsilon]]'),
      );
      const alarmDays = (notes: Record<string, string[]>) =>
        themesOf(reading(notes)).themes.find(({ key }) => key === 'alarm')?.days;
      expect(alarmDays({ A: lines })).toBe(3);
      expect(alarmDays({ A: lines, B: later })).toBe(3);
    });

    it('counts who wrote each copy, where neither cites a source', () => {
      const own = (text: string, day: number, by: string) =>
        line(text, day, '', by).replace('#stated', '#inferred');
      const rest = [
        own('Replace the pump filter', 2, 'quill'),
        line('Pump motor overheats', 3, 'src:[[Gamma]]'),
      ];
      expect(
        bothWays(own('Pump rattles', 1, 'scout'), own('Pump rattles', 1, 'quill'), rest),
      ).toEqual([[], []]);
    });

    it('takes the same one of two wordings to stand for both', () => {
      const rest = [
        line('Replace the valve filter', 2, 'src:[[Beta]]'),
        line('Old valve overheats', 3, 'src:[[Gamma]]'),
      ];
      const [one, two] = bothWays(
        line('Orchard pump rattles loudly by night valve', 1, 'src:[[Alpha]]'),
        line('Orchard pump rattles loudly by night again', 1, 'src:[[Alpha]]'),
        rest,
      ).map((themes) => themes.map(({ key, days, lines }) => ({ key, days, lines })));
      expect(one).toEqual(two);
    });
  });

  it('leaves out a word that most lines of a larger project have, and says so', () => {
    const words =
      'ash bean corn dill elder fig gourd hazel iris jute kale leek mint nettle oat pea'.split(' ');
    const lines = Array.from({ length: 48 }, (_, i) =>
      said(
        `und ${words[i % 16] ?? ''} ${words[(i * 5 + 3 + (i >> 4)) % 16] ?? ''} row${String(i % 9)}`,
        (i % 9) + 1,
      ),
    );
    const found = themesOf(reading({ A: lines }));
    expect(found.common).toContain('und');
    expect(found.themes.map((theme) => theme.key)).not.toContain('und');
  });

  it('takes a word such as constructor as any other', () => {
    expect(
      keys(
        reading({
          A: [
            said('Constructor is slow', 1),
            said('Split the constructor', 2),
            said('Constructor leaks memory', 3),
          ],
        }),
      ),
    ).toEqual(['constructor']);
  });
});

describe('what a person and the view leave out', () => {
  it('an excluded topic takes its lines with it, so no other word of them comes up instead', () => {
    const loaded = reading({
      A: [
        said('Raise the water levy', 1),
        said('The water levy hurts small growers', 2),
        said('Council votes on a water levy', 3),
      ],
    });
    expect(keys(loaded, ['water levy'])).toEqual([]);
    expect(themesOf(loaded, ['levy'])).toMatchObject({ lines: 0, excluded: 3, repeats: [] });
  });

  it('a line written down or said after the day shown', () => {
    const loaded = reading(SESSIONS);
    expect(themesOf(loaded, [], '2026-02-20').themes[0]).toMatchObject({
      days: 3,
      last: '2026-02-20',
    });
    expect(themesOf(loaded, [], '2026-02-19').themes).toEqual([]);
  });

  it('a note outside the project, and a source', () => {
    const loaded = reading(SESSIONS);
    const elsewhere = {
      ...loaded,
      notes: loaded.notes.map((n) => ({ ...n, vault: 'team/other' })),
    };
    expect(themesOf(elsewhere).lines).toBe(0);
    const folder = { ...loaded, scope: { vault: VAULT, folder: 'plans' } };
    expect(themesOf(folder).lines).toBe(0);
    const source = { ...noteOf('S', [said('Frost', 1)]), path: 'sources/s.md' };
    expect(themesOf({ ...loaded, notes: [source] }).lines).toBe(0);
  });

  it('gives the same answer whatever the order of the notes', () => {
    const loaded = reading({ ...SESSIONS, ...LOOP });
    const turned = { ...loaded, notes: [...loaded.notes].reverse() };
    expect(themesOf(turned)).toEqual(themesOf(loaded));
  });

  it('marks a line that a newer one replaced, and still counts it as history', () => {
    const lines: Line[] = [
      [said('Frost nets cost 200', 1), { replacedBy: ['A:2'] }],
      said('Buy frost nets on credit', 2),
      said('Frost alarm is broken', 3),
    ];
    const [theme] = themesOf(reading({ A: lines })).themes;
    expect(theme?.occasions.map(({ lines: [line] }) => line?.replaced)).toEqual([
      false,
      false,
      true,
    ]);
  });
});
