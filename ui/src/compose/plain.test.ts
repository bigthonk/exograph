import { describe, expect, it } from 'vitest';

import { noteChange, replacementsIn, replaces, saysTheSame, titleIn } from './note-change';
import {
  draftText,
  oneLine,
  placeText,
  plainText,
  scopeOf,
  topicPath,
  topicProblem,
} from './plain';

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
  const read = (...lines: string[]) => ({ text: lines.join('\n'), complete: true });

  it('counts lines, so a moved line is no change and a repeated one is', () => {
    expect(noteChange(read('a', 'b'), read('b', '', 'a\r'))).toEqual({
      added: [],
      said: [],
      removed: [],
      complete: true,
    });
    expect(noteChange(read('a', 'b'), read('a', 'a'))).toMatchObject({
      added: ['a'],
      removed: ['b'],
    });
  });

  it('claims nothing a part it could not read may hold', () => {
    const part = (...lines: string[]) => ({ ...read(...lines), complete: false });
    // The later text stops early: what it lacks is not gone. What it holds is new.
    expect(noteChange(read('a', 'b'), part('a', 'c'))).toEqual({
      added: ['c'],
      said: ['c'],
      removed: [],
      complete: false,
    });
    // The earlier text stopped early: what it lacked is not new.
    expect(noteChange(part('a', 'c'), read('a', 'b'))).toEqual({
      added: [],
      said: [],
      removed: ['c'],
      complete: false,
    });
  });

  it('knows the draft’s own line, and a rival replacement', () => {
    const text = draftText('The launch is on Friday', TARGET);
    const mine = noteChange(read('a'), read('a', line(text, 'supersedes')));
    const raw = line(text, 'supersedes');
    expect(mine.said).toEqual([raw]);
    expect(saysTheSame(raw, 'supersedes', text)).toBe(true);
    expect(saysTheSame(raw, 'decision', text)).toBe(false);
    expect(replaces(raw, ID)).toBe(true);
    expect(replaces(raw, '000000000000')).toBe(false);
    // An example in a code fence replaces nothing.
    expect(replacementsIn(['# T', raw].join('\n'), ID)).toEqual([raw]);
    expect(replacementsIn(['# T', '```', raw, '```'].join('\n'), ID)).toEqual([]);
    const fenced = noteChange(read('a'), read('a', '```', raw, '```'));
    expect(fenced.added).toContain(raw);
    expect(fenced.said).toEqual([]);
  });

  it('finds a title however far down its heading is', () => {
    const far = [...Array.from({ length: 900 }, () => 'words'), '# Release calendar'];
    expect(titleIn(far.join('\n'), 'notes/launch.md')).toBe('Release calendar');
    expect(titleIn('words', 'notes/launch.md')).toBe('launch');
  });
});
