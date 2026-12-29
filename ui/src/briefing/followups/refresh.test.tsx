import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';

import type { ObsLine } from '../../api/generated';
import { loadProject, type Loaded } from '../load';
import {
  buildFollowups,
  FollowupRefresh,
  keepFollowup,
  refreshFollowups,
  type Kept,
  type RefreshInput,
} from './index';
import { ON, RECORDED, TURNSTILE, turnstileClient } from './testing';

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
async function reading(recorded: string) {
  const project = structuredClone(
    await loadProject(turnstileClient(recorded), { vault, folder: null }),
  );
  const [entrance] = project.notes;
  if (!entrance) throw new Error('Missing note');
  const at = (id: string) => {
    const found = entrance.lines.find((one) => one.loc.line_id === id);
    if (!found) throw new Error(`Missing line ${id}`);
    return found;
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
  return { project, entrance, at, add, replace, input, now };
}

it('keeps ids and no words, one record for each answer that holds', async () => {
  const { project, at, replace } = await reading(BEFORE);
  const second = at(lines.approval);
  const work = [
    {
      original: ref(lines.question),
      kind: 'question' as const,
      answers: [
        { ref: ref(lines.report), position: 'open' },
        { ref: ref(lines.approval), position: 'open' },
      ],
    },
  ];
  const days = { project, asOf: ON, recorded: BEFORE };
  const [item] = buildFollowups({ project, asOf: ON, work });
  if (!item) throw new Error('Missing follow-up');
  const kept = keepFollowup(days, item, 'dismissed');
  expect(kept).toEqual([
    { ...KEPT, disposition: 'dismissed' },
    { ...KEPT, answer: ref(lines.approval), approvals: [], disposition: 'dismissed' },
  ]);
  expect(JSON.stringify(kept)).not.toMatch(/turnstile|Confirmed/i);
  // An answer that was taken back by then is not kept, and neither is its endorsement.
  replace('aaaaaaaaaaaa', second);
  const [later] = buildFollowups({ project, asOf: ON, work });
  expect(later?.evidence.map((one) => one.role)).toEqual(['candidate', 'withdrawn']);
  expect(keepFollowup(days, later ?? item)).toEqual([{ ...KEPT, approvals: [] }]);
  expect(keepFollowup({ ...days, asOf: 'soon' }, item)).toEqual([]);
  expect(keepFollowup({ ...days, recorded: '2026-02-30' }, item)).toEqual([]);
});

it('reopens when the only endorsement is taken back or runs out', async () => {
  const { at, add, replace, now, input, entrance } = await reading(BEFORE);
  const approval = at(lines.approval);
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
  unread.entrance.lines = unread.entrance.lines.filter((one) => one.loc.line_id !== lines.approval);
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
  folder.replace('aaaaaaaaaaaa', folder.at(lines.approval));
  expect(folder.now()).toBe('inaccessible/incomplete');
  // What was found stays found.
  for (const [recorded, found] of [
    [BEFORE, 'answered/endorsed'],
    [CONFIRMED, 'replaced/endorsed'],
  ] as const) {
    const some = await reading(recorded);
    some.project.gaps = [gap];
    some.project.scope = { vault, folder: 'projects' };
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
        { line: lines.correction, state: 'holds' },
        { line: 'aaaaaaaaaaaa', state: 'holds' },
      ],
    },
  ]);
  // One stated line replaces both: it holds in their place.
  const settled = replace('bbbbbbbbbbbb', correction, { valid: { from: ON } });
  other.superseded_by = [settled.loc];
  expect(refreshFollowups(input())).toMatchObject([
    {
      status: 'replaced',
      reason: 'stated',
      answer: { state: 'replaced' },
      replacements: [
        { line: lines.correction, state: 'replaced' },
        { line: 'bbbbbbbbbbbb', state: 'holds' },
        { line: 'aaaaaaaaaaaa', state: 'replaced' },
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
  expect(refreshFollowups(input())[0]?.replacements.at(1)).toMatchObject({ state: 'ended' });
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
      const result = refreshFollowups({ ...input([dismissed, other, dismissed]), project: reads });
      expect(result.map((one) => one.status === 'dismissed')).toEqual([true, false, true]);
      expect(result[0]).toEqual({
        kept: dismissed,
        status: 'dismissed',
        reason: 'dismissed',
        asOf: ON,
        recorded,
        replacements: [],
        approvals: [],
      });
    }
    // A second record of the same question and answer does not bring it back.
    expect(refreshFollowups(input([KEPT, dismissed])).map((one) => one.status)).toEqual([
      'dismissed',
      'dismissed',
    ]);
    expect(refreshFollowups(input([KEPT]))[0]?.status).not.toBe('dismissed');
  }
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
    // The endorsement of the correction as an answer of its own: still answered.
    { ...KEPT, answer: ref(lines.confirmation), approvals: [] },
    { ...KEPT, original: ref('000000000000') },
    { ...KEPT, answer: ref('111111111111') },
    KEPT,
    // Kept twice by the host: one card.
    KEPT,
    { ...KEPT, original: ref('222222222222'), disposition: 'dismissed' },
  ];
  const { rerender, actions } = view(input(kept));
  await userEvent.setup().click(screen.getByText('Recheck answers set aside'));
  const cards = screen.getAllByRole('article');
  expect(cards.map((card) => card.querySelector('strong')?.textContent)).toEqual([
    'Answer replaced',
    'Could not be checked',
    'Still answered',
  ]);
  expect(within(cards[0] as HTMLElement).getAllByRole('button')).toHaveLength(2);
  expect(
    within(cards[0] as HTMLElement).getByText(/a replacement can also take an answer back/),
  ).toBeVisible();
  expect(within(cards[1] as HTMLElement).getAllByRole('button')).toHaveLength(2);
  expect(
    within(cards[1] as HTMLElement).getByText(/That is no finding about the answer/),
  ).toBeVisible();
  expect(within(cards[2] as HTMLElement).queryByRole('button')).toBeNull();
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
  expect(card.getByText(/not every note of the vault was read/)).toBeVisible();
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
      };
    });
    const build = (recorded: string, order: number[]): Loaded => {
      const known = history.filter((one) => one.written <= recorded);
      const made = known.map((one): [number, ObsLine, string] => {
        const by = known.filter((other) => other.replaces && other.target === one.n);
        const starts = by.map((other) => other.from).sort();
        const to = one.to ?? starts[0];
        const kind = one.n === 0 ? 'decision' : one.replaces ? 'supersedes' : 'endorsed';
        const span = one.to ? `[${one.from},${one.to})` : `:${one.from}`;
        const loc = (n: number) => ({ ...question.loc, line_id: id(n), lines: [20 + n, 20 + n] });
        return [
          one.n,
          {
            ...question,
            loc: loc(one.n) as ObsLine['loc'],
            category: kind,
            provenance: one.stated ? 'stated' : 'inferred',
            author: one.author,
            written: one.written,
            date: one.written,
            valid: { from: one.from, ...(to ? { to } : {}) },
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
          `- [${kind}] @effective${span} Line ${String(one.n)}`,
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
    '["unresolved","unapproved-replacement"',
  ]);
});
