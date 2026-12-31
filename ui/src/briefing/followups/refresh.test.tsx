import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';

import type { ApiClient } from '../../api/client';
import type { Graph, ObsLine, ReadArgs, ReadResult } from '../../api/generated';
import { loadProject, type Loaded } from '../load';
import {
  buildFollowups,
  FollowupRefresh,
  keepFollowup,
  refreshFollowups,
  type Kept,
  type RefreshInput,
} from './index';
import { EDITED, ON, RECORDED, TURNSTILE, turnstileClient } from './testing';

const { vault, note, lines } = TURNSTILE;
const ref = (line: string) => ({ vault, note, line });
const KEPT: Kept = {
  original: ref(lines.question),
  kind: 'question',
  answer: ref(lines.report),
  approvals: [ref(lines.approval)],
  disposition: 'deferred',
};
const [BEFORE, CORRECTED, CONFIRMED] = RECORDED;
const LAST = 16;

/** One captured reading, free to change, with its lines by what each is for. */
/** The captured server, with `served` changing what it answers to `read` before the loader has it. */
function server(recorded: string, served?: (read: ReadResult) => void): ApiClient {
  const captured = turnstileClient(recorded);
  if (!served) return captured;
  const call: ApiClient['call'] = async (tool, args, options) => {
    const answer = structuredClone(await captured.call(tool, args, options));
    if (tool === 'read') served(answer as ReadResult);
    return answer;
  };
  return { ...captured, call };
}

async function reading(recorded: string, served?: (read: ReadResult) => void) {
  const project = structuredClone(
    await loadProject(server(recorded, served), { vault, folder: null }),
  );
  const [entrance] = project.notes;
  if (!entrance) throw new Error('Missing note');
  const at = (id: string) => {
    const found = entrance.lines.find((one) => one.loc.line_id === id);
    if (!found) throw new Error(`Missing line ${id}`);
    return found;
  };
  /** The note without the line: neither its observation nor its text. */
  const drop = (id: string) => {
    entrance.text.delete(at(id).loc.lines?.[0] ?? 0);
    entrance.lines = entrance.lines.filter((one) => one.loc.line_id !== id);
  };
  /** A line as the server would give it, after the last one of the note. */
  const add = (id: string, raw: string, like: ObsLine, change: Partial<ObsLine>) => {
    const number = LAST + 1 + entrance.lines.length;
    const added: ObsLine = {
      ...structuredClone(like),
      ...change,
      loc: { ...like.loc, line_id: id, lines: [number, number] },
    };
    delete added.superseded_by;
    entrance.lines.push(added);
    entrance.text.set(number, raw);
    return added;
  };
  /** A `[supersedes]` line that Nora states on 1 February, written down on 12 January. */
  const replace = (id: string, old: ObsLine, change: Partial<ObsLine> = {}) => {
    const by = add(id, `- [supersedes] Taken back [[Entrance#^${old.loc.line_id ?? ''}]]`, old, {
      category: 'supersedes',
      provenance: 'stated',
      author: at(lines.question).author,
      written: '2026-01-12',
      date: '2026-02-01',
      valid: { from: '2026-02-01' },
      pointers: [
        { type: 'supersedes', target: 'Entrance', line_id: old.loc.line_id ?? '', resolved: true },
      ],
      ...change,
    });
    old.superseded_by = [...(old.superseded_by ?? []), by.loc];
    old.valid = { from: old.valid?.from ?? '', to: by.valid?.from ?? '' };
    return by;
  };
  const input = (kept: Kept[] = [KEPT]): RefreshInput => ({
    project,
    asOf: ON,
    recorded: recorded.slice(0, 10),
    kept,
  });
  const now = (kept?: Kept[]) => {
    const [first] = refreshFollowups(input(kept));
    return `${first?.status ?? ''}/${first?.reason ?? ''}`;
  };
  return { project, entrance, at, add, drop, replace, input, now };
}

it('keeps ids and no words: each answer set aside, every line of a dismissal', async () => {
  const { project, at, add, replace } = await reading(BEFORE);
  const second = at(lines.approval);
  // A stated proposal that names the question, as the Discover adapter would offer it.
  add(
    'cccccccccccc',
    `- [proposal] Fit a second turnstile [[Entrance#^${lines.question}]]`,
    second,
    {
      category: 'proposal',
      pointers: [],
    },
  );
  const answers = [lines.report, lines.approval, 'cccccccccccc'].map((line) => ({
    ref: ref(line),
    position: 'open',
  }));
  const work = [{ original: ref(lines.question), kind: 'question' as const, answers }];
  const days = { project, asOf: ON, recorded: BEFORE };
  const [item] = buildFollowups({ project, asOf: ON, work });
  if (!item) throw new Error('Missing follow-up');
  expect(item.evidence.map((one) => one.role)).toEqual(['candidate', 'candidate', 'candidate']);
  // Set aside: the report. An endorsement and a proposal answer nothing, whoever stated them.
  expect(keepFollowup(days, item)).toEqual([KEPT]);
  // Dismissed: every line the follow-up shows.
  const dismissed = keepFollowup(days, item, 'dismissed');
  expect(dismissed).toEqual([
    { ...KEPT, disposition: 'dismissed' },
    { ...KEPT, answer: ref(lines.approval), approvals: [], disposition: 'dismissed' },
    { ...KEPT, answer: ref('cccccccccccc'), approvals: [], disposition: 'dismissed' },
  ]);
  expect(JSON.stringify(dismissed)).not.toMatch(/turnstile|Confirmed/i);
  // The person dismissed one follow-up, and the card counts one.
  const shown = view({ ...days, kept: dismissed });
  await userEvent.setup().click(screen.getByText('Recheck answers set aside'));
  expect(
    screen.getByText('1 dismissed follow-up stays dismissed and was not checked.'),
  ).toBeVisible();
  shown.unmount();
  // An endorsement that was taken back by then is not kept with the answer.
  replace('aaaaaaaaaaaa', second);
  const [later] = buildFollowups({ project, asOf: ON, work });
  if (!later) throw new Error('Missing follow-up');
  expect(later.evidence.map((one) => one.role)).toEqual(['candidate', 'withdrawn', 'candidate']);
  expect(keepFollowup(days, later)).toEqual([{ ...KEPT, approvals: [] }]);
  expect(keepFollowup(days, later, 'dismissed').map((one) => one.answer.line)).toEqual([
    lines.report,
    lines.approval,
    'cccccccccccc',
  ]);
  // Nor is a line that the follow-up shows as taken back or not checked.
  for (const role of ['withdrawn', 'unchecked'] as const) {
    const evidence = item.evidence.map((one) => ({ ...one, role }));
    expect(keepFollowup(days, { ...item, evidence })).toEqual([]);
    expect(keepFollowup(days, { ...item, evidence }, 'dismissed')).toHaveLength(3);
  }
  // Nothing is set aside as answered while the follow-up shows no one answer.
  for (const status of ['open', 'conflict', 'review'] as const) {
    expect(keepFollowup(days, { ...item, status })).toEqual([]);
    expect(keepFollowup(days, { ...item, status }, 'dismissed')).toHaveLength(3);
  }
  expect(keepFollowup({ ...days, asOf: 'soon' }, item)).toEqual([]);
  expect(keepFollowup({ ...days, recorded: '2026-02-30' }, item)).toEqual([]);
});

it('takes no proposal for an answer, whoever stated it', async () => {
  const { at, add, now, input } = await reading(BEFORE);
  const nora = at(lines.approval);
  for (const category of ['proposal', 'question', 'goal', 'contradiction', 'endorsed']) {
    const id = `c${category}`.padEnd(12, '0').slice(0, 12);
    add(id, `- [${category}] Fit a second turnstile`, nora, { category, pointers: [] });
    const kept: Kept = { ...KEPT, answer: ref(id), approvals: [] };
    expect([category, now([kept])]).toEqual([category, 'unresolved/not-an-answer']);
    // Not with a person's endorsement of it either.
    add(`e${id}`.slice(0, 12), `- [endorsed] Yes [[Entrance#^${id}]]`, nora, {
      pointers: [{ type: 'endorses', target: 'Entrance', line_id: id, resolved: true }],
    });
    expect(refreshFollowups(input([kept]))).toMatchObject([
      { status: 'unresolved', reason: 'not-an-answer', approvals: [{ state: 'holds' }] },
    ]);
  }
  add('dddddddddddd', '- [decision] The gate is open', nora, {
    category: 'decision',
    pointers: [],
  });
  expect(now([{ ...KEPT, answer: ref('dddddddddddd'), approvals: [] }])).toBe('answered/stated');
});

it('verifies an approval against its recorded id when loading the project', async () => {
  const { now } = await reading(BEFORE, (read) => {
    const line = read.lines?.find((l) => l.loc.line_id === lines.approval);
    if (line) read.text = read.text.replace('- [endorsed] ', '- [endorsed] Accepted ');
  });
  expect(now()).toBe('inaccessible/approval');
});

it('unreadable approval text leaves confirmation open', async () => {
  const { entrance, at, now } = await reading(BEFORE);
  const number = at(lines.approval).loc.lines?.[0] ?? 0;
  for (const text of [' ', 'unreadable', '- [endorsed] \uFFFD', '- [endorsed] Dis']) {
    entrance.text.set(number, text);
    expect(now()).toBe('inaccessible/approval');
  }
});

it('a dismissal cannot confirm an inferred answer or displace another approval', async () => {
  const { entrance, at, add, now, input } = await reading(BEFORE);
  const approval = at(lines.approval);
  const number = approval.loc.lines?.[0] ?? 0;
  const pointer = `[[Entrance#^${lines.report}]]`;
  entrance.text.set(number, `- [endorsed] Dismissed ${pointer} #stated (by:nora 2026-01-12)`);
  expect(now()).toBe('unresolved/no-approval');
  entrance.text.set(number, `- [endorsed] @effective:2026-01-12 Dismissed once ${pointer}`);
  expect(now()).toBe('inaccessible/approval');
  add('bbbbbbbbbbbb', `- [endorsed] Accepted ${pointer}`, approval, {});
  expect(now()).toBe('answered/endorsed');
  expect(refreshFollowups(input())[0]?.approvals).toHaveLength(1);
});

it('reopens when the only endorsement is taken back or runs out', async () => {
  const { at, add, replace, now, input, entrance } = await reading(BEFORE);
  const approval = at(lines.approval);
  expect(now()).toBe('answered/endorsed');
  // Without a day of its own it confirms nothing, though it was written down in time.
  const { valid, date } = approval;
  delete approval.valid;
  delete approval.date;
  expect(now()).toBe('unresolved/no-approval');
  Object.assign(approval, { valid, date });
  expect(now()).toBe('answered/endorsed');
  const back = replace('aaaaaaaaaaaa', approval);
  expect(refreshFollowups(input())).toMatchObject([
    {
      status: 'unresolved',
      reason: 'approval-withdrawn',
      answer: { line: lines.report, state: 'holds' },
      replacements: [],
      approvals: [
        {
          line: lines.approval,
          state: 'withdrawn',
          by: [{ line: 'aaaaaaaaaaaa', words: `Taken back [[Entrance#^${lines.approval}]]` }],
        },
      ],
    },
  ]);
  // Not before the line that takes it back was written down, and not before it starts.
  back.written = '2026-03-10';
  expect(now()).toBe('answered/endorsed');
  // Written down after the day asked about, and on record by the day of the reading.
  back.written = '2026-03-01';
  expect(now()).toBe('unresolved/approval-withdrawn');
  back.valid = { from: '2026-02-17' };
  expect(now()).toBe('answered/endorsed');
  back.valid = { from: ON };
  expect(now()).toBe('unresolved/approval-withdrawn');
  // A second endorsement by a person keeps the answer.
  const again = add(
    'bbbbbbbbbbbb',
    `- [endorsed] Seen open [[Entrance#^${lines.report}]]`,
    at(lines.approval),
    {
      written: '2026-01-13',
    },
  );
  delete again.superseded_by;
  again.valid = { from: '2026-01-13' };
  expect(now()).toBe('answered/endorsed');
  // Its own end is no replacement: the day it ends, it no longer holds.
  again.valid = { from: '2026-01-13', to: ON };
  entrance.text.set(
    again.loc.lines?.[0] ?? 0,
    `- [endorsed] @effective[2026-01-13,${ON}) Seen open [[Entrance#^${lines.report}]]`,
  );
  expect(refreshFollowups(input())[0]?.approvals).toMatchObject([
    { line: lines.approval, state: 'withdrawn' },
    { line: 'bbbbbbbbbbbb', state: 'withdrawn', by: [] },
  ]);
  again.valid = { from: '2026-01-13', to: '2026-02-17' };
  expect(now()).toBe('answered/endorsed');
});

it('counts only a person’s stated endorsement of that very line, in force on the day', async () => {
  const fresh = () => reading(CONFIRMED);
  expect((await fresh()).now()).toBe('replaced/endorsed');
  const changes: Array<[string, (line: ObsLine, all: Awaited<ReturnType<typeof fresh>>) => void]> =
    [
      ['an agent wrote it', (line, { at }) => (line.author = at(lines.report).author)],
      ['nobody knows who wrote it', (line) => (line.author = { ...line.author, kind: 'unknown' })],
      ['it is an inference', (line) => (line.provenance = 'inferred')],
      ['it has no tag', (line) => (line.provenance = null)],
      ['it has no day of its own', (line) => delete line.valid],
      ['it starts the day after', (line) => (line.valid = { from: '2026-02-17' })],
      ['it was written down later', (line) => (line.written = '2026-03-12')],
      [
        'it names the earlier line',
        (line) => (line.pointers = [{ ...pointer(line), line_id: lines.report }]),
      ],
      ['it names another note', (line) => (line.pointers = [{ ...pointer(line), target: 'Exit' }])],
      ['it objects', (line) => (line.pointers = [{ ...pointer(line), type: 'contradicts' }])],
    ];
  for (const [why, change] of changes) {
    const all = await fresh();
    change(all.at(lines.confirmation), all);
    expect([why, all.now()]).toEqual([why, 'unresolved/unapproved-replacement']);
  }
});

/** A pointer that aims at nothing in the reading. */
const NOWHERE: ObsLine['pointers'][number] = {
  type: 'supersedes',
  target: 'Exit',
  line_id: 'ffffffffffff',
  resolved: false,
};

function pointer(line: ObsLine) {
  const [first] = line.pointers;
  if (!first) throw new Error('Missing pointer');
  return first;
}

it('says what it could not read, and takes no missing line for a finding', async () => {
  const gap = { kind: 'unread' as const, count: 1, watched: 0 };
  // The question, or all of it.
  const all = await reading(CONFIRMED);
  for (const project of [
    { ...all.project, notes: [] },
    { ...all.project, scope: { vault: 'team/other', folder: null } },
    { ...all.project, scope: { vault, folder: 'sources' } },
  ]) {
    const result = refreshFollowups({ ...all.input(), project });
    expect(result).toMatchObject([{ status: 'inaccessible', reason: 'question' }]);
    expect(JSON.stringify(result)).not.toMatch(/turnstile|Confirmed/i);
  }
  all.at(lines.question).cut = true;
  expect(all.now()).toBe('inaccessible/question');
  // A line without words says nothing to show.
  const empty = await reading(BEFORE);
  empty.entrance.text.set(13, '- [decision] #inferred');
  expect(empty.now()).toBe('inaccessible/answer');
  empty.entrance.text.set(12, '- [question] #stated');
  expect(empty.now()).toBe('inaccessible/question');

  // The cited answer.
  const gone = await reading(BEFORE);
  gone.entrance.lines = gone.entrance.lines.filter((one) => one.loc.line_id !== lines.report);
  expect(refreshFollowups(gone.input())).toMatchObject([
    { status: 'inaccessible', reason: 'answer', original: { words: 'Is the turnstile open?' } },
  ]);
  expect(refreshFollowups(gone.input())[0]).not.toHaveProperty('answer');

  // The line that replaces it: named by the server and not among the lines read.
  const outside = await reading(CORRECTED);
  expect(outside.now()).toBe('unresolved/unapproved-replacement');
  outside.entrance.lines = outside.entrance.lines.filter(
    (one) => one.loc.line_id !== lines.correction,
  );
  expect(refreshFollowups(outside.input())).toMatchObject([
    {
      status: 'inaccessible',
      reason: 'replacement',
      answer: { state: 'unchecked' },
      replacements: [],
    },
  ]);
  // A stamp of a month says no day until the month is over.
  const month = await reading(CORRECTED);
  month.at(lines.correction).written = '2026-03';
  expect(month.now()).toBe('inaccessible/replacement');
  expect(refreshFollowups({ ...month.input(), recorded: '2026-03-31' })).toMatchObject([
    { status: 'unresolved', reason: 'unapproved-replacement' },
  ]);
  // Another reading of the replacement's note than the one that named it.
  const moved = await reading(CORRECTED);
  moved.at(lines.correction).loc.checksum = 'sha256:other';
  expect(moved.now()).toBe('inaccessible/replacement');

  // The endorsement that held then.
  const unread = await reading(BEFORE);
  unread.drop(lines.approval);
  expect(unread.now()).toBe('inaccessible/approval');
  // Without one on file, nothing is missing: it never had an approval.
  expect(unread.now([{ ...KEPT, approvals: [] }])).toBe('unresolved/no-approval');
  for (const change of [
    (line: ObsLine) => (line.cut = true),
    (line: ObsLine) => (line.author = { ...line.author, cut: true }),
    (line: ObsLine) => (line.written = '2026'),
    (line: ObsLine) => (line.pointers = [{ ...pointer(line), cut: true }]),
    (line: ObsLine) => (line.pointers = [{ ...pointer(line), resolved: false }]),
    (line: ObsLine) => (line.superseded_by = [{ ...line.loc, note: 'projects/exit.md' }]),
  ]) {
    const some = await reading(BEFORE);
    change(some.at(lines.approval));
    expect(some.now()).toBe('inaccessible/approval');
  }
  // An endorsement of the replacement that may or may not be one, with none kept for it.
  for (const change of [{ cut: true as const }, { resolved: false }]) {
    const some = await reading(CONFIRMED);
    const confirmation = some.at(lines.confirmation);
    confirmation.pointers = [{ ...pointer(confirmation), ...change }];
    expect(some.now()).toBe('inaccessible/approval');
  }
  // Two notes of one title that both hold the line: the pointer names neither.
  const twin = await reading(BEFORE);
  const copy = 'projects/entrance-copy.md';
  twin.project.notes.push({
    ...twin.entrance,
    path: copy,
    lines: twin.entrance.lines.map((one) => ({ ...one, loc: { ...one.loc, note: copy } })),
  });
  expect(twin.now()).toBe('inaccessible/approval');

  // No approval in a reading with a gap is not known to be none.
  const partial = await reading(CORRECTED);
  partial.project.gaps = [gap];
  expect(partial.now()).toBe('inaccessible/incomplete');
  partial.project.gaps = [{ kind: 'queue', queue: 'drift', read: 0, total: null }];
  expect(partial.now()).toBe('unresolved/unapproved-replacement');
  // One folder of a vault is not the vault: an endorsement can be in any note of it.
  partial.project.scope = { vault, folder: 'projects' };
  expect(partial.now()).toBe('inaccessible/incomplete');
  const folder = await reading(BEFORE);
  folder.project.scope = { vault, folder: 'projects' };
  const taken = folder.at(lines.approval);
  folder.replace('aaaaaaaaaaaa', taken);
  // By its title the endorsement may be of a note outside the folder, so it is not placed.
  expect(folder.now()).toBe('inaccessible/approval');
  taken.pointers = [{ ...pointer(taken), target: note }];
  expect(folder.now()).toBe('inaccessible/incomplete');
  // What was found stays found. In one folder that takes a pointer with the path of the
  // note: by its title it may be of a note outside the folder.
  for (const [recorded, found, endorsement] of [
    [BEFORE, 'answered/endorsed', lines.approval],
    [CONFIRMED, 'replaced/endorsed', lines.confirmation],
  ] as const) {
    const some = await reading(recorded);
    some.project.gaps = [gap];
    expect(some.now()).toBe(found);
    some.project.scope = { vault, folder: 'projects' };
    expect(some.now()).toBe('inaccessible/approval');
    const line = some.at(endorsement);
    line.pointers = [{ ...pointer(line), target: note.replace(/\.md$/, '') }];
    expect(some.now()).toBe(found);
  }
});

it('follows replacements to the lines that hold', async () => {
  const { at, replace, now, input, entrance } = await reading(CORRECTED);
  const report = at(lines.report);
  const correction = at(lines.correction);
  // A second line replaces the report, and neither replaces the other.
  const other = replace('aaaaaaaaaaaa', report);
  expect(refreshFollowups(input())).toMatchObject([
    {
      status: 'unresolved',
      reason: 'competing-replacements',
      replacements: [
        { line: 'aaaaaaaaaaaa', state: 'holds' },
        { line: lines.correction, state: 'holds' },
      ],
    },
  ]);
  // The second one is stated, so the card does not say that no answer is approved.
  const shown = view(input());
  await userEvent.setup().click(screen.getByText('Recheck answers set aside'));
  expect(screen.getByRole('article').querySelector('strong')?.textContent).toBe(
    'Replacements compete',
  );
  expect(screen.getByText(/Whether each is approved was not weighed/)).toBeVisible();
  shown.unmount();
  // One stated line replaces both: it holds in their place, and is listed after both.
  const settled = replace('bbbbbbbbbbbb', correction, { valid: { from: ON } });
  other.superseded_by = [settled.loc];
  expect(refreshFollowups(input())).toMatchObject([
    {
      status: 'replaced',
      reason: 'stated',
      answer: { state: 'replaced' },
      replacements: [
        { line: 'aaaaaaaaaaaa', state: 'replaced' },
        { line: lines.correction, state: 'replaced' },
        { line: 'bbbbbbbbbbbb', state: 'holds' },
      ],
    },
  ]);
  // That line runs out by its own date, and nothing holds.
  settled.valid = { from: ON, to: ON };
  entrance.text.set(
    settled.loc.lines?.[0] ?? 0,
    `- [supersedes] @effective[${ON},${ON}) Taken back`,
  );
  expect(now()).toBe('unresolved/ended');
  expect(refreshFollowups(input())[0]?.replacements.at(-1)).toMatchObject({ state: 'ended' });
});

it('starts a replacement without a day of its own on the day it was written down', async () => {
  const { at, input } = await reading(CORRECTED);
  // As the server gives it: no date on the correction, and the report ends on its stamp.
  const correction = at(lines.correction);
  delete correction.valid;
  delete correction.date;
  at(lines.report).valid = { from: '2026-01-10', to: '2026-03-10' };
  const on = (asOf: string) => {
    const [first] = refreshFollowups({ ...input(), asOf, recorded: CONFIRMED });
    return `${first?.status ?? ''}/${first?.reason ?? ''}`;
  };
  expect(on(ON)).toBe('answered/endorsed');
  expect(on('2026-03-09')).toBe('answered/endorsed');
  expect(on('2026-03-10')).toBe('unresolved/unapproved-replacement');
  // Stamped with the month alone: it was written on some day of March, and which is not known.
  correction.written = '2026-03';
  const later = (asOf: string) => {
    const [first] = refreshFollowups({ ...input(), asOf, recorded: '2026-04-10' });
    return `${first?.status ?? ''}/${first?.reason ?? ''}`;
  };
  expect(later('2026-02-28')).toBe('answered/endorsed');
  expect(later('2026-03-15')).toBe('inaccessible/replacement');
  expect(later('2026-03-31')).toBe('unresolved/unapproved-replacement');
});

it('leaves what was written down later out of an earlier record, whatever it lacks', async () => {
  // The confirmation is of 11 March. Asked what was on record by the 10th, it is not there.
  const changes: Array<(line: ObsLine) => void> = [
    (line) => (line.pointers = [{ ...pointer(line), resolved: false }]),
    (line) => (line.pointers = [{ ...pointer(line), cut: true }]),
    (line) => (line.author = { ...line.author, cut: true }),
    (line) => (line.cut = true),
  ];
  for (const change of changes) {
    const { at, input } = await reading(CONFIRMED);
    change(at(lines.confirmation));
    expect(refreshFollowups({ ...input(), recorded: CORRECTED })).toMatchObject([
      { status: 'unresolved', reason: 'unapproved-replacement' },
    ]);
    expect(refreshFollowups(input())).toMatchObject([
      { status: 'inaccessible', reason: 'approval' },
    ]);
  }
  // Shortened by the server, with no day of its own left: that day may have been the one
  // asked about, so its stamp alone does not put it after that day.
  {
    const { at, input } = await reading(CONFIRMED);
    const confirmation = at(lines.confirmation);
    confirmation.cut = true;
    delete confirmation.valid;
    delete confirmation.date;
    expect(refreshFollowups(input())).toMatchObject([
      { status: 'inaccessible', reason: 'approval' },
    ]);
    // Its stamp still says that it was not on record the day before.
    expect(refreshFollowups({ ...input(), recorded: CORRECTED })).toMatchObject([
      { status: 'unresolved', reason: 'unapproved-replacement' },
    ]);
    const correction = at(lines.correction);
    correction.cut = true;
    delete correction.valid;
    delete correction.date;
    expect(refreshFollowups({ ...input(), recorded: CORRECTED })).toMatchObject([
      { status: 'inaccessible', reason: 'replacement' },
    ]);
    expect(refreshFollowups({ ...input(), recorded: BEFORE })).toMatchObject([
      { status: 'answered', reason: 'endorsed' },
    ]);
  }
  // An endorsement that the record names, shortened to no pointers at all: it is judged by
  // its stamp all the same.
  {
    const { at, input } = await reading(CONFIRMED);
    const approval = at(lines.approval);
    approval.cut = true;
    approval.pointers = [];
    expect(refreshFollowups({ ...input(), recorded: '2026-01-10' })).toMatchObject([
      { status: 'unresolved', reason: 'no-approval' },
    ]);
    expect(refreshFollowups({ ...input(), recorded: BEFORE })).toMatchObject([
      { status: 'inaccessible', reason: 'approval' },
    ]);
    // A record that does not name it cannot tell either: a shortened line may be an
    // endorsement whose pointer was left out. Missing data, though no gap was reported.
    expect(
      refreshFollowups({ ...input([{ ...KEPT, approvals: [] }]), recorded: BEFORE }),
    ).toMatchObject([{ status: 'inaccessible', reason: 'incomplete' }]);
    expect(
      refreshFollowups({ ...input([{ ...KEPT, approvals: [] }]), recorded: '2026-01-10' }),
    ).toMatchObject([{ status: 'unresolved', reason: 'no-approval' }]);
  }
  // Shortened in a part only, with its own late stamp: the day left out may be the one
  // asked about, so the stamp does not put it later.
  for (const change of [
    (line: ObsLine) => (line.author = { ...line.author, cut: true }),
    (line: ObsLine) => (line.loc = { ...line.loc, cut: true }),
    (line: ObsLine) => (line.pointers = [{ ...pointer(line), cut: true }]),
  ]) {
    const { at, input } = await reading(CONFIRMED);
    const confirmation = at(lines.confirmation);
    change(confirmation);
    delete confirmation.valid;
    expect(refreshFollowups(input())).toMatchObject([
      { status: 'inaccessible', reason: 'approval' },
    ]);
    expect(refreshFollowups({ ...input(), recorded: CORRECTED })).toMatchObject([
      { status: 'unresolved', reason: 'unapproved-replacement' },
    ]);
    const correction = at(lines.correction);
    change(correction);
    delete correction.valid;
    expect(refreshFollowups({ ...input(), recorded: CORRECTED })).toMatchObject([
      { status: 'inaccessible', reason: 'replacement' },
    ]);
  }
  // A line the server shortened may lack what would rule it out: nothing is known of it.
  for (const change of [
    (line: ObsLine) => (line.cut = true),
    (line: ObsLine) => (line.author = { ...line.author, cut: true }),
  ]) {
    const { at, now } = await reading(CONFIRMED);
    const confirmation = at(lines.confirmation);
    change(confirmation);
    confirmation.provenance = 'inferred';
    delete confirmation.valid;
    confirmation.written = ON;
    expect(now()).toBe('inaccessible/approval');
  }
  // An agent's endorsement approves nothing, so what else is unknown of it does not matter.
  for (const change of [
    (line: ObsLine) => (line.written = '2026-03'),
    (line: ObsLine) => (line.pointers = [{ ...pointer(line), resolved: false }]),
    (line: ObsLine) => (line.superseded_by = [{ ...line.loc, note: 'projects/exit.md' }]),
  ]) {
    const { at, now } = await reading(CONFIRMED);
    at(lines.confirmation).author = at(lines.report).author;
    change(at(lines.confirmation));
    expect(now()).toBe('unresolved/unapproved-replacement');
  }
});

it('takes no shortened line for proof that nobody endorsed the answer', async () => {
  const bare = [{ ...KEPT, approvals: [] }];
  const changes: Array<[string, (line: ObsLine) => void]> = [
    ['whole', () => undefined],
    ['the line', (line) => (line.cut = true)],
    ['its place', (line) => (line.loc = { ...line.loc, cut: true })],
    ['its author', (line) => (line.author = { ...line.author, cut: true })],
    ['its days', (line) => (line.valid = { from: '2026-01-11', cut: true })],
    [
      'a pointer',
      (line) =>
        (line.pointers = [
          {
            type: 'supersedes',
            target: 'Entrance',
            line_id: 'ffffffffffff',
            resolved: true,
            cut: true,
          },
        ]),
    ],
  ];
  for (const [what, change] of changes) {
    const { at, now } = await reading(BEFORE);
    // Nothing on the line says that it endorses the report: the pointer was left out.
    const approval = at(lines.approval);
    approval.pointers = [];
    change(approval);
    expect([what, now(bare)]).toEqual([
      what,
      what === 'whole' ? 'unresolved/no-approval' : 'inaccessible/incomplete',
    ]);
  }
});

it('rests no finding on a line that the server shortened in any part', async () => {
  const parts: Array<[string, (line: ObsLine) => void]> = [
    ['the line', (line) => (line.cut = true)],
    ['its place', (line) => (line.loc = { ...line.loc, cut: true })],
    ['its author', (line) => (line.author = { ...line.author, cut: true })],
    ['its days', (line) => line.valid && (line.valid = { ...line.valid, cut: true })],
    ['a pointer', (line) => (line.pointers = [...line.pointers, { ...NOWHERE, cut: true }])],
  ];
  const rests: Array<[string, string]> = [
    [lines.question, 'inaccessible/question'],
    [lines.report, 'inaccessible/answer'],
    [lines.correction, 'inaccessible/replacement'],
    [lines.confirmation, 'inaccessible/approval'],
  ];
  for (const [what, shorten] of parts) {
    for (const [id, expected] of rests) {
      const { at, now } = await reading(CONFIRMED);
      expect(now()).toBe('replaced/endorsed');
      shorten(at(id));
      expect([what, id, now()]).toEqual([what, id, expected]);
    }
  }
});

it('takes no line it cannot find for proof that nobody endorsed the correction', async () => {
  // The line may be the endorsement, and nothing tells which line it is: no approval was
  // found, and that is no finding. With its id, the line is known to be the endorsement,
  // and without its text it cannot be shown or checked.
  const changes: Array<[string, string, (line: ObsLine, text: Map<number, string>) => void]> = [
    [
      'its id was left out',
      'inaccessible/incomplete',
      (line) => {
        delete line.loc.line_id;
        line.loc.cut = true;
      },
    ],
    ['it has no id', 'inaccessible/incomplete', (line) => delete line.loc.line_id],
    [
      'it is placed in another note',
      'inaccessible/incomplete',
      (line) => (line.loc = { ...line.loc, note: 'projects/x.md' }),
    ],
    ['it has no line numbers', 'inaccessible/approval', (line) => delete line.loc.lines],
    [
      'its text was not read',
      'inaccessible/approval',
      (line, text) => text.delete(line.loc.lines?.[0] ?? 0),
    ],
  ];
  for (const [what, expected, change] of changes) {
    const { at, input, entrance } = await reading(CONFIRMED);
    change(at(lines.confirmation), entrance.text);
    const status = (recorded: string) => {
      const [first] = refreshFollowups({ ...input(), recorded });
      return `${first?.status ?? ''}/${first?.reason ?? ''}`;
    };
    // The reading reports no gap, and still it does not show that there is no endorsement.
    expect([what, status(CONFIRMED)]).toEqual([what, expected]);
    // The day before, the line was not on record by its stamp: nothing is missing.
    expect([what, status(CORRECTED)]).toEqual([what, 'unresolved/unapproved-replacement']);
  }
});

it('takes no line the loader left out for proof either, by the text of the note', async () => {
  const number = (read: ReadResult, id: string) =>
    read.lines?.find((one) => one.loc.line_id === id)?.loc.lines?.[0] ?? 0;
  // What the server may answer for the endorsement of the correction. The loader keeps no
  // observation without line numbers and reports no gap for it.
  const served: Array<[string, (read: ReadResult) => void]> = [
    [
      'a shortened place without line numbers',
      (read) => {
        const line = read.lines?.find((one) => one.loc.line_id === lines.confirmation);
        if (!line) throw new Error('Missing line');
        line.loc.cut = true;
        delete line.loc.lines;
      },
    ],
    [
      'no observation at all for the line of text',
      (read) => {
        read.lines = (read.lines ?? []).filter((one) => one.loc.line_id !== lines.confirmation);
      },
    ],
  ];
  for (const [what, change] of served) {
    const { project, entrance, input } = await reading(CONFIRMED, change);
    expect(project.gaps).toEqual([]);
    expect(entrance.lines.map((one) => one.loc.line_id)).not.toContain(lines.confirmation);
    const status = (recorded: string) => {
      const [first] = refreshFollowups({ ...input(), recorded });
      return `${first?.status ?? ''}/${first?.reason ?? ''}`;
    };
    // The text of the note still has a line that reads as an observation there.
    expect([what, status(CONFIRMED)]).toEqual([what, 'inaccessible/incomplete']);
    // By its own stamp that line was written down on the 11th: the day before, nothing is missing.
    expect([what, status(CORRECTED)]).toEqual([what, 'unresolved/unapproved-replacement']);
  }
  // Text that is no observation is no sign of one: prose, a checkbox, a link, an empty tag,
  // and an example in fenced code, which the server does not read as a line either.
  const plain = await reading(CORRECTED, (read) => {
    const last = Math.max(...(read.lines ?? []).map((one) => one.loc.lines?.[1] ?? 0));
    const more = [
      'Notes on the gate.',
      '- [ ] ask Nora',
      '- [x] asked',
      '- [see](https://example.org)',
      '- [decision]',
      '```md',
      '- [endorsed] An example of an endorsement #stated (by:nora 2026-01-12) (2026-01-12)',
      '```',
    ];
    read.text = `${read.text.replace(/\n$/, '')}\n${more.join('\n')}\n`;
    expect(number(read, lines.correction)).toBeLessThanOrEqual(last);
  });
  expect(plain.now()).toBe('unresolved/unapproved-replacement');
  // Without the start of the note, a fence cannot be told from its end: the example counts.
  plain.entrance.text.delete(1);
  expect(plain.now()).toBe('inaccessible/incomplete');
  // A line that reads as one, without a stamp to put it later, is.
  for (const [raw, expected] of [
    ['- [endorsed] Looks closed to me', 'inaccessible/incomplete'],
    ['- [endorsed] Looks closed to me #stated (by:nora 2026-03-10)', 'inaccessible/incomplete'],
    [
      '- [endorsed] Looks closed to me #stated (by:nora 2026-03-11)',
      'unresolved/unapproved-replacement',
    ],
    [
      '- [endorsed] Looks closed to me #stated (by:nora 2026-03-10) (2026-03-12)',
      'unresolved/unapproved-replacement',
    ],
    [
      '- [endorsed] @effective:2026-02-17 Closed #stated (by:nora 2026-03-10)',
      'unresolved/unapproved-replacement',
    ],
  ] as const) {
    const some = await reading(CORRECTED);
    some.entrance.text.set(90, raw);
    expect([raw, some.now()]).toEqual([raw, expected]);
  }
});

it('starts a line it has as text only on its trailing date, as the server does', async () => {
  // The day the report was made, from what was written down by 9 March: the endorsement
  // starts a day later, and the proposal of 9 March has no `@effective`, only its date.
  const day = '2026-01-10';
  const on = (input: RefreshInput, asOf: string) => {
    const [first] = refreshFollowups({ ...input, asOf });
    return `${first?.status ?? ''}/${first?.reason ?? ''}`;
  };
  const status = (input: RefreshInput) => on(input, day);
  const read = await reading(EDITED);
  expect(read.at(lines.proposal).valid).toEqual({ from: '2026-03-09' });
  expect(status(read.input())).toBe('unresolved/no-approval');
  // The server gives no observation for the proposal, and the text of the note has it.
  const bare = await reading(EDITED, (answer) => {
    answer.lines = (answer.lines ?? []).filter((one) => one.loc.line_id !== lines.proposal);
  });
  expect(bare.project.gaps).toEqual([]);
  expect(bare.entrance.lines.map((one) => one.loc.line_id)).not.toContain(lines.proposal);
  expect([...bare.entrance.text.values()].filter((raw) => raw.includes('[proposal]'))).toEqual([
    '- [proposal] Fit a second turnstile beside [[Entrance#^032fa04e8ba0]] #inferred (by:scout 2026-03-09) (2026-03-09)',
  ]);
  expect(status(bare.input())).toBe('unresolved/no-approval');
  // On its date the line has started, and it may be an endorsement that was not read.
  const open = [{ ...KEPT, approvals: [] }];
  read.drop(lines.approval);
  bare.drop(lines.approval);
  expect(on(read.input(open), '2026-03-09')).toBe('unresolved/no-approval');
  expect(on(bare.input(open), '2026-03-09')).toBe('inaccessible/incomplete');
  expect(on(bare.input(open), '2026-03-08')).toBe('unresolved/no-approval');
  // The trailing date is the start only of a line without `@effective`.
  for (const [raw, expected] of [
    ['- [endorsed] Open #stated (by:nora 2026-01-10) (2026-01-10)', 'inaccessible/incomplete'],
    ['- [endorsed] Open #stated (by:nora 2026-01-10) (2026-01-11)', 'unresolved/no-approval'],
    ['- [endorsed] Open #stated (by:nora 2026-01-10) (2026-02)', 'unresolved/no-approval'],
    ['- [endorsed] Open #stated (by:nora 2026-01-10) (2026-01)', 'inaccessible/incomplete'],
    [
      '- [endorsed] @effective:2026-01-10 Open #stated (by:nora 2026-01-10) (2026-01-11)',
      'inaccessible/incomplete',
    ],
    [
      '- [endorsed] @effective:2026-01-11 Open #stated (by:nora 2026-01-10) (2026-01-10)',
      'unresolved/no-approval',
    ],
    ['- [endorsed] Open #stated (by:nora 2026-01-10)', 'inaccessible/incomplete'],
  ] as const) {
    const some = await reading(EDITED);
    some.entrance.text.set(90, raw);
    expect([raw, status(some.input())]).toEqual([raw, expected]);
  }
});

it('rules out a line that was written down later by its id and stamp, without its text', async () => {
  // The correction is on file without its text. By its stamp it was written on 10 March.
  const { at, entrance, input } = await reading(CONFIRMED);
  entrance.text.delete(at(lines.correction).loc.lines?.[0] ?? 0);
  const status = (recorded: string, kept = [KEPT]) => {
    const [first] = refreshFollowups({ ...input(kept), recorded });
    return `${first?.status ?? ''}/${first?.reason ?? ''}`;
  };
  expect(status(BEFORE)).toBe('answered/endorsed');
  expect(status(CORRECTED)).toBe('inaccessible/replacement');
  // The report names it by a place the server shortened. The id still finds the line and
  // its stamp: later it is not on record, and once it is, the place is not good enough.
  const named = await reading(CONFIRMED);
  named.at(lines.report).superseded_by = [{ ...named.at(lines.correction).loc, cut: true }];
  const [then] = refreshFollowups({ ...named.input(), recorded: BEFORE });
  expect(`${then?.status ?? ''}/${then?.reason ?? ''}`).toBe('answered/endorsed');
  expect(named.now()).toBe('inaccessible/replacement');
  // The same of the endorsement that the record names, written down on 12 January.
  const other = await reading(BEFORE);
  other.entrance.text.delete(other.at(lines.approval).loc.lines?.[0] ?? 0);
  const [early] = refreshFollowups({ ...other.input(), recorded: '2026-01-10' });
  expect(`${early?.status ?? ''}/${early?.reason ?? ''}`).toBe('unresolved/no-approval');
  expect(other.now()).toBe('inaccessible/approval');
  // And of one without line numbers, which the reading still knows by its id.
  delete other.at(lines.approval).loc.lines;
  const [still] = refreshFollowups({ ...other.input(), recorded: '2026-01-10' });
  expect(`${still?.status ?? ''}/${still?.reason ?? ''}`).toBe('unresolved/no-approval');
});

it('keeps a pointer in doubt while another note of the title may hold the line', async () => {
  const copy = 'projects/entrance-copy.md';
  const twin = async (change: (lines: ObsLine[], text: Map<number, string>) => ObsLine[]) => {
    const all = await reading(BEFORE);
    const text = new Map(all.entrance.text);
    const copied = structuredClone(all.entrance.lines).map((one) => ({
      ...one,
      loc: { ...one.loc, note: copy },
    }));
    all.project.notes.push({ ...all.entrance, path: copy, text, lines: change(copied, text) });
    return all.now();
  };
  const report = (all: ObsLine[]) => {
    const found = all.find((one) => one.loc.line_id === lines.report);
    if (!found) throw new Error('Missing line');
    return found;
  };
  expect(await twin((all) => all)).toBe('inaccessible/approval');
  // The copy of the report came without its text: it is the same line all the same.
  expect(
    await twin((all, text) => {
      text.delete(report(all).loc.lines?.[0] ?? 0);
      return all;
    }),
  ).toBe('inaccessible/approval');
  // Without its id, the line may be the report: it cannot be told that it is not.
  expect(
    await twin((all) => {
      delete report(all).loc.line_id;
      return all;
    }),
  ).toBe('inaccessible/approval');
  // The loader has no observation for it, and the text has the line.
  expect(await twin((all) => all.filter((one) => one !== report(all)))).toBe(
    'inaccessible/approval',
  );
  // Its place was shortened, and what is left of the id is not the id.
  expect(
    await twin((all) => {
      report(all).loc = { ...report(all).loc, line_id: lines.report.slice(0, 5), cut: true };
      return all;
    }),
  ).toBe('inaccessible/approval');
  // It is placed in a note that the reading does not have.
  expect(
    await twin((all) => {
      report(all).loc = { ...report(all).loc, note: 'projects/elsewhere.md' };
      return all;
    }),
  ).toBe('inaccessible/approval');
  // The other note is whole and has no such line: the title alone puts nothing in doubt.
  expect(
    await twin((all, text) => {
      const gone = all.filter((one) => one.loc.line_id !== lines.question);
      for (const one of gone) text.delete(one.loc.lines?.[0] ?? 0);
      return all.filter((one) => one.loc.line_id === lines.question);
    }),
  ).toBe('answered/endorsed');
});

it('keeps a pointer in doubt while a note of the title was not read to its end', async () => {
  const copy = 'projects/entrance-copy.md';
  const gate = 'projects/gate.md';
  // The first reading from a server with more notes, each with the lines of `Entrance`
  // under a title of its own. `served` changes an answer to `read` before the loader has it.
  const among = async (
    more: Record<string, string>,
    served: (read: ReadResult, path: string) => void,
  ) => {
    const captured = turnstileClient(BEFORE);
    const get: ApiClient['get'] = async (route, query, options) => {
      const page = structuredClone(await captured.get(route, query, options));
      if (route !== 'graph') return page;
      const [listing] = (page as Graph).vaults;
      const [folder] = listing?.folders ?? [];
      const [listed] = folder?.notes ?? [];
      if (!listing || !folder || !listed) throw new Error('Missing note');
      for (const [path, title] of Object.entries(more)) {
        folder.notes.push({ ...listed, path, title });
        listing.notes += 1;
      }
      return page;
    };
    const call: ApiClient['call'] = async (tool, args, options) => {
      const path = tool === 'read' ? ((args as ReadArgs).note ?? '') : '';
      const asked = path in more ? ({ ...args, note } as typeof args) : args;
      const answer = structuredClone(await captured.call(tool, asked, options));
      if (tool !== 'read') return answer;
      const read = answer as ReadResult;
      if (!('note' in read.loc)) throw new Error('Missing note');
      read.loc.note = path;
      for (const line of read.lines ?? []) line.loc.note = path;
      served(read, path);
      return answer;
    };
    const project = await loadProject({ ...captured, get, call }, { vault, folder: null });
    expect(project.notes.map((one) => [one.path, one.title])).toEqual(
      [...Object.entries(more), [note, 'Entrance']].sort(([a = ''], [b = '']) => (a < b ? -1 : 1)),
    );
    const status = (gaps = project.gaps) => {
      const [first] = refreshFollowups({
        project: { ...project, gaps },
        asOf: ON,
        recorded: BEFORE,
        kept: [KEPT],
      });
      return `${first?.status ?? ''}/${first?.reason ?? ''}`;
    };
    return { project, status };
  };
  // The answer ends after the question in line 12: the report and its endorsement do not come.
  const upTo = (read: ReadResult, last: number) => {
    read.text = `${read.text.split('\n').slice(0, last).join('\n')}\n`;
    read.lines = (read.lines ?? []).filter((one) => (one.loc.lines?.[1] ?? 0) <= last);
  };
  const stopped = (read: ReadResult) => {
    upTo(read, 12);
    read.truncated = true;
  };
  const shortened = (read: ReadResult) => {
    upTo(read, 12);
    read.cut = true;
  };
  const failed = () => {
    throw new Error('no answer');
  };
  const twice = { [copy]: 'Entrance' };
  const only =
    (path: string, change: (read: ReadResult) => void) => (read: ReadResult, at: string) => {
      if (at === path) change(read);
    };

  // Read whole, the second `Entrance` has the report too: the pointer may mean either.
  const whole = await among(twice, () => undefined);
  expect(whole.project.gaps).toEqual([]);
  expect(whole.status()).toBe('inaccessible/approval');
  // It is whole and ends after the question: the title alone puts nothing in doubt.
  const short = await among(
    twice,
    only(copy, (read) => upTo(read, 12)),
  );
  expect(short.project.gaps).toEqual([]);
  expect(short.status()).toBe('answered/endorsed');

  // It was not read to its end, and the report may be in the part that did not come.
  const partly = await among(twice, only(copy, stopped));
  expect(partly.project.gaps).toEqual([{ kind: 'note', note: copy, title: 'Entrance' }]);
  expect(partly.status()).toBe('inaccessible/approval');
  // The server shortened its answer to the size limit.
  const cut = await among(twice, only(copy, shortened));
  expect(cut.project.gaps).toEqual([{ kind: 'cut', what: 'note', note: copy }]);
  expect(cut.status()).toBe('inaccessible/approval');
  // It could not be read at all.
  const unread = await among(twice, only(copy, failed));
  expect(unread.project.gaps).toMatchObject([{ kind: 'note', note: copy, title: 'Entrance' }]);
  expect(unread.project.gaps).toHaveLength(1);
  expect(unread.status()).toBe('inaccessible/approval');

  // A gap of a note with another title is no doubt about which `Entrance` is meant, and
  // neither is a gap of the note that has the report.
  for (const change of [stopped, shortened, failed]) {
    const other = await among({ ...twice, [gate]: 'Gate' }, (read, at) => {
      if (at === gate) change(read);
      if (at === copy) upTo(read, 12);
    });
    expect(other.project.gaps).toMatchObject([{ note: gate }]);
    expect(other.project.gaps).toHaveLength(1);
    expect(other.status()).toBe('answered/endorsed');
  }
  for (const flag of ['truncated', 'cut'] as const) {
    const own = await among(twice, (read, at) => {
      if (at === copy) upTo(read, 12);
      else read[flag] = true;
    });
    expect(own.project.gaps).toMatchObject([{ note }]);
    expect(own.project.gaps).toHaveLength(1);
    expect(own.status()).toBe('answered/endorsed');
  }
  // A shortened answer that names no note may be of any note. One of a queue is of none.
  expect(short.status([{ kind: 'cut', what: 'note' }])).toBe('inaccessible/approval');
  expect(short.status([{ kind: 'cut', what: 'drift' }])).toBe('answered/endorsed');
  // With one note of the title there is no other to mean.
  const single = await among({ [gate]: 'Gate' }, only(gate, shortened));
  expect(single.status()).toBe('answered/endorsed');
  expect(single.status([{ kind: 'cut', what: 'note' }])).toBe('answered/endorsed');
});

it('keeps a title in doubt in one folder, where a note of that title may lie outside it', async () => {
  const copy = 'archive/copy.md';
  // The ids a server gives the endorsement once it names the note of the report like this.
  const paths = {
    'projects/entrance': 'bf2aa2371a69',
    'projects/entrance.md': '0f4d7f0f1eae',
    'Projects/Entrance': 'fe65c5e96937',
    'projects/Entrance.md': '476f42d36650',
  };
  type Change = (read: ReadResult) => void;
  // The first reading from a server whose vault has these notes, each with the lines of
  // `Entrance` after its change, read as the whole vault or as one folder of it. The server
  // lists the notes of the folder asked for, and counts every top folder of the vault.
  const quay = async (notes: Record<string, Change>, folder: string | null) => {
    const captured = turnstileClient(BEFORE);
    const all = Object.keys(notes).sort();
    const top = (path: string) => path.slice(0, path.indexOf('/'));
    const tops = [...new Set(all.map(top))];
    const get: ApiClient['get'] = async (route, query, options) => {
      const page = structuredClone(await captured.get(route, query, options));
      if (route !== 'graph') return page;
      const [listing] = (page as Graph).vaults;
      const [listed] = listing?.folders?.[0]?.notes ?? [];
      if (!listing || !listed) throw new Error('Missing note');
      const asked = (query as { folder?: string }).folder;
      listing.folder_index = tops.map((path) => ({
        path,
        notes: all.filter((one) => top(one) === path).length,
      }));
      listing.folders = tops
        .filter((path) => asked === undefined || path === asked)
        .map((path) => ({
          path,
          notes: all.filter((one) => top(one) === path).map((one) => ({ ...listed, path: one })),
        }));
      listing.notes = listing.folders.reduce((sum, one) => sum + one.notes.length, 0);
      return page;
    };
    const call: ApiClient['call'] = async (tool, args, options) => {
      if (tool !== 'read') return captured.call(tool, args, options);
      const path = (args as ReadArgs).note ?? '';
      const change = notes[path];
      if (!change) throw new Error(`no note ${path}`);
      const answer = structuredClone(await captured.call(tool, { ...args, note }, options));
      const read = answer as ReadResult;
      if (!('note' in read.loc)) throw new Error('Missing note');
      read.loc.note = path;
      for (const line of read.lines ?? []) line.loc.note = path;
      change(read);
      return answer;
    };
    const project = await loadProject({ ...captured, get, call }, { vault, folder });
    const refreshed = (approvals: string[] = [lines.approval]) =>
      refreshFollowups({
        project,
        asOf: ON,
        recorded: BEFORE,
        kept: [{ ...KEPT, approvals: approvals.map(ref) }],
      });
    const status = (approvals?: string[]) => {
      const [first] = refreshed(approvals);
      return `${first?.status ?? ''}/${first?.reason ?? ''}`;
    };
    return { project, refreshed, status };
  };
  // As captured: `[[Entrance#^…]]` names the note of the report by its title.
  const titled: Change = () => undefined;
  // The endorsement names it by its path, which gives the line another id (contract 4.4).
  const pathed =
    (form: keyof typeof paths): Change =>
    (read) => {
      const line = (read.lines ?? []).find((one) => one.loc.line_id === lines.approval);
      if (!line) throw new Error('Missing line');
      line.loc.line_id = paths[form];
      line.pointers = [{ ...pointer(line), target: form }];
      read.text = read.text.replace(
        `[[Entrance#^${lines.report}]]`,
        `[[${form}#^${lines.report}]]`,
      );
      expect(read.text).toContain(`[[${form}#^${lines.report}]]`);
    };
  // The note ends after the question in line 12: it has neither the report nor its endorsement.
  const ends: Change = (read) => {
    read.text = `${read.text.split('\n').slice(0, 12).join('\n')}\n`;
    read.lines = (read.lines ?? []).filter((one) => (one.loc.lines?.[1] ?? 0) <= 12);
  };
  const projects = (all: Loaded) => all.notes.map((one) => [one.path, one.title]);

  // A copy of the note outside the folder: the same title, and the same report by its id.
  // The server means the first note of the title in path order that holds the line, and
  // says of the pointer only that it found one.
  const twice = { [copy]: titled, [note]: titled };
  const vaulted = await quay(twice, null);
  expect(projects(vaulted.project)).toEqual([
    [copy, 'Entrance'],
    [note, 'Entrance'],
  ]);
  expect(vaulted.project.gaps).toEqual([]);
  expect(vaulted.status()).toBe('inaccessible/approval');
  // One folder of it: the reading is whole for what was asked, and has no note of the copy.
  const foldered = await quay(twice, 'projects');
  expect(projects(foldered.project)).toEqual([[note, 'Entrance']]);
  expect(foldered.project.gaps).toEqual([]);
  expect(foldered.project.folders).toEqual([
    { path: 'archive', notes: 1 },
    { path: 'projects', notes: 1 },
  ]);
  expect(foldered.status()).toBe('inaccessible/approval');
  // Nothing is taken for approved or for taken back: the endorsement is not shown as either.
  expect(foldered.refreshed()).toMatchObject([
    { answer: { line: lines.report, state: 'holds' }, approvals: [] },
  ]);
  const shown = view({ project: foldered.project, asOf: ON, recorded: BEFORE, kept: [KEPT] });
  await userEvent.setup().click(screen.getByText('Recheck answers set aside'));
  expect(screen.getByText('Could not be checked')).toBeVisible();
  expect(screen.getByText(/^An endorsement could not be checked, so whether/)).toBeVisible();
  expect(screen.queryByText('Still answered')).toBeNull();
  shown.unmount();
  // A record that names no endorsement changes nothing: the line read may still be one.
  expect(foldered.status([])).toBe('inaccessible/approval');

  // With the path of the note the pointer is of one note, whatever else has the title.
  for (const form of ['projects/entrance', 'projects/entrance.md'] as const) {
    const named = { [copy]: titled, [note]: pathed(form) };
    for (const folder of [null, 'projects']) {
      const all = await quay(named, folder);
      expect(all.project.notes).toHaveLength(folder === null ? 2 : 1);
      expect(all.project.gaps).toEqual([]);
      for (const kept of [[paths[form]], []]) {
        expect([form, folder, all.status(kept)]).toEqual([form, folder, 'answered/endorsed']);
        expect(all.refreshed(kept)).toMatchObject([
          { approvals: [{ note, line: paths[form], state: 'holds', of: ref(lines.report) }] },
        ]);
        expect(all.refreshed(kept)[0]?.approvals).toHaveLength(1);
      }
    }
    // A path the server found no line by is in doubt, as it is with the whole vault read.
    for (const folder of [null, 'projects']) {
      const lost = await quay(
        {
          [note]: (read) => {
            pathed(form)(read);
            const line = (read.lines ?? []).find((one) => one.loc.line_id === paths[form]);
            if (!line) throw new Error('Missing line');
            line.pointers = [{ ...pointer(line), resolved: false }];
          },
        },
        folder,
      );
      expect([form, folder, lost.status([paths[form]])]).toEqual([
        form,
        folder,
        'inaccessible/approval',
      ]);
    }
    // A path of another note is no pointer at this one.
    const other = await quay({ [copy]: pathed(form), [note]: ends }, null);
    expect(other.status([paths[form]])).toBe('inaccessible/answer');
  }
  // In the folder, the path names the note and the title does not, in a reading of one note.
  const alone = await quay({ [note]: pathed('projects/entrance') }, 'projects');
  expect(alone.status([paths['projects/entrance']])).toBe('answered/endorsed');
  // The server reads a path by its letters as they are. In another case the name is no
  // path of the note: it is found as a title, which a note outside the folder may have.
  for (const form of ['Projects/Entrance', 'projects/Entrance.md'] as const) {
    const cased = await quay({ [note]: pathed(form) }, 'projects');
    expect([form, cased.status([paths[form]])]).toEqual([form, 'inaccessible/approval']);
  }

  // The other note of the title is whole and has no such line. With the whole vault read,
  // the id tells which note is meant. In the folder the reading is the same as with the
  // copy that has the report, so it cannot tell.
  const short = { [copy]: ends, [note]: titled };
  const settled = await quay(short, null);
  expect(projects(settled.project)).toEqual([
    [copy, 'Entrance'],
    [note, 'Entrance'],
  ]);
  expect(settled.project.gaps).toEqual([]);
  expect(settled.status()).toBe('answered/endorsed');
  const unseen = await quay(short, 'projects');
  expect(unseen.project).toEqual(foldered.project);
  expect(unseen.status()).toBe('inaccessible/approval');
  // And so it is with no other note in the vault at all.
  const single = { [note]: titled };
  expect((await quay(single, null)).status()).toBe('answered/endorsed');
  expect((await quay(single, 'projects')).status()).toBe('inaccessible/approval');
});

it('tells an approval that was taken back from one that never was', async () => {
  const { at, replace, input } = await reading(CONFIRMED);
  replace('aaaaaaaaaaaa', at(lines.confirmation));
  expect(refreshFollowups(input())).toMatchObject([
    {
      status: 'unresolved',
      reason: 'replacement-approval-withdrawn',
      approvals: [
        { line: lines.approval, state: 'holds' },
        { line: lines.confirmation, state: 'withdrawn', by: [{ line: 'aaaaaaaaaaaa' }] },
      ],
    },
  ]);
  // Shortened, the line that took the endorsement back proves nothing either way.
  const other = await reading(CONFIRMED);
  const taker = other.replace('aaaaaaaaaaaa', other.at(lines.confirmation));
  taker.author = { ...taker.author, cut: true };
  expect(other.now()).toBe('inaccessible/approval');
  view(input());
  await userEvent.setup().click(screen.getByText('Recheck answers set aside'));
  expect(screen.getByText(/every endorsement of that line by a person has ended/)).toBeVisible();
  expect(screen.queryByText(/has no endorsement of that line/)).toBeNull();
});

it('reads a line that replaces the question, too', async () => {
  const { at, now, input } = await reading(BEFORE);
  expect(now()).toBe('answered/endorsed');
  // The report itself replaces the question: that is how an answer is often written.
  const question = at(lines.question);
  question.superseded_by = [at(lines.report).loc];
  expect(now()).toBe('answered/endorsed');
  // Another line does, in a note that was not read: it may answer otherwise.
  question.superseded_by = [{ ...question.loc, note: 'projects/exit.md', line_id: 'ffffffffffff' }];
  expect(now()).toBe('inaccessible/question-replacement');
  // The card does not say that the answer may not hold while it shows that it does.
  view(input());
  await userEvent.setup().click(screen.getByText('Recheck answers set aside'));
  const card = within(screen.getByRole('article'));
  expect(card.getByText('Could not be checked')).toBeVisible();
  expect(card.getByText(/A line that replaces the question could not be checked/)).toBeVisible();
  expect(card.queryByText(/Whether the answer holds is not known/)).toBeNull();
  expect(card.getByText('Cited answer · holds on this day')).toBeVisible();
  // A replacement of the answer that could not be read comes first: less is known then.
  at(lines.report).superseded_by = [{ ...question.loc, note: 'projects/exit.md' }];
  expect(now()).toBe('inaccessible/replacement');
});

it('judges a stated answer by itself, and its end as an end', async () => {
  const stated = await reading(BEFORE);
  stated.at(lines.report).provenance = 'stated';
  expect(stated.now([{ ...KEPT, approvals: [] }])).toBe('answered/stated');
  // An end with no replacement named: the server says it stopped holding.
  stated.at(lines.report).valid = { from: '2026-01-10', to: '2026-02-17' };
  expect(stated.now()).toBe('answered/stated');
  stated.at(lines.report).valid = { from: '2026-01-10', to: ON };
  expect(refreshFollowups(stated.input())).toMatchObject([
    { status: 'unresolved', reason: 'ended', answer: { state: 'ended' }, replacements: [] },
  ]);
  // A stated answer gives way to an inference that replaces it, too.
  const corrected = await reading(CORRECTED);
  corrected.at(lines.report).provenance = 'stated';
  expect(corrected.now()).toBe('unresolved/unapproved-replacement');
});

it('asks for one day, from what was written down by another', async () => {
  const { input, now } = await reading(CONFIRMED);
  const on = (asOf: string, recorded?: string) => {
    const { project, kept } = input();
    const [first] = refreshFollowups({ project, kept, asOf, ...(recorded ? { recorded } : {}) });
    return first ? `${first.status}/${first.reason} ${first.asOf} ${first.recorded}` : 'none';
  };
  expect(now()).toBe('replaced/endorsed');
  // The correction starts on 16 February: the day before, the report still holds.
  expect(on('2026-02-15', CONFIRMED)).toBe('answered/endorsed 2026-02-15 2026-03-11');
  expect(on(ON, CORRECTED)).toBe('unresolved/unapproved-replacement 2026-02-16 2026-03-10');
  expect(on(ON, BEFORE)).toBe('answered/endorsed 2026-02-16 2026-03-09');
  // Without a second day, what was written down by the day asked about.
  expect(on(ON)).toBe('answered/endorsed 2026-02-16 2026-02-16');
  expect(on(CONFIRMED)).toBe('replaced/endorsed 2026-03-11 2026-03-11');
  expect(on('2026-02-30', CONFIRMED)).toBe('none');
  expect(on(ON, 'today')).toBe('none');
});

it('never opens a dismissal again', async () => {
  const dismissed: Kept = { ...KEPT, disposition: 'dismissed' };
  const other: Kept = { ...KEPT, answer: ref(lines.approval), approvals: [] };
  for (const recorded of RECORDED) {
    const { input, project } = await reading(recorded);
    for (const reads of [project, { ...project, notes: [] }]) {
      const result = refreshFollowups({ ...input([dismissed, other]), project: reads });
      expect(result.map((one) => one.status === 'dismissed')).toEqual([true, false]);
      expect(result[0]).toEqual({
        records: [0],
        kind: 'question',
        status: 'dismissed',
        reason: 'dismissed',
        asOf: ON,
        recorded,
        replacements: [],
        approvals: [],
      });
    }
    // A record of the same question and answer does not bring it back, before or after.
    for (const kept of [
      [KEPT, dismissed],
      [dismissed, KEPT],
    ]) {
      expect(refreshFollowups(input(kept))).toMatchObject([
        { records: [0, 1], status: 'dismissed' },
      ]);
    }
    expect(refreshFollowups(input([KEPT]))[0]?.status).not.toBe('dismissed');
  }
});

it('dismisses a follow-up whose answer was set aside and then replaced', async () => {
  const before = await reading(BEFORE);
  const work = [
    {
      original: ref(lines.question),
      kind: 'question' as const,
      answers: [{ ref: ref(lines.report), position: 'open' }],
    },
  ];
  const [first] = buildFollowups({ project: before.project, asOf: BEFORE, work });
  if (!first) throw new Error('Missing follow-up');
  const kept = keepFollowup({ project: before.project, asOf: BEFORE }, first);
  expect(kept).toEqual([KEPT]);
  // The next day the comparison shows the report as replaced, and the person dismisses it.
  const { project } = await reading(CORRECTED);
  const days = { project, asOf: CORRECTED };
  const [next] = buildFollowups({ ...days, work });
  if (!next) throw new Error('Missing follow-up');
  expect(next.evidence).toMatchObject([{ line: lines.report, role: 'withdrawn' }]);
  expect(refreshFollowups({ ...days, kept })[0]?.status).toBe('unresolved');
  const all = [...kept, ...keepFollowup(days, next, 'dismissed', kept)];
  expect(all).toHaveLength(2);
  expect(refreshFollowups({ ...days, kept: all })).toMatchObject([
    { records: [0, 1], status: 'dismissed' },
  ]);
  // The follow-up shows no line of the answer any more: the dismissal covers what was set
  // aside for its question all the same, and no other question's record.
  const elsewhere: Kept = { ...KEPT, original: ref(lines.approval), answer: ref('eeeeeeeeeeee') };
  const twice: Kept = { ...KEPT, answer: ref(lines.correction), approvals: [] };
  const gone: Kept = { ...KEPT, answer: ref('dddddddddddd'), disposition: 'dismissed' };
  const held = [...kept, elsewhere, twice, gone];
  const added = keepFollowup(days, { ...next, evidence: [] }, 'dismissed', held);
  expect(added).toEqual([
    { ...KEPT, disposition: 'dismissed' },
    { ...twice, disposition: 'dismissed' },
  ]);
  expect(JSON.stringify(added)).not.toMatch(/turnstile|Confirmed/i);
  expect(refreshFollowups({ ...days, kept: [...held, ...added] }).map((one) => one.status)).toEqual(
    ['dismissed', 'inaccessible', 'dismissed', 'dismissed'],
  );
  // Setting aside adds nothing for what is held, and a dismissal without them covers nothing.
  expect(keepFollowup(days, { ...next, evidence: [] }, 'deferred', held)).toEqual([]);
  expect(keepFollowup(days, { ...next, evidence: [] }, 'dismissed')).toEqual([]);
});

it('reads two records of one question and answer as one, in either order', async () => {
  const { drop, input } = await reading(BEFORE);
  const bare: Kept = { ...KEPT, approvals: [] };
  const both = (kept: Kept[]) => {
    const result = refreshFollowups(input(kept));
    return result.map((one) => `${one.status}/${one.reason} ${one.records.join()}`);
  };
  expect(both([bare, KEPT])).toEqual(['answered/endorsed 0,1']);
  // The endorsement that one of them names is not in the note any more.
  drop(lines.approval);
  expect(both([bare])).toEqual(['unresolved/no-approval 0']);
  expect(both([bare, KEPT])).toEqual(['inaccessible/approval 0,1']);
  expect(both([KEPT, bare, KEPT])).toEqual(['inaccessible/approval 0,1,2']);
});

it('gives back nothing of a line that was not read', async () => {
  const { project, input } = await reading(CONFIRMED);
  // Records as a host may hold them: with more than ids, and of lines out of reach.
  const rich = (line: string, path = note) =>
    ({ vault, note: path, line, words: 'kept words', title: 'Kept title' }) as Kept['answer'];
  const kept: Kept[] = [
    { ...KEPT, original: rich(lines.question), answer: rich(lines.report) },
    { ...KEPT, answer: rich('123456789abc', 'private/plan.md') },
    { ...KEPT, original: rich('abcdef123456', 'private/ask.md') },
    {
      ...KEPT,
      answer: rich(lines.correction),
      approvals: [rich('fedcba987654', 'private/nod.md')],
      disposition: 'dismissed',
    },
    {
      ...KEPT,
      answer: rich(lines.confirmation),
      approvals: [rich('fedcba987654', 'private/nod.md')],
    },
  ];
  for (const reads of [project, { ...project, notes: [] }]) {
    const result = refreshFollowups({ ...input(kept), project: reads });
    expect(result.map((one) => one.records)).toEqual([[0], [1], [2], [3], [4]]);
    expect(JSON.stringify(result)).not.toMatch(
      /kept words|Kept title|private|123456789abc|abcdef123456|fedcba987654/,
    );
  }
  const actions = { onReopen: vi.fn(), onDismiss: vi.fn() };
  view(input(kept.slice(1, 4)), actions);
  const user = userEvent.setup();
  await user.click(screen.getByText('Recheck answers set aside'));
  await user.click(screen.getByRole('button', { name: 'Reopen' }));
  await user.click(screen.getByRole('button', { name: 'Dismiss' }));
  expect(actions.onReopen).toHaveBeenCalledOnce();
  expect(actions.onDismiss).toHaveBeenCalledOnce();
  expect(JSON.stringify([actions.onReopen.mock.calls, actions.onDismiss.mock.calls])).not.toMatch(
    /kept words|Kept title|private|123456789abc|abcdef123456|fedcba987654/,
  );
  expect(document.body.textContent).not.toMatch(/kept words|Kept title|private/);
});

function view(input: RefreshInput, actions = { onReopen: vi.fn(), onDismiss: vi.fn() }) {
  return {
    actions,
    ...render(
      <MemoryRouter>
        <FollowupRefresh {...input} {...actions} />
      </MemoryRouter>,
    ),
  };
}

const href = (line: string, asOf: string) =>
  `/inspect?vault=team%2Fquay&note=projects%2Fentrance.md&line=${line}&as_of=${asOf}`;

it('shows what changed with a link to each line, and asks before anything is done', async () => {
  const { input } = await reading(CORRECTED);
  const { actions } = view(input());
  const user = userEvent.setup();
  expect(screen.queryByRole('article')).toBeNull();
  await user.tab();
  expect(screen.getByRole('button', { name: 'Recheck answers set aside' })).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(
    screen.getByText(/^For 2026-02-16, from what was written down by 2026-03-10\./),
  ).toBeVisible();
  const card = within(screen.getByRole('article', { name: 'Is the turnstile open?' }));
  expect(card.getByText('No approved answer')).toBeVisible();
  expect(card.getByText(/replaced by a line that is not stated/)).toBeVisible();
  expect(card.getAllByRole('listitem').map((one) => one.querySelector('p')?.textContent)).toEqual([
    'Cited answer · replaced',
    'Replacement · holds on this day',
    'Endorsement of the cited answer · holds on this day',
  ]);
  expect(card.getAllByRole('link').map((one) => one.getAttribute('href'))).toEqual([
    href(lines.question, '2026-01-09'),
    href(lines.report, '2026-01-10'),
    // The replacement opens on its first day, the one day asked about.
    href(lines.correction, ON),
    href(lines.approval, '2026-01-11'),
  ]);
  expect(
    card.getByRole('link', { name: `Inspect projects/entrance.md #${lines.correction}` }),
  ).toBeVisible();
  const [item] = refreshFollowups(input());
  for (const [name, callback] of [
    ['Reopen', actions.onReopen],
    ['Dismiss', actions.onDismiss],
  ] as const) {
    const control = card.getByRole('button', { name });
    expect(control).toHaveAccessibleDescription('Is the turnstile open?');
    expect(callback).not.toHaveBeenCalled();
    control.focus();
    await user.keyboard(' ');
    expect(callback).toHaveBeenCalledExactlyOnceWith(item);
  }
  expect(localStorage).toHaveLength(0);
});

it('links every line it shows in each of the three readings, and none for a dismissal', async () => {
  const user = userEvent.setup();
  const links: Record<string, string[]> = {};
  for (const recorded of RECORDED) {
    const { input } = await reading(recorded);
    const shown = view(input());
    await user.click(screen.getByText('Recheck answers set aside'));
    links[recorded] = screen.getAllByRole('link').map((one) => one.getAttribute('href') ?? '');
    shown.unmount();
    // The same follow-up, dismissed by hand: a count, and nothing of the notes.
    const control = view(input([{ ...KEPT, disposition: 'dismissed' }]));
    await user.click(screen.getByText('Recheck answers set aside'));
    expect(screen.queryByRole('article')).toBeNull();
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByText(/turnstile/i)).toBeNull();
    expect(
      screen.getByText('1 dismissed follow-up stays dismissed and was not checked.'),
    ).toBeVisible();
    control.unmount();
  }
  const question = href(lines.question, '2026-01-09');
  const report = href(lines.report, '2026-01-10');
  const approval = href(lines.approval, '2026-01-11');
  // The correction and its endorsement open on their first day: the one day asked about.
  expect(links).toEqual({
    '2026-03-09': [question, report, approval],
    '2026-03-10': [question, report, href(lines.correction, ON), approval],
    '2026-03-11': [
      question,
      report,
      href(lines.correction, ON),
      approval,
      href(lines.confirmation, ON),
    ],
  });
});

it('orders what needs a look first and offers no action where none is due', async () => {
  const { input, replace, at } = await reading(CONFIRMED);
  replace('aaaaaaaaaaaa', at(lines.confirmation), { valid: { from: '2026-02-17' } });
  const kept: Kept[] = [
    { ...KEPT, answer: ref(lines.approval), disposition: 'dismissed' },
    // The correction as the answer that was cited: still answered.
    { ...KEPT, answer: ref(lines.correction), approvals: [] },
    { ...KEPT, original: ref('000000000000') },
    // The same unread question with another answer: one question still.
    { ...KEPT, original: ref('000000000000'), answer: ref(lines.correction) },
    { ...KEPT, answer: ref('111111111111') },
    KEPT,
    // Kept twice by the host: one card.
    KEPT,
    // An endorsement kept as if it were an answer: it is none.
    { ...KEPT, answer: ref(lines.confirmation), approvals: [] },
    { ...KEPT, original: ref('222222222222'), disposition: 'dismissed' },
  ];
  // React reports two cards with one key here.
  const errors = vi.spyOn(console, 'error');
  const { rerender, actions } = view(input(kept));
  await userEvent.setup().click(screen.getByText('Recheck answers set aside'));
  const cards = screen.getAllByRole('article');
  expect(cards.map((card) => card.querySelector('strong')?.textContent)).toEqual([
    'No approved answer',
    'Answer replaced',
    'Could not be checked',
    'Still answered',
  ]);
  const [none, replaced, unchecked, still] = cards.map((card) => within(card));
  expect(none?.getAllByRole('button')).toHaveLength(2);
  expect(none?.getByText(/None of these settles a question, whoever stated it/)).toBeVisible();
  expect(replaced?.getAllByRole('button')).toHaveLength(2);
  expect(replaced?.getByText(/a replacement can also take an answer back/)).toBeVisible();
  expect(unchecked?.getAllByRole('button')).toHaveLength(2);
  expect(unchecked?.getByText(/That is no finding about the answer/)).toBeVisible();
  expect(still?.queryByRole('button')).toBeNull();
  expect(screen.getByText(/^1 follow-up has a question that is not among the lines/)).toBeVisible();
  expect(
    screen.getByText('2 dismissed follow-ups stay dismissed and were not checked.'),
  ).toBeVisible();
  expect(screen.queryByText(/Incomplete reading/)).toBeNull();
  // The line that takes the confirmation back starts on the 17th: it shows on that day.
  rerender(
    <MemoryRouter>
      <FollowupRefresh
        {...input([KEPT, { ...KEPT, answer: ref(lines.approval), disposition: 'dismissed' }])}
        asOf="2026-02-17"
        project={{ ...input().project, gaps: [{ kind: 'unread', count: 1, watched: 1 }] }}
        {...actions}
      />
    </MemoryRouter>,
  );
  const card = within(screen.getByRole('article'));
  expect(card.getByText('Could not be checked')).toBeVisible();
  expect(card.getByText(/not every line of the vault was read whole/)).toBeVisible();
  expect(card.getByText('Endorsement of the replacement · ended or replaced')).toBeVisible();
  expect(card.getByText('Replaces that endorsement')).toBeVisible();
  expect(card.getAllByRole('link').map((one) => one.getAttribute('href'))).toContain(
    href('aaaaaaaaaaaa', '2026-02-17'),
  );
  expect(screen.getByText(/Incomplete reading/)).toBeVisible();
  expect(
    screen.getByText('1 dismissed follow-up stays dismissed and was not checked.'),
  ).toBeVisible();
  rerender(
    <MemoryRouter>
      <FollowupRefresh {...input([])} {...actions} />
    </MemoryRouter>,
  );
  expect(screen.queryByText('Recheck answers set aside')).toBeNull();
  expect(actions.onReopen).not.toHaveBeenCalled();
  expect(actions.onDismiss).not.toHaveBeenCalled();
  expect(errors).not.toHaveBeenCalled();
  errors.mockRestore();
});

/** A small repeatable generator: the same histories on every run. */
function dice(seed: number) {
  let state = seed;
  return (below: number) => {
    state = (state * 1103515245 + 12345) % 2147483648;
    return Math.floor((state / 2147483648) * below);
  };
}

it('reads a later record as the earlier one when asked what was written down by then', async () => {
  const { project, entrance, at } = await reading(BEFORE);
  const question = at(lines.question);
  const people = [question.author, at(lines.report).author];
  const day = (n: number) => `2026-02-${String(n + 10).padStart(2, '0')}`;
  const id = (n: number) => n.toString(16).padStart(12, 'a');
  const bare: ObsLine = { ...question };
  delete bare.date;
  delete bare.valid;
  let seen = new Set<string>();
  for (let seed = 1; seed <= 400; seed += 1) {
    const roll = dice(seed);
    // Line 0 is the answer. Each later line replaces or endorses an earlier one.
    const history = Array.from({ length: 2 + roll(6) }, (_, n) => {
      const target = n === 0 ? undefined : roll(n);
      const from = roll(9);
      return {
        n,
        target,
        replaces: n > 0 && roll(2) === 0,
        written: day(n === 0 ? 0 : roll(9)),
        from: day(from),
        // An end of its own, written on the line.
        to: roll(5) === 0 ? day(from + 1 + roll(4)) : undefined,
        stated: roll(3) > 0,
        author: people[roll(3) === 0 ? 1 : 0] ?? question.author,
        // One line in seven has no day of its own, as the server gives such a line: no
        // `valid` and no `date`, replaced or not.
        dated: n === 0 || roll(7) > 0,
      };
    });
    const build = (recorded: string, order: number[]): Loaded => {
      const known = history.filter((one) => one.written <= recorded);
      const made = known.map((one): [number, ObsLine, string] => {
        const by = known.filter((other) => other.replaces && other.target === one.n);
        // A replacement without a day of its own starts on the day it was written down.
        const starts = by.map((other) => (other.dated ? other.from : other.written)).sort();
        const to = one.to ?? starts[0];
        const kind = one.n === 0 ? 'decision' : one.replaces ? 'supersedes' : 'endorsed';
        const span = one.to ? `[${one.from},${one.to})` : `:${one.from}`;
        const pointer = one.target === undefined ? '' : ` [[Entrance#^${id(one.target)}]]`;
        const loc = (n: number) => ({ ...question.loc, line_id: id(n), lines: [20 + n, 20 + n] });
        return [
          one.n,
          {
            ...bare,
            loc: loc(one.n) as ObsLine['loc'],
            category: kind,
            provenance: one.stated ? 'stated' : 'inferred',
            author: one.author,
            written: one.written,
            ...(one.dated
              ? { date: one.written, valid: { from: one.from, ...(to ? { to } : {}) } }
              : {}),
            pointers:
              one.target === undefined
                ? []
                : [
                    {
                      type: one.replaces ? 'supersedes' : 'endorses',
                      target: 'Entrance',
                      line_id: id(one.target),
                      resolved: true,
                    },
                  ],
            ...(by.length
              ? { superseded_by: by.map((other) => loc(other.n) as ObsLine['loc']) }
              : {}),
          },
          one.dated
            ? `- [${kind}] @effective${span} Line ${String(one.n)}${pointer}`
            : `- [${kind}] Line ${String(one.n)}${pointer}`,
        ];
      });
      const ordered = order.flatMap((n) => made.filter(([m]) => m === n));
      return {
        ...project,
        notes: [
          {
            ...entrance,
            lines: [question, ...ordered.map(([, line]) => line)],
            text: new Map([
              [12, entrance.text.get(12) ?? ''],
              ...ordered.map(([n, , raw]): [number, string] => [20 + n, raw]),
            ]),
          },
        ],
      };
    };
    const inOrder = history.map((one) => one.n);
    const shuffled = [...inOrder].sort(() => roll(3) - 1);
    const everything = build('2026-12-31', inOrder);
    const kept: Kept = { ...KEPT, answer: ref(id(0)), approvals: [] };
    const brief = (loaded: Loaded, asOf: string, recorded: string, approvals = kept.approvals) => {
      const [now] = refreshFollowups({
        project: loaded,
        asOf,
        recorded,
        kept: [{ ...kept, approvals }],
      });
      return JSON.stringify([
        now?.status,
        now?.reason,
        now?.answer?.state,
        now?.replacements.map((one) => `${one.line} ${one.state}`).sort(),
        now?.approvals.map((one) => `${one.line} ${one.of.line} ${one.state}`).sort(),
      ]);
    };
    const asOf = day(roll(12));
    const first = day(roll(9));
    const then = build(first, inOrder);
    // What held then is kept, and read again from each later record.
    const [found] = buildFollowups({
      project: then,
      asOf: first,
      work: [
        {
          original: KEPT.original,
          kind: 'question',
          answers: [{ ref: kept.answer, position: 'a' }],
        },
      ],
    });
    const approvals = found
      ? (keepFollowup({ project: then, asOf, recorded: first }, found)[0]?.approvals ?? [])
      : [];
    for (let later = 0; later < 9; later += 1) {
      const recorded = day(later);
      if (recorded < first) continue;
      const whole = brief(everything, asOf, recorded, approvals);
      expect([seed, recorded, brief(build(recorded, inOrder), asOf, recorded, approvals)]).toEqual([
        seed,
        recorded,
        whole,
      ]);
      // The order the lines were put in the note changes nothing.
      expect([seed, recorded, brief(build(recorded, shuffled), asOf, recorded, approvals)]).toEqual(
        [seed, recorded, whole],
      );
      seen = seen.add(whole.split(',').slice(0, 2).join(','));
    }
  }
  // The histories reach every answer that needs no gap, cut or missing line in the reading.
  expect([...seen].sort()).toEqual([
    '["answered","endorsed"',
    '["answered","stated"',
    // The answer starts after the day asked about.
    '["inaccessible","answer"',
    '["replaced","endorsed"',
    '["replaced","stated"',
    '["unresolved","approval-withdrawn"',
    '["unresolved","competing-replacements"',
    '["unresolved","ended"',
    '["unresolved","no-approval"',
    '["unresolved","replacement-approval-withdrawn"',
    '["unresolved","unapproved-replacement"',
  ]);
});
