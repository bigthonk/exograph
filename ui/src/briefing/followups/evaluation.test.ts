import { expect, it } from 'vitest';

import cases from '../../../../eval/current/cases.json?raw';
import operations from '../../../../eval/current/root/vaults/org/operations.md?raw';
import arrivals from '../../../../eval/resolution_cases/arrivals.py?raw';
import { buildDigest } from '../digest';
import { loadProject, type Loaded, type LoadedNote } from '../load';
import { EMPTY } from '../memory';
import { buildFollowups, keepFollowup, refreshFollowups, type Kept } from './index';
import { EDITED, ON, RECORDED, TURNSTILE, turnstileClient } from './testing';

interface Scenario {
  query: string;
  question: string;
  dates: { as_of: string; effective?: string[]; conflict?: string[] }[];
}

const scenario = (JSON.parse(cases) as Scenario[]).find((c) => c.query === 'briefing');
if (!scenario) throw new Error('Missing briefing evaluation');

// Add the earlier open question to the two real lines from the invented Operations note.
const vault = 'org';
const note = 'operations.md';
const text = new Map(operations.split('\n').map((line, i) => [i + 1, line]));
text.set(16, `- [question] ${scenario.question}`);
const loaded: LoadedNote = {
  vault,
  path: note,
  title: 'Operations',
  text,
  lines: ['2025-12-01', '2026-01-01', '2026-02-01'].map((written, i) => {
    const n = [16, 14, 15][i] ?? 0;
    return {
      loc: { vault, note, lines: [n, n], line_id: String(n), checksum: 'fixture' },
      category: i === 0 ? 'question' : 'rule',
      provenance: 'stated',
      author: {
        id: '12345678',
        actor: 'person:alex',
        chain: ['person:alex'],
        owners: {},
        identity_trust: 'local',
        kind: 'human',
        origin: 'record',
      },
      written,
      valid: { from: written },
      unsourced: 'owner fiat',
      sources: [],
      anchors: [],
      pointers: [],
    };
  }),
};
const project: Loaded = {
  scope: { vault, folder: null },
  notes: [loaded],
  gaps: [],
  listed: [],
  folders: null,
  review: { inference: [], drift: [] },
};

it.each(scenario.dates)(
  'When does the briefing start on $as_of?',
  ({ as_of, effective, conflict }) => {
    const digest = buildDigest(project, { since: '2025-12-01', today: as_of }, EMPTY);
    expect(digest.groups.question[0]?.words).toBe(scenario.question);
    expect(digest.groups.change).toEqual([]);
    const original = digest.groups.question[0];
    if (!original) throw new Error('Missing question');
    const [review] = buildFollowups({
      project,
      asOf: as_of,
      work: [
        {
          original,
          kind: 'question',
          answers: [
            { ref: { vault, note, line: '14' }, position: 'noon' },
            { ref: { vault, note, line: '15' }, position: 'nine' },
          ],
        },
      ],
    });
    expect(review?.status).toBe(conflict ? 'conflict' : 'candidate');
    expect(review?.evidence.map((item) => `${item.vault}/${item.note}:${item.line}`)).toEqual(
      conflict ?? effective,
    );
  },
);

// The turnstile of eval/resolution_cases/arrivals.py, as a follow-up that was set aside.
// The cases and their expected answers are read from that file, and the lines from what
// a real server answered for them (fixture/capture.py).
const TURNSTILE_SCOPE = { vault: TURNSTILE.vault, folder: null };
const line = (id: string) => ({ vault: TURNSTILE.vault, note: TURNSTILE.note, line: id });
const turnstileWork = [
  {
    original: line(TURNSTILE.lines.question),
    kind: 'question' as const,
    answers: [{ ref: line(TURNSTILE.lines.report), position: 'open' }],
  },
];
const turnstile = (name: string) => loadProject(turnstileClient(name), TURNSTILE_SCOPE);

/** `Case(name, on, recorded, state[, reason], current=(key,), ...)` for Nora and the usual history. */
const arrivalCases = [
  ...arrivals.matchAll(
    /Case\("([\w-]+)", "([\d-]+)", "([\d-]+)", "(\w+)"(?:, "(\w+)")?((?:[^()]|\([^()]*\))*)\)/g,
  ),
].flatMap(([, name = '', on = '', recorded = '', state = '', reason = '', rest = '']) => {
  const keys = (field: string) => new RegExp(`${field}=\\("(\\w+)"`).exec(rest)?.[1];
  return /history=|caller=/.test(rest)
    ? []
    : [
        {
          name,
          on,
          recorded,
          state,
          reason,
          current: keys('current'),
          previous: keys('previous'),
          unconfirmed: keys('unconfirmed'),
          upcoming: keys('upcoming'),
        },
      ];
});

/** `"key": Event(written, effective, category, words, author[, target])`, as the oracle has them. */
const arrivalEvents = [
  ...arrivals.matchAll(
    /"(\w+)": Event\("([\d-]+)", "([\d-]+)", "(\w+)", "[^"]*", "(\w+)"(?:, "(\w+)")?\)/g,
  ),
].map(([, key = '', written = '', effective = '', category = '', author = '', target]) => ({
  key,
  written,
  effective,
  category,
  author,
  target,
}));

const idOf = (key: string | undefined): string | undefined =>
  key === undefined ? undefined : (TURNSTILE.lines as Record<string, string>)[key];

/**
 * What a follow-up that cited the report comes to, by what the oracle expects of the case:
 * the status and reason, the lines of the answer in order with how each stands, and the
 * endorsements that count by the oracle's own events.
 */
function expected(arrival: (typeof arrivalCases)[number]) {
  const { state, reason, current, previous, unconfirmed, on, recorded } = arrival;
  const verdicts: Record<string, string> = {
    'current/': current === 'report' ? 'answered/endorsed' : 'replaced/endorsed',
    // The report had not been written down: nothing to judge.
    'unknown/no_evidence': 'inaccessible/answer',
    'unknown/unconfirmed': 'unresolved/no-approval',
    'unknown/unconfirmed_replacement': 'unresolved/unapproved-replacement',
  };
  const verdict = verdicts[`${state}/${reason}`];
  const last = current ?? unconfirmed;
  const trail = [
    ...(previous ? [{ line: idOf(previous), state: 'replaced' }] : []),
    ...(last ? [{ line: idOf(last), state: 'holds' }] : []),
  ];
  const approvals = arrivalEvents
    .filter(
      (event) =>
        event.category === 'endorsed' &&
        event.author === 'nora' &&
        event.written <= recorded &&
        event.effective <= on &&
        trail.some((one) => one.line === idOf(event.target)),
    )
    .map((event) => ({ line: idOf(event.key), of: idOf(event.target), state: 'holds' }));
  return { verdict, trail, approvals };
}

it('reads every arrival case of the turnstile for Nora', () => {
  expect(arrivalCases.map((c) => c.name)).toEqual([
    'empty',
    'no-authority',
    'as-recorded',
    'old-approval',
    'day-before',
    'first-day',
  ]);
  expect(TURNSTILE.lines).toMatchObject({
    report: '032fa04e8ba0',
    approval: '5cc514094670',
    correction: 'bc1b4e1d94af',
    confirmation: '191d9acf5f96',
  });
  expect(
    arrivalEvents.map((event) => `${event.key} ${event.category} ${event.target ?? ''}`),
  ).toEqual(
    expect.arrayContaining([
      'report decision ',
      'approval endorsed report',
      'correction supersedes report',
      'confirmation endorsed correction',
    ]),
  );
  // What the oracle expects of each, so that no case is read by a rule it does not name.
  expect(arrivalCases.map((c) => [c.name, expected(c).verdict])).toEqual([
    ['empty', 'inaccessible/answer'],
    ['no-authority', 'unresolved/no-approval'],
    ['as-recorded', 'answered/endorsed'],
    ['old-approval', 'unresolved/unapproved-replacement'],
    ['day-before', 'answered/endorsed'],
    ['first-day', 'replaced/endorsed'],
  ]);
});

it.each(arrivalCases)(
  'Is the turnstile still open on $on, as recorded by $recorded? ($name)',
  async (arrival) => {
    // Everything is on file. What counts is what was written down by `recorded`.
    const project = await turnstile('2026-03-11');
    const kept: Kept = {
      original: line(TURNSTILE.lines.question),
      kind: 'question',
      answer: line(TURNSTILE.lines.report),
      approvals: [line(TURNSTILE.lines.approval)],
      disposition: 'deferred',
    };
    const [now] = refreshFollowups({
      project,
      asOf: arrival.on,
      recorded: arrival.recorded,
      kept: [kept],
    });
    if (!now) throw new Error('Missing result');
    const { verdict, trail, approvals } = expected(arrival);
    expect(`${now.status}/${now.reason}`).toBe(verdict);
    // Every line of the answer it gives, and no other: none that starts or was written later.
    const shown = [...(now.answer ? [now.answer] : []), ...now.replacements];
    expect(shown.map(({ line, state }) => ({ line, state }))).toEqual(trail);
    expect(
      now.approvals.map((one) => ({ line: one.line, of: one.of.line, state: one.state })),
    ).toEqual(approvals);
    expect(now.original?.line).toBe(TURNSTILE.lines.question);
    expect(JSON.stringify(now)).not.toContain(idOf(arrival.upcoming) ?? 'no upcoming line');
  },
);

it('reopens the question when a late correction takes the approval from its answer', async () => {
  const first = await turnstile(RECORDED[0]);
  // The comparison alone, for the same day: it never reads what was written down later.
  const [item] = buildFollowups({ project: first, asOf: ON, work: turnstileWork });
  if (!item) throw new Error('Missing follow-up');
  expect(item).toMatchObject({
    status: 'candidate',
    evidence: [{ words: 'The turnstile is open' }],
  });
  const kept = keepFollowup({ project: first, asOf: ON, recorded: RECORDED[0] }, item);
  const control = keepFollowup(
    { project: first, asOf: ON, recorded: RECORDED[0] },
    item,
    'dismissed',
  );
  expect(kept).toEqual([
    {
      original: line(TURNSTILE.lines.question),
      kind: 'question',
      answer: line(TURNSTILE.lines.report),
      approvals: [line(TURNSTILE.lines.approval)],
      disposition: 'deferred',
    },
  ]);
  const seen = [];
  for (const recorded of RECORDED) {
    const project = await turnstile(recorded);
    expect(buildFollowups({ project, asOf: ON, work: turnstileWork })).toEqual([item]);
    const days = { project, asOf: ON, recorded };
    const [now, ...more] = refreshFollowups({ ...days, kept });
    expect(more).toEqual([]);
    // The control is the same follow-up, dismissed by hand: it is given back as it is, and
    // nothing of the notes with it.
    const [dismissed, ...others] = refreshFollowups({ ...days, kept: control });
    expect(others).toEqual([]);
    expect(dismissed).toEqual({
      records: [0],
      kind: 'question',
      status: 'dismissed',
      reason: 'dismissed',
      asOf: ON,
      recorded,
      replacements: [],
      approvals: [],
    });
    seen.push({
      recorded,
      status: now?.status,
      reason: now?.reason,
      answer: now?.answer?.state,
      replacements: now?.replacements.map((one) => `${one.line} ${one.state}`),
      approvals: now?.approvals.map((one) => `${one.line} of ${one.of.line} ${one.state}`),
    });
  }
  const { report, approval, correction, confirmation } = TURNSTILE.lines;
  expect(seen).toEqual([
    {
      recorded: '2026-03-09',
      status: 'answered',
      reason: 'endorsed',
      answer: 'holds',
      replacements: [],
      approvals: [`${approval} of ${report} holds`],
    },
    {
      recorded: '2026-03-10',
      status: 'unresolved',
      reason: 'unapproved-replacement',
      answer: 'replaced',
      replacements: [`${correction} holds`],
      approvals: [`${approval} of ${report} holds`],
    },
    {
      recorded: '2026-03-11',
      status: 'replaced',
      reason: 'endorsed',
      answer: 'replaced',
      replacements: [`${correction} holds`],
      approvals: [`${approval} of ${report} holds`, `${confirmation} of ${correction} holds`],
    },
  ]);
});

it('leaves the answer as it was after an edit that neither replaces nor endorses', async () => {
  const kept: Kept[] = [
    {
      original: line(TURNSTILE.lines.question),
      kind: 'question',
      answer: line(TURNSTILE.lines.report),
      approvals: [line(TURNSTILE.lines.approval)],
      disposition: 'deferred',
    },
  ];
  const before = await turnstile(RECORDED[0]);
  const after = await turnstile(EDITED);
  const at = (project: Loaded, id: string) =>
    project.notes[0]?.lines.find((one) => one.loc.line_id === id)?.loc;
  // The note has another checksum, and the report another line number.
  expect(at(after, TURNSTILE.lines.report)?.checksum).not.toBe(
    at(before, TURNSTILE.lines.report)?.checksum,
  );
  expect(at(after, TURNSTILE.lines.report)?.lines).not.toEqual(
    at(before, TURNSTILE.lines.report)?.lines,
  );
  // A new proposal names the report. It is no endorsement and no answer.
  expect(at(after, TURNSTILE.lines.proposal)).toBeDefined();
  const input = { asOf: ON, recorded: RECORDED[0], kept };
  const now = refreshFollowups({ ...input, project: after });
  expect(now).toMatchObject([{ status: 'answered', reason: 'endorsed' }]);
  expect(now).toEqual(refreshFollowups({ ...input, project: before }));
  expect(JSON.stringify(now)).not.toContain('second turnstile');
});
