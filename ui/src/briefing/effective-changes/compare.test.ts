import { expect, it } from 'vitest';

import type { WriteChange } from '../../recap/window';
import { loadProject } from '../load';
import { LAST_VISIT, LINE, PROJECT, SHIPPING, TODAY, VAULT, harborClient } from '../testing';
import { compare } from './compare';

const read = async () => structuredClone(await loadProject(harborClient(), PROJECT));

it('compares endpoints, even with a late correction, repeated lines and a missing citation', async () => {
  const project = await read();
  const note = project.notes.find((n) => n.path === SHIPPING);
  const decision = note?.lines.find((l) => l.loc.line_id === LINE.missingSource);
  if (!decision || !note) throw new Error('missing shipping decision');
  decision.valid = { from: '2026-02-20', to: TODAY };
  note.lines.push(decision);
  const result = compare(project, LAST_VISIT, TODAY);
  expect(result.changes).toMatchObject([
    { line: LINE.today, active: true, day: TODAY, missingSource: false },
    { line: LINE.missingSource, active: false, day: TODAY, missingSource: true },
  ]);
  // Both the start and end fall between visits. Neither day had this rule.
  decision.valid = { from: '2026-03-10', to: TODAY };
  expect(compare(project, LAST_VISIT, TODAY).changes.map((change) => change.line)).toEqual([
    LINE.today,
  ]);
  expect(compare(project, TODAY, '2026-03-12').changes).toEqual([]);
});

it('uses an earlier replacement over an explicit end and withholds an unknown end', async () => {
  const project = await read();
  const original = project.notes
    .flatMap((n) => n.lines)
    .find((line) => line.loc.line_id === LINE.first);
  if (!original) throw new Error('missing refund decision');
  original.valid = { from: '2026-02-02', to: '2026-04-01' };
  const note = project.notes.find((n) => n.path === original.loc.note);
  const number = original.loc.lines?.[0];
  if (!note || !number) throw new Error('no line');
  note.text.set(
    number,
    '- [decision] @effective[2026-02-02,2026-04-01) Original refund rule #stated',
  );
  expect(
    compare(project, '2026-02-10', '2026-02-20').changes.filter((c) => c.note === note.path),
  ).toMatchObject([
    { line: LINE.late, active: true, day: '2026-02-16' },
    { line: LINE.first, active: false, day: '2026-02-16' },
  ]);
  note.lines = [original];
  project.notes = [note];
  expect(compare(project, '2026-02-10', '2026-04-02')).toMatchObject({
    uncertain: true,
    changes: [],
  });
});

it('deduplicates ordinary and late Activity rows by vault, note and id', async () => {
  const project = await read();
  const write: WriteChange = {
    kind: 'write',
    writeId: 'w1',
    id: 'w1',
    at: 1,
    contributor: 'agent:scout',
    chain: [],
    on: 'existing',
    vault: VAULT,
    note: SHIPPING,
    lineIds: [LINE.today],
  };
  for (const activity of [
    { changes: [write], late: [] },
    { changes: [], late: [write] },
  ]) {
    expect(compare(project, LAST_VISIT, TODAY, activity)).toMatchObject({
      inRecap: new Map([[TODAY, 1]]),
      changes: [],
    });
  }
  expect(
    compare(project, LAST_VISIT, TODAY, {
      changes: [
        { ...write, vault: 'another' },
        { ...write, note: 'other.md' },
      ],
      late: [],
    }).changes,
  ).toMatchObject([{ line: LINE.today }]);
});

it('cannot rule out a decision when a replacement points out of the reading', async () => {
  const project = await read();
  for (const note of project.notes) {
    note.lines = note.lines.filter((line) => line.loc.line_id === LINE.late);
  }
  expect(compare(project, LAST_VISIT, TODAY)).toMatchObject({ uncertain: true, changes: [] });
});

it('excludes other folders, inferences, and lines cut short by the server', async () => {
  const project = await loadProject(harborClient(), { vault: VAULT, folder: null });
  project.scope = PROJECT;
  const note = project.notes.find((n) => n.path === SHIPPING);
  const decision = note?.lines.find((line) => line.loc.line_id === LINE.today);
  if (!note || !decision) throw new Error('missing scheduled decision');
  note.lines = [{ ...decision, provenance: 'inferred' }];
  expect(compare(project, LAST_VISIT, TODAY).changes).toEqual([]);
  project.notes = [note];
  note.lines = [{ ...decision, cut: true }];
  expect(compare(project, LAST_VISIT, TODAY)).toMatchObject({ uncertain: true, changes: [] });
});
