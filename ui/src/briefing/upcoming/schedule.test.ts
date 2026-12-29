import { expect, it } from 'vitest';

import type { WriteChange } from '../../recap/window';
import { compare } from '../effective-changes/compare';
import { loadProject } from '../load';
import { LINE, PROJECT, REFUNDS, SHIPPING, TODAY, harborClient } from '../testing';

async function reading() {
  const project = structuredClone(await loadProject(harborClient(), PROJECT));
  const line = (id: string) => {
    const match = project.notes.flatMap((note) => note.lines).find((l) => l.loc.line_id === id);
    if (!match) throw new Error('Missing Harbor line');
    return match;
  };
  return { project, line };
}

it('uses the earlier replacement day and links both sides of the handover', async () => {
  const { project, line } = await reading();
  const original = line(LINE.first);
  const note = project.notes.find((n) => n.path === REFUNDS);
  const number = original.loc.lines?.[0];
  if (!note || !number) throw new Error('No refund note');
  original.valid = { from: '2026-02-02', to: '2026-04-07' };
  note.text.set(number, '- [decision] @effective[2026-02-02,2026-04-07) Original rule #stated');
  line(LINE.late).valid = { from: '2026-03-12' };
  const { changes, upcoming } = compare(project, TODAY, TODAY);
  expect(changes).toEqual([]);
  expect(upcoming).toMatchObject([
    { day: '2026-03-12', active: false, note: REFUNDS, line: LINE.first },
    { day: '2026-03-12', active: true, note: REFUNDS, line: LINE.late },
    { day: '2026-04-01', active: true, note: SHIPPING, line: LINE.scheduled },
  ]);
});

it('omits both events for a start cancelled on or before its first day', async () => {
  const { project, line } = await reading();
  for (const day of ['2026-03-16', '2026-03-17']) {
    line(LINE.first).valid = { from: day, to: '2026-03-16' };
    line(LINE.late).valid = { from: '2026-03-16' };
    expect(compare(project, TODAY, TODAY).upcoming.map((c) => c.line)).toEqual([
      LINE.late,
      LINE.scheduled,
    ]);
  }
});

it('includes both ends of a short run, through day 30, but excludes today and day 31', async () => {
  const { project, line } = await reading();
  line(LINE.scheduled).valid = { from: '2026-04-01', to: '2026-04-10' };
  line(LINE.today).valid = { from: TODAY, to: '2026-04-11' };
  line(LINE.missingSource).valid = { from: '2026-02-20', to: '2026-03-12' };
  expect(compare(project, '2026-03-09', TODAY).upcoming).toMatchObject([
    { day: '2026-03-12', active: false, line: LINE.missingSource, missingSource: true },
    { day: '2026-04-01', active: true, line: LINE.scheduled },
    { day: '2026-04-10', active: false, line: LINE.scheduled },
  ]);
});

it('withholds uncertain dates and never follows a replacement outside the reading', async () => {
  const { project, line } = await reading();
  const scheduled = line(LINE.scheduled);
  project.notes = project.notes.filter((note) => note.path === SHIPPING);
  expect(compare(project, TODAY, TODAY).uncertain).toBe(false);
  scheduled.superseded_by = [{ ...scheduled.loc, note: 'ops/other.md' }];
  expect(compare(project, TODAY, TODAY)).toMatchObject({ upcoming: [], uncertain: true });
});

it('keeps the future start when Activity covers both a current and a scheduled decision', async () => {
  const { project } = await reading();
  const write: WriteChange = {
    kind: 'write',
    id: 'w1',
    writeId: 'w1',
    at: 1,
    contributor: 'agent:scout',
    chain: [],
    on: 'unknown',
    vault: PROJECT.vault,
    note: SHIPPING,
    lineIds: [LINE.today, LINE.scheduled],
  };
  for (const activity of [
    { changes: [write], late: [] },
    { changes: [], late: [write] },
  ]) {
    expect(compare(project, '2026-03-09', TODAY, activity)).toMatchObject({
      changes: [],
      inRecap: new Map([[TODAY, 1]]),
      upcoming: [{ day: '2026-04-01', active: true, line: LINE.scheduled }],
    });
  }
});
