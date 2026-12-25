import { beforeEach, describe, expect, it } from 'vitest';

import { buildFollowups } from '../followups';
import type { Loaded } from '../load';
import { sameRef, type LineRef } from '../memory';
import { rulesOf, type Exclusions } from '../rediscovery/exclusions';
import { followupRef, followupsOf } from './followups';
import { withoutExcluded, withoutLeftOut, withoutTopics } from './leave-out';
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

const leftOut = (exclusions: Exclusions = {}, topics: string[] = []) => ({
  rules: rulesOf(exclusions),
  topics,
});
const items = (
  from: Loaded = project,
  day = TODAY,
  out = leftOut(),
  dismissed: readonly LineRef[] = [],
) => {
  const work = followupsOf(from, out, day, (ref) => dismissed.some((d) => sameRef(d, ref)));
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

  it('forgets a dismissal once another line speaks to the question', () => {
    const [first] = items();
    if (!first) throw new Error('nothing to dismiss');
    const ref = followupRef(first);
    expect(items(project, TODAY, leftOut(), [ref]).map((i) => i.original.line)).not.toContain(
      first.original.line,
    );
    const more = { ...first, evidence: first.evidence.slice(1) };
    expect(followupRef(more)).not.toEqual(ref);
  });
});

describe('a reading without what was left out', () => {
  it('is the same reading when nothing is', () => {
    expect(withoutExcluded(project, rulesOf({}))).toBe(project);
    expect(withoutTopics(project, [])).toBe(project);
  });

  it('is not called whole any more', () => {
    const without = withoutExcluded(project, rulesOf({ folders: ['crew'] }));
    expect(without.gaps).toEqual([...project.gaps, { kind: 'unread', count: 3, watched: 3 }]);
    expect(project.gaps).toEqual([]);
  });

  it('keeps a dispute for the daily memory, whatever its words', () => {
    const lines = withoutTopics(project, ['ramp']).notes.flatMap((note) =>
      note.lines.map((line) => line.loc.line_id),
    );
    expect(lines).toContain(LINE.tooDark);
    expect(lines).not.toContain(LINE.fourLamps);
  });
});
