import { beforeEach, describe, expect, it } from 'vitest';

import type { ObsLine } from '../../api/generated';
import { buildFollowups } from '../followups';
import type { Loaded } from '../load';
import type { LineRef } from '../memory';
import { rulesOf, type Exclusions } from '../rediscovery/exclusions';
import { followupRef, followupsOf } from './followups';
import { forMemory, withoutExcluded, withoutLeftOut, type LeftOut } from './leave-out';
import {
  FOG,
  FOG_CALLS,
  LINE,
  RAMP_LAMPS,
  TODAY,
  ternClient,
  ternProject,
  edited,
} from './testing';

let project: Loaded;
beforeEach(async () => {
  project = await ternProject();
});

const leftOut = (exclusions: Exclusions = {}, topics: string[] = []): LeftOut => ({
  rules: rulesOf(exclusions),
  topics,
});
const items = (
  from: Loaded = project,
  day = TODAY,
  out = leftOut(),
  dismissed: readonly LineRef[] = [],
) => {
  const work = followupsOf(from, out, day, dismissed);
  return buildFollowups({ project: withoutLeftOut(from, out), asOf: day, work });
};
const byQuestion = (from?: Loaded, day?: string, out = leftOut()) =>
  new Map(items(from, day, out).map((item) => [item.original.line, item]));

describe('questions a later line speaks to', () => {
  it('pairs a question with the line that names it, as a possible answer', () => {
    expect(byQuestion().get(LINE.whoCancels)).toMatchObject({
      status: 'candidate',
      original: { note: FOG },
      evidence: [{ note: FOG_CALLS, line: LINE.skipper, daysLater: 232, role: 'candidate' }],
    });
  });

  it('puts an open dispute of the answer beside it, as a conflict', () => {
    const item = byQuestion().get(LINE.howManyLamps);
    expect(item?.status).toBe('conflict');
    expect(item?.evidence.map(({ line }) => line)).toEqual([LINE.fourLamps, LINE.tooDark]);
  });

  it('knows only what was written by the cutoff', () => {
    // The dispute is of 25 November, the skipper's answer of the 20th.
    expect(byQuestion(project, '2026-11-24').get(LINE.howManyLamps)?.status).toBe('candidate');
    expect([...byQuestion(project, '2026-11-01').keys()]).toEqual([LINE.howManyLamps]);
    expect(items(project, '2026-04-30')).toEqual([]);
  });

  it('pairs a question with a line that replaces it', async () => {
    const replaced = await ternProject(
      ternClient(
        edited(RAMP_LAMPS, LINE.fourLamps, (read, at) => {
          const record = read.lines?.[at];
          if (!record) return;
          read.text = read.text.replace(', which answers [[Fog#^4042e54bc84b]]', '');
          record.pointers = [
            { type: 'supersedes', target: 'Fog', line_id: LINE.howManyLamps, resolved: true },
          ];
        }),
      ),
    );
    const [record] = replaced.notes.find(({ path }) => path === RAMP_LAMPS)?.lines ?? [];
    for (const pointer of record?.pointers ?? []) pointer.resolved = false;
    expect(byQuestion(replaced).has(LINE.howManyLamps)).toBe(false);
    for (const pointer of record?.pointers ?? []) pointer.resolved = true;
    // A replacement can be a withdrawal, so it is never called a resolution.
    expect(byQuestion(replaced).get(LINE.howManyLamps)?.evidence[0]?.role).toBe('candidate');
  });

  it('does not pair by likeness, nor with a line of the same id in another note', async () => {
    const elsewhere = await ternProject(
      ternClient(
        edited(FOG_CALLS, LINE.skipper, (read) => {
          read.text = read.text.replace('[[Fog#^', '[[Fog bank#^');
        }),
      ),
    );
    expect(byQuestion(elsewhere).has(LINE.whoCancels)).toBe(false);
  });

  it('counts an answer and its dispute once, however many notes have a copy', () => {
    const copies = [FOG_CALLS, RAMP_LAMPS].flatMap((from) => {
      const note = project.notes.find(({ path }) => path === from);
      if (!note) throw new Error('no note');
      const path = `imported/${from}`;
      const lines = note.lines.map((line) => ({ ...line, loc: { ...line.loc, note: path } }));
      return [{ ...note, path, title: `${note.title} (copy)`, lines }];
    });
    const twice = { ...project, notes: [...copies, ...project.notes] };
    const places = (from: Loaded) => items(from).map(({ evidence }) => evidence.map((e) => e.note));
    expect(items(twice).map(({ evidence }) => evidence.length)).toEqual([1, 2]);
    expect(places(twice).flat()).toHaveLength(places(project).flat().length);
    expect(byQuestion(twice).get(LINE.howManyLamps)?.status).toBe('conflict');
  });

  /** The project with a copy of a note, each line changed by `change`. */
  const withCopy = (
    from: string,
    path: string,
    change: (line: ObsLine) => ObsLine = (line) => line,
  ): Loaded => {
    const note = project.notes.find((one) => one.path === from);
    if (!note) throw new Error('no note');
    const lines = note.lines.map((line) => change({ ...line, loc: { ...line.loc, note: path } }));
    const copy = { ...note, path, title: `${note.title} (copy)`, lines };
    return { ...project, notes: [...project.notes, copy] };
  };
  const ended = (id: string) => (line: ObsLine) =>
    line.loc.line_id === id
      ? { ...line, valid: { from: line.written ?? '', to: '2026-12-01' } }
      : line;

  it.each(['archive', 'zone'])(
    'keeps an open dispute beside a copy in %s that is over',
    (folder) => {
      const copied = withCopy(RAMP_LAMPS, `${folder}/lamps.md`, ended(LINE.tooDark));
      const item = byQuestion(copied).get(LINE.howManyLamps);
      expect(item?.status).toBe('conflict');
      expect(item?.evidence.map(({ line, role }) => [line, role])).toEqual([
        [LINE.fourLamps, 'candidate'],
        [LINE.tooDark, 'candidate'],
      ]);
    },
  );

  it.each(['archive', 'zone'])('keeps an answer beside a copy in %s that is over', (folder) => {
    const copied = withCopy(FOG_CALLS, `${folder}/calls.md`, ended(LINE.skipper));
    expect(byQuestion(copied).get(LINE.whoCancels)).toMatchObject({
      status: 'candidate',
      evidence: [{ note: FOG_CALLS, role: 'candidate' }],
    });
  });

  it.each([
    [LINE.whoCancels, FOG_CALLS],
    [LINE.howManyLamps, RAMP_LAMPS],
  ])('stays dismissed when a copy of what speaks to %s is added', (question, from) => {
    const item = byQuestion().get(question);
    if (!item) throw new Error('nothing to dismiss');
    for (const folder of ['archive', 'zone']) {
      const copied = withCopy(from, `${folder}/copy.md`);
      expect(byQuestion(copied).has(question)).toBe(true);
      const left = items(copied, TODAY, leftOut(), [followupRef(item)]);
      expect(left.map(({ original }) => original.line)).not.toContain(question);
    }
  });

  it('does not guess between two notes of one title', () => {
    const fog = project.notes.find(({ path }) => path === FOG);
    if (!fog) throw new Error('no note');
    const path = 'archive/fog.md';
    const lines = fog.lines.map((line) => ({ ...line, loc: { ...line.loc, note: path } }));
    const two = { ...project, notes: [...project.notes, { ...fog, path, lines }] };
    expect(items(two)).toEqual([]);
    // Also when the other one is only listed, and was not read.
    const [first] = project.listed;
    if (!first) throw new Error('no listing');
    const listed = [...project.listed, { ...first, path, title: fog.title }];
    expect(items({ ...project, listed })).toEqual([]);
    // Or only on the vault's list.
    const places = new Map([[path, fog.title]]);
    expect(byQuestion(project, TODAY, { ...leftOut(), places }).size).toBe(0);
  });

  it('leaves out what the person left out, and an answer whose dispute is left out', () => {
    expect(byQuestion(project, TODAY, leftOut({ notes: [FOG_CALLS] })).size).toBe(1);
    expect(items(project, TODAY, leftOut({ notes: [FOG] }))).toEqual([]);
    expect(
      byQuestion(project, TODAY, leftOut({ words: ['foot of the ramp'] })).has(LINE.howManyLamps),
    ).toBe(false);
    expect(byQuestion(project, TODAY, leftOut({}, ['skipper'])).has(LINE.whoCancels)).toBe(false);
  });

  it('does not let a dispute of a later day change an earlier view', () => {
    const out = leftOut({ words: ['foot of the ramp'] });
    expect(byQuestion(project, '2026-11-24', out).get(LINE.howManyLamps)?.status).toBe('candidate');
  });

  it('is not hidden by a left-out dispute that is over', async () => {
    const over = await ternProject(
      ternClient(
        edited(RAMP_LAMPS, LINE.tooDark, (read, at) => {
          const record = read.lines?.[at];
          if (record) record.valid = { from: '2026-11-25', to: '2026-12-01' };
        }),
      ),
    );
    const out = leftOut({ words: ['foot of the ramp'] });
    expect(byQuestion(over, TODAY, out).get(LINE.howManyLamps)?.status).toBe('candidate');
    expect(byQuestion(over, '2026-11-30', out).has(LINE.howManyLamps)).toBe(false);
  });

  it('stays dismissed when a line is gone, and comes back when another speaks to it', () => {
    const lamps = byQuestion().get(LINE.howManyLamps);
    if (!lamps) throw new Error('nothing to dismiss');
    const shown = (day: string, by: LineRef) =>
      items(project, day, leftOut(), [by]).some((item) => item.original.line === LINE.howManyLamps);
    // Dismissed with the answer and its dispute; then with the answer alone, a day earlier.
    const both = followupRef(lamps);
    expect(shown(TODAY, both)).toBe(false);
    expect(shown('2026-11-24', both)).toBe(false);
    const alone = followupRef({ ...lamps, evidence: lamps.evidence.slice(0, 1) });
    expect(shown('2026-11-24', alone)).toBe(false);
    expect(shown(TODAY, alone)).toBe(true);
    expect(shown(TODAY, { note: FOG, line: LINE.howManyLamps })).toBe(true);
  });

  it('leaves out a line by the path of the source it cites by title', () => {
    const places = new Map([['sources/skippers-meeting.md', 'Skippers meeting']]);
    const by = (exclusions: Exclusions, known = places) =>
      byQuestion(project, TODAY, { ...leftOut(exclusions), places: known }).size;
    expect(by({ folders: ['sources'] })).toBe(0);
    expect(by({ notes: ['sources/skippers-meeting.md'] })).toBe(0);
    expect(by({ folders: ['crew'] })).toBe(2);
    // Where nobody can say what a title leads to, it counts as left out.
    expect(by({ folders: ['crew'] }, new Map())).toBe(0);
    expect(by({}, new Map())).toBe(2);
    // Two sources of that title: it may be the one that was left out.
    const two = new Map([...places, ['private/meeting.md', 'Skippers meeting']]);
    expect(by({ folders: ['private'] }, two)).toBe(0);
  });

  it('leaves out a line whose source the vault does not have', async () => {
    const lost = await ternProject(
      ternClient(
        edited(FOG_CALLS, LINE.skipper, (read, at) => {
          for (const source of read.lines?.[at]?.sources ?? []) source.resolved = false;
        }),
      ),
    );
    const places = new Map<string, string>();
    const out = { ...leftOut({ folders: ['sources'] }), places };
    expect(byQuestion(lost, TODAY, out).has(LINE.whoCancels)).toBe(false);
    expect(byQuestion(lost, TODAY, { ...leftOut(), places }).has(LINE.whoCancels)).toBe(true);
  });
});

describe('a reading without what was left out', () => {
  it('is the same reading when nothing is', () => {
    expect(withoutExcluded(project, leftOut())).toBe(project);
  });

  it('is not called whole any more', () => {
    const without = withoutExcluded(project, leftOut({ folders: ['crew'] }));
    expect(without.gaps).toEqual([...project.gaps, { kind: 'unread', count: 3, watched: 3 }]);
    expect(project.gaps).toEqual([]);
  });

  it('keeps a dispute for the daily memory, whatever its words', () => {
    const linesOf = (topics: string[]) =>
      forMemory(project, leftOut({}, topics)).notes.flatMap((note) => note.lines);
    const lines = linesOf(['ramp']);
    const dispute = lines.find((line) => line.loc.line_id === LINE.tooDark);
    expect(dispute?.pointers).toHaveLength(1);
    // Without its day it is no recent line, and so no reason to offer another.
    expect(dispute).not.toHaveProperty('written');
    expect(lines.map((line) => line.loc.line_id)).not.toContain(LINE.fourLamps);
    const whole = linesOf([]).find((line) => line.loc.line_id === LINE.tooDark);
    expect(whole).toHaveProperty('written', '2026-11-25');
  });
});
