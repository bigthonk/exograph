import { describe, expect, it } from 'vitest';

import { folderTopics, topicDepth } from './depth';
import {
  all,
  HARBOR,
  line,
  note,
  OPTIONS,
  pointer,
  replacedBy,
  TOPICS,
  typed,
  VAULT,
} from './fixture';
import type { History, NoteRecord, Options } from './types';

const ANCHOR = `code://example.test/harbor/app/src/tide.rs`;
const anchor = (at: string, drift: 'none' | 'changed' | 'gone' | 'unresolved' = 'none') => ({
  anchor: `${ANCHOR}#${at}@${'a'.repeat(40)}`,
  line: 1,
  drift,
  basis: 'symbol' as const,
});
const cite = (target: string, resolved = true) => ({ target, resolved });

function depthOf(notes: NoteRecord[], extra: Partial<History> = {}, options?: Partial<Options>) {
  const history = { scope: { vault: VAULT, folder: null }, notes: all(...notes), ...extra };
  const topic = { id: 't', label: 't', vault: VAULT, notes: notes.map((n) => n.path) };
  return topicDepth([topic], history, { ...OPTIONS, ...options }).at(0);
}

describe('the example topics', () => {
  it('gives three measures, each explained and with its lines, and no total', () => {
    const [decisions] = topicDepth(TOPICS, HARBOR, OPTIONS);
    // c1 cites the same source by title, but c3 replaced it.
    expect(decisions?.breadth).toMatchObject({ value: 1, summary: '1 source and 0 code files' });
    expect(decisions?.continuity).toMatchObject({ value: 4, summary: '4 months with new lines' });
    expect(decisions?.questions).toMatchObject({ value: 1, summary: '1 open question' });
    expect(decisions?.questions.evidence.map((e) => e.line)).toEqual(['r1']);
    expect(Object.keys(decisions ?? {}).sort()).toEqual([
      'breadth',
      'continuity',
      'id',
      'label',
      'questions',
    ]);
  });
});

describe('breadth', () => {
  it('counts a source once, however often and by whatever name it is cited', () => {
    const sources = [{ vault: VAULT, path: 'sources/call.md', title: 'The call' }];
    const names = ['The call', 'sources/call.md', 'sources/call', 'call'];
    const lines = names.map((name, i) =>
      line(`l${String(i)}`, '2026-01-01', { sources: [cite(name)] }),
    );
    const known = depthOf([note('n.md', lines)], { sources })?.breadth;
    expect(known).toMatchObject({ value: 1 });
    expect(known?.explanation).toContain('A source counts once');
    // Without the list of sources nobody can tell, and that is said.
    expect(depthOf([note('n.md', lines)])?.breadth.explanation).toContain(
      'one cited by two names counts twice',
    );
  });

  it('counts a code file once, and none that is gone or not here', () => {
    const lines = [
      line('a', '2026-01-01', { anchors: [anchor('rise'), anchor('fall', 'changed')] }),
      line('b', '2026-01-01', {
        anchors: [{ ...anchor('x', 'gone'), anchor: `${ANCHOR}x@${'b'.repeat(40)}` }],
      }),
      line('c', '2026-01-01', {
        anchors: [{ ...anchor('y', 'unresolved'), anchor: `${ANCHOR}y@${'b'.repeat(40)}` }],
      }),
    ];
    expect(depthOf([note('n.md', lines)])?.breadth).toMatchObject({
      summary: '0 sources and 1 code file',
      evidence: [{ line: 'a' }],
    });
  });

  it('leaves out a source that is not there, and lines that no longer hold', () => {
    const lines = [
      line('a', '2026-01-01', { sources: [cite('Missing', false)] }),
      line('b', '2026-01-01', { sources: [cite('Old')], ...replacedBy('n.md', 'a') }),
      line('c', '2026-01-01', {
        sources: [cite('Ended')],
        valid: { from: '2026-01-01', to: '2026-02-01' },
      }),
    ];
    expect(depthOf([note('n.md', lines)])?.breadth.value).toBe(0);
  });
});

describe('continuity', () => {
  it('is the months the server recorded, with no price on the ones between', () => {
    const lines = [
      line('a', '2024-01-05'),
      line('b', '2024-01-20'),
      line('c', '2026-12-01', { date: '2020-01-01' }),
      typed(line('d', '2019-01-01')),
    ];
    expect(depthOf([note('n.md', lines)])?.continuity).toMatchObject({
      value: 2,
      explanation: expect.stringMatching(
        /from 2024-01-05 to 2026-12-01.*not held against.*1 line has no such record/,
      ) as string,
    });
  });

  it('is not known, rather than zero, when no record says', () => {
    const only = [note('n.md', [typed(line('a', '2024-01-05'))])];
    expect(depthOf(only)?.continuity).toMatchObject({ value: null, summary: 'Not known' });
  });
});

describe('open questions', () => {
  const objection = (extra = {}) =>
    line('x', '2026-02-05', {
      category: 'contradiction',
      pointers: [pointer('contradicts', 'n', 'c')],
      ...extra,
    });

  it('counts an objection until one stated line replaced both sides', () => {
    const count = (...lines: ReturnType<typeof line>[]) =>
      depthOf([note('n.md', lines)])?.questions.value;
    const end = line('s', '2026-03-05', { category: 'supersedes' });
    const both = replacedBy('n.md', 's');
    expect(count(line('c', '2026-01-05'), objection())).toBe(1);
    expect(count(line('c', '2026-01-05'), objection(both), end)).toBe(1);
    expect(count(line('c', '2026-01-05', both), objection(both), end)).toBe(0);
    // An objection to two lines is open while either of them is.
    const two = objection({
      pointers: [pointer('contradicts', 'n', 'c'), pointer('contradicts', 'n', 'd')],
      ...both,
    });
    expect(count(line('c', '2026-01-05', both), line('d', '2026-01-05'), two, end)).toBe(1);
  });

  it('says none on record only when everything was read', () => {
    const notes = [note('n.md', [line('a', '2026-01-01')])];
    expect(depthOf(notes)?.questions.summary).toBe('None on record');
    const part = depthOf(notes, { notes: { records: notes, complete: false } });
    expect(part?.questions.summary).toBe('None in what was read');
    expect(part?.continuity.summary).toBe('1 month with new lines in what was read');
    // More reading can settle an objection too, so there is no "at least".
    const open = [note('n.md', [line('c', '2026-01-05'), objection()])];
    const some = depthOf(open, { notes: { records: open, complete: false } });
    expect(some?.questions.summary).toBe('1 open question in what was read');
  });
});

describe('topics', () => {
  it('come from the top folders, one for each vault', () => {
    const notes = [
      note('a/x.md', []),
      note('a/b/y.md', []),
      note('top.md', []),
      note('a/z.md', [], 'org'),
    ];
    expect(folderTopics(notes).map((t) => [t.vault, t.label, t.notes])).toEqual([
      ['org', 'a', ['a/z.md']],
      [VAULT, 'a', ['a/x.md', 'a/b/y.md']],
    ]);
  });

  it('keep to the scope, whatever other notes were given', () => {
    const scope = { vault: VAULT, folder: 'decisions' };
    expect(topicDepth(TOPICS, { ...HARBOR, scope }, OPTIONS).map((t) => t.id)).toEqual([
      'decisions',
    ]);
  });

  it('leave out a topic with nothing the viewer can read', () => {
    expect(
      depthOf([note('n.md', [line('a', '2026-01-01')])], {}, { readable: [] }),
    ).toBeUndefined();
  });
});
