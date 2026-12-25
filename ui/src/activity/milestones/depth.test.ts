import { describe, expect, it } from 'vitest';

import { folderTopics, topicDepth } from './depth';
import {
  all,
  link,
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
    const names = ['The call', 'sources/call.md', 'call'];
    const lines = names.map((name, i) =>
      line(`l${String(i)}`, '2026-01-01', { sources: [cite(name)] }),
    );
    const edges = lines.map(({ loc }) =>
      link(['n.md', loc.line_id ?? ''], ['sources/call.md'], { name: 'src' }),
    );
    const known = depthOf([note('n.md', lines)], { links: all(...edges) })?.breadth;
    expect(known).toMatchObject({ value: 1 });
    expect(known?.explanation).toContain('A source counts once');
    // Without all of the links nobody can tell, and that is said. No name stands in for them.
    const partial = { records: edges.slice(1), complete: false };
    const part = depthOf([note('n.md', lines)], { links: partial })?.breadth;
    expect(part).toMatchObject({ value: 1, summary: '1 source and 0 code files in what was read' });
    expect(part?.explanation).toContain('there may be more');
    expect(depthOf([note('n.md', lines)])?.breadth).toMatchObject({
      value: null,
      summary: '0 code files, sources not looked at',
      evidence: [],
    });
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
    expect(depthOf([note('n.md', lines)], { links: all() })?.breadth).toMatchObject({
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
    const links = all(
      link(['n.md', 'b'], ['sources/old.md'], { name: 'src' }),
      link(['n.md', 'c'], ['sources/ended.md'], { name: 'src' }),
    );
    expect(depthOf([note('n.md', lines)], { links })?.breadth.value).toBe(0);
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

  const against = (...ids: string[]) =>
    all(...ids.map((id) => link(['n.md', 'x'], ['n.md', id], { name: 'contradicts' })));
  const end = line('s', '2026-03-05', { category: 'supersedes' });
  const both = replacedBy('n.md', 's');

  it('counts an objection until one stated line replaced both sides', () => {
    const count = (...lines: ReturnType<typeof line>[]) =>
      depthOf([note('n.md', lines)], { links: against('c') })?.questions.value;
    expect(count(line('c', '2026-01-05'), objection())).toBe(1);
    expect(count(line('c', '2026-01-05'), objection(both), end)).toBe(1);
    expect(count(line('c', '2026-01-05', both), objection(both), end)).toBe(0);
    // An objection to two lines is open while either of them is.
    const two = objection({
      pointers: [pointer('contradicts', 'n', 'c'), pointer('contradicts', 'n', 'd')],
      ...both,
    });
    const lines = [line('c', '2026-01-05', both), line('d', '2026-01-05'), two, end];
    const twice = depthOf([note('n.md', lines)], { links: against('c', 'd') });
    expect(twice?.questions).toMatchObject({ value: 1, summary: '1 open question' });
  });

  it('is not checked while a step between a side and what replaced it was not read', () => {
    const chained = [line('c', '2026-01-05', replacedBy('m.md', 'm')), objection(both), end];
    const step = note('m.md', [line('m', '2026-02-20', both)]);
    const of = (...more: NoteRecord[]) =>
      depthOf([note('n.md', chained), ...more], { links: against('c') });
    expect(of()?.questions.summary).toBe('None found, 1 not checked');
    expect(of(step)?.questions.summary).toBe('None on record');
    // The same from the objection's side.
    const turned = [line('c', '2026-01-05', both), objection(replacedBy('m.md', 'm')), end];
    const other = depthOf([note('n.md', turned)], { links: against('c') });
    expect(other?.questions.summary).toBe('None found, 1 not checked');
  });

  it('needs a link for each line objected to, also when two share an id', () => {
    const two = objection({
      ...both,
      pointers: [pointer('contradicts', 'n', 'c'), pointer('contradicts', 'other', 'c')],
    });
    const notes = [
      note('n.md', [line('c', '2026-01-05', both), two, end]),
      note('other.md', [line('c', '2026-01-05')]),
    ];
    const here = link(['n.md', 'x'], ['n.md', 'c'], { name: 'contradicts' });
    const there = link(['n.md', 'x'], ['other.md', 'c'], { name: 'contradicts' });
    const said = (records: History['links']) =>
      depthOf(notes, records && { links: records })?.questions.summary;
    // The same link given twice is still one.
    expect(said({ records: [here, here], complete: false })).toBe('None found, 1 not checked');
    expect(said(all(here, there))).toBe('1 open question');
    // All of the links are here, and both names lead to the one line.
    expect(said(all(here))).toBe('None on record');
  });

  it('does not take a replaced objection for settled when a side was not read', () => {
    const of = (lines: ReturnType<typeof line>[], extra: Partial<History> = {}) =>
      depthOf([note('n.md', lines)], extra)?.questions;
    const unchecked = {
      value: null,
      summary: 'None found, 1 not checked',
      evidence: [{ line: 'x' }],
    };
    // The line objected to is missing; the links are; what replaced both is.
    expect(of([objection(both), end], { links: against('c') })).toMatchObject(unchecked);
    expect(of([line('c', '2026-01-05', both), objection(both), end])).toMatchObject(unchecked);
    expect(
      of([line('c', '2026-01-05', both), objection(both)], { links: against('c') }),
    ).toMatchObject(unchecked);
    // One side was read to its end and nothing stated replaced it: nothing missing settles that.
    const half = {
      superseded_by: [...both.superseded_by, ...replacedBy('n.md', 'z').superseded_by],
    };
    for (const [ofClaim, ofObjection] of [
      [{}, half],
      [half, replacedBy('n.md', 'g')],
    ]) {
      const guess = line('g', '2026-03-05', { provenance: 'inferred' });
      const other = line('s', '2026-03-05', { provenance: 'inferred' });
      const lines = [line('c', '2026-01-05', ofClaim), objection(ofObjection), guess, other];
      expect(of(lines, { links: against('c') })?.summary).toBe('1 open question');
    }
    // Open on one line and not checked on another: open, once.
    const two = objection({ ...both, pointers: [] });
    const partly = { links: against('c', 'gone') };
    expect(of([line('c', '2026-01-05'), two, end], partly)?.summary).toBe('1 open question');
    // Beside an open one it is told apart from it.
    const asked = line('q', '2026-01-05', { category: 'question' });
    expect(of([objection(both), end, asked], { links: against('c') })).toMatchObject({
      value: 1,
      summary: '1 open question, 1 not checked',
    });
    // One that objected to no line that is there is over once it is replaced.
    const lost = objection({ ...both, pointers: [] });
    expect(of([lost, end])).toMatchObject({ value: 0, summary: 'None on record' });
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

  it('count no objection of another topic, and no source out of reach', () => {
    const open = line('x', '2026-02-05', { category: 'contradiction' });
    const cited = line('b', '2026-02-05', { sources: [cite('The call')] });
    const notes = all(note('a.md', [open]), note('b.md', [cited]));
    const links = all(
      link(['b.md', 'b'], ['sources/call.md'], { name: 'src', vault: 'person/bob' }),
    );
    const topic = { id: 'b', label: 'b', vault: VAULT, notes: ['b.md'] };
    // Nor does it come back while the links are still being read.
    for (const complete of [true, false]) {
      const history = {
        scope: { vault: VAULT, folder: null },
        notes,
        links: { ...links, complete },
      };
      expect(topicDepth([topic], history, OPTIONS)[0]).toMatchObject({
        breadth: { value: 0, evidence: [] },
        questions: { value: 0 },
      });
    }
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
