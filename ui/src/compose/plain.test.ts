import { describe, expect, it } from 'vitest';

import {
  linesSaying,
  noteChange,
  replacementsIn,
  replaces,
  saysTheSame,
  titleIn,
} from './note-change';
import {
  draftText,
  oneLine,
  placeText,
  plainText,
  scopeOf,
  topicPath,
  topicProblem,
} from './plain';

import type { Lines, ReadResult } from '../api/generated';
import { wholeNote } from './useComposer';

const ID = 'd7e2abc9b87a';
const TARGET = { title: 'Launch date', lineId: ID };
const line = (text: string, category = 'decision') =>
  `- [${category}] ${text} #stated (by:alice@1a2b3c4d 2026-12-18) (2026-12-18)`;

describe('a person’s words and the line that holds them', () => {
  it.each(['The launch is on Friday', 'The launch is on Friday.', 'Is it Friday?'])(
    'a correction of “%s” reads back as it was typed',
    (words) => {
      const text = draftText(words, TARGET);
      expect(text).toContain(`[[Launch date#^${ID}]]`);
      expect(plainText(line(text, 'supersedes'))).toBe(words);
    },
  );

  it('reads the server’s own form of a correction, and leaves other lines’ links alone', () => {
    expect(plainText(line(`It is Friday, replaces [[Launch date#^${ID}]]`, 'supersedes'))).toBe(
      'It is Friday',
    );
    const said = `This replaces [[Launch date#^${ID}]]`;
    expect(plainText(line(said, 'fact'))).toBe(said);
    expect(plainText(line(`[[Launch date#^${ID}]]`, 'supersedes'))).toBe(`[[Launch date#^${ID}]]`);
  });

  it('is one line, without characters nobody can see', () => {
    expect(oneLine(' The launch\r\n\tis\u200b on\u00a0Friday\n')).toBe('The launch is on Friday');
    expect(draftText('  ', TARGET)).toBe('');
  });
});

describe('topics', () => {
  it('make a path the server takes, or say why not', () => {
    expect(topicPath('Launch date')).toBe('notes/launch-date.md');
    expect(topicPath('../ -- Zürich: Q1/2 ')).toBe('notes/zürich-q1-2.md');
    expect(topicPath('発売日')).toBe('notes/発売日.md');
    expect(topicPath('plans/launch.md')).toBe('plans/launch.md');
    expect(topicPath('x'.repeat(300))).toBe(`notes/${'x'.repeat(80)}.md`);
    expect(topicProblem('?!')).toMatch(/letter or a digit/);
    expect(topicProblem('Launch [draft]')).toMatch(/Leave/);
    expect(topicProblem('')).toMatch(/Give it a topic/);
  });
});

describe('plain words for ids', () => {
  it('says who reads a vault and where in a source', () => {
    expect(scopeOf('org')).toBe('Shared with the whole organisation');
    expect(scopeOf('team/launch')).toBe('Shared with team launch');
    expect(scopeOf('person/alice')).toBe('Private to alice and assistants acting for them');
    expect([placeText('m4'), placeText('p.41'), placeText('2026-12-18')]).toEqual([
      'message 4',
      'page 41',
      '2026-12-18',
    ]);
  });
});

describe('what changed in a note', () => {
  const read = (...lines: string[]) => lines.join('\n');

  it('counts lines, so a moved line is no change and a repeated one is', () => {
    expect(noteChange(read('a', 'b'), read('b', '', 'a\r'))).toEqual({
      added: [],
      said: [],
      removed: [],
    });
    expect(noteChange(read('a', 'b'), read('a', 'a'))).toMatchObject({
      added: ['a'],
      removed: ['b'],
    });
  });

  it('knows the draft’s own line, and a rival replacement', () => {
    const text = draftText('The launch is on Friday', TARGET);
    const mine = noteChange(read('a'), read('a', line(text, 'supersedes')));
    const raw = line(text, 'supersedes');
    expect(mine.said).toEqual([raw]);
    expect(saysTheSame(raw, 'supersedes', text)).toBe(true);
    expect(saysTheSame(raw, 'decision', text)).toBe(false);
    expect(linesSaying(['# T', raw, '```', raw, '```'].join('\n'), 'supersedes', text)).toEqual([
      raw,
    ]);
    expect(linesSaying(raw, 'decision', text)).toEqual([]);
    expect(replaces(raw, ID)).toBe(true);
    expect(replaces(raw, '000000000000')).toBe(false);
    // An example in a code fence replaces nothing.
    expect(replacementsIn(['# T', raw].join('\n'), ID)).toEqual([raw]);
    expect(replacementsIn(['# T', '```', raw, '```'].join('\n'), ID)).toEqual([]);
    const fenced = noteChange(read('a'), read('a', '```', raw, '```'));
    expect(fenced.added).toContain(raw);
    expect(fenced.said).toEqual([]);
  });

  it('sees a line go into a code fence or out of it, though each line is still there', () => {
    const raw = line('The launch is on Friday');
    const example = read('# T', '```', raw, '```');
    const memory = read('# T', '```', '```', raw);
    expect(noteChange(example, memory)).toEqual({ added: [raw], removed: [raw], said: [raw] });
    expect(noteChange(memory, example)).toEqual({ added: [raw], removed: [raw], said: [] });
    const rival = line(draftText('The launch is on Monday', TARGET), 'supersedes');
    const { said } = noteChange(read('```', rival, '```'), read('```', '```', rival));
    expect(said.filter((l) => replaces(l, ID))).toEqual([rival]);
  });

  it('finds a title however far down its heading is', () => {
    const far = [...Array.from({ length: 900 }, () => 'words'), '# Release calendar'];
    expect(titleIn(far.join('\n'))).toBe('Release calendar');
    expect(titleIn('words')).toBeUndefined();
  });
});

describe('a note read whole', () => {
  const at = { vault: 'person/alice', note: 'notes/a.md', checksum: 'sha256:1' };
  const part = (lines: Lines, text: string, next?: Lines): ReadResult => ({
    loc: { ...at, lines },
    text,
    truncated: next !== undefined,
    ...(next ? { next } : {}),
  });
  const FIRST = part([1, 2], 'a\nb\n', [3, 5]);
  const reading = (...parts: object[]) => {
    const asked: Array<Lines | undefined> = [];
    const whole = wholeNote((lines) => {
      asked.push(lines);
      return Promise.resolve(parts[asked.length - 1] as ReadResult);
    });
    return { asked, whole };
  };

  it('is every part, each where the one before it ends', async () => {
    const { asked, whole } = reading(FIRST, part([3, 4], 'c\n\n', [5, 5]), part([5, 5], 'e'));
    expect(await whole).toEqual({ ...at, text: 'a\nb\nc\n\ne' });
    expect(asked).toEqual([undefined, [3, 5], [5, 5]]);
    expect(await reading({ loc: at, text: '', truncated: false }).whole).toEqual({
      ...at,
      text: '',
    });
  });

  it.each<[string, object[]]>([
    ['a first part that does not say what it is', [{ ...FIRST, loc: at }]],
    ['a first part from further down', [part([2, 3], 'b\nc\n')]],
    ['no way on', [{ ...FIRST, next: undefined }]],
    ['a way on that skips a line', [part([1, 2], 'a\nb\n', [4, 5])]],
    ['a part without its text', [FIRST, { ...part([3, 5], ''), text: undefined }]],
    ['a part with less text than it says', [FIRST, part([3, 5], 'c\n')]],
    ['a part without its last line', [FIRST, part([3, 5], 'c\nd\n')]],
    ['a last part that is empty', [FIRST, part([3, 4], 'c\nd\n', [5, 5]), part([5, 5], '')]],
    ['a part that goes back', [FIRST, part([3, 2], '', [3, 5]), part([3, 5], 'c\nd\ne')]],
    ['a part cut inside a line', [part([1, 2], 'a\nb', [3, 5]), part([3, 5], 'c\nd\ne')]],
    ['an end that names a way on', [{ ...FIRST, truncated: false }]],
    ['an end that names its lines only', [part([1, 2], 'a\nb\n')]],
    ['a last part that names a way on', [FIRST, { ...part([3, 5], 'c\nd\ne'), next: [6, 6] }]],
    ['a part that starts late', [FIRST, part([4, 5], 'd\ne\n')]],
    ['a part that ends early', [FIRST, part([3, 4], 'c\nd\n')]],
    ['a part that goes on to another end', [FIRST, part([3, 3], 'c\n', [4, 4])]],
    ['a part that does not say where it ends', [FIRST, { ...part([3, 5], 'c\nd\ne'), loc: at }]],
    [
      'a part of another note',
      [FIRST, { ...part([3, 5], 'c\nd\ne'), loc: { ...at, note: 'b.md', lines: [3, 5] } }],
    ],
    ['an answer that says nothing', [{}]],
  ])('is not %s', async (_, parts) => {
    await expect(reading(...parts).whole).rejects.toThrow(/The server/);
  });
});
