import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';

import type { ObsLine } from '../../api/generated';
import { loadProject } from '../load';
import { harborClient, LINE, PROJECT, REFUNDS, SHIPPING, VAULT } from '../testing';
import { buildFollowups, Followups, type FollowupInput } from './index';

const original = { vault: VAULT, note: SHIPPING, line: LINE.question };
const ref = { vault: VAULT, note: REFUNDS, line: 'abcdef123456' };
const answer = { ref, position: 'deputy', resolves: true } as const;
const reply = 'The deputy signs refunds when Alice is away.';
const question = 'Who signs a refund above the limit while Alice is away?';

async function example() {
  const project = structuredClone(await loadProject(harborClient(), PROJECT));
  const shipping = project.notes.find((n) => n.path === SHIPPING);
  const refunds = project.notes.find((n) => n.path === REFUNDS);
  const prompt = shipping?.lines.find((l) => l.loc.line_id === LINE.question);
  if (!prompt || !refunds || !shipping) throw new Error('Missing Harbor notes');
  const response: ObsLine = {
    ...prompt,
    category: 'decision',
    loc: { ...prompt.loc, note: REFUNDS, line_id: ref.line, lines: [40, 40] },
    written: '2026-04-11',
    date: '2026-04-01',
    valid: { from: '2026-04-01' },
    sources: [{ target: 'April meeting', resolved: true }],
  };
  refunds.lines.push(response);
  refunds.text.set(40, `- [decision] ${reply} #stated src:[[April meeting]]`);
  const input: FollowupInput = {
    project,
    asOf: '2026-04-12',
    work: [{ original, kind: 'question', answers: [answer] }],
  };
  return { input, response, prompt, refunds, shipping };
}

it('offers a cited answer for review and never acts on its own', async () => {
  const { input, prompt, response } = await example();
  prompt.superseded_by = [response.loc];
  const item = buildFollowups(input)[0];
  expect(item).toMatchObject({ status: 'resolution', evidence: [{ words: reply, daysLater: 32 }] });
  const actions = { onReview: vi.fn(), onResume: vi.fn(), onDismiss: vi.fn() };
  const user = userEvent.setup();
  render(
    <MemoryRouter>
      <Followups {...input} {...actions} />
    </MemoryRouter>,
  );
  const summary = screen.getByText('Revisit unfinished work');
  await user.tab();
  expect(summary).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(screen.getByRole('article', { name: question })).toHaveTextContent('Explicit resolution');
  expect(screen.getByText(/32 days later/)).toBeVisible();
  expect(screen.getByText(reply)).toBeVisible();
  expect(screen.getByText('Effective from 2026-04-01')).toBeVisible();
  const links = screen.getAllByRole('link');
  expect(links[0]).toHaveAttribute(
    'href',
    `/inspect?vault=team%2Fharbor&note=decisions%2Fharbor-shipping.md&line=${LINE.question}&as_of=2026-03-10`,
  );
  expect(links[1]).toHaveAttribute(
    'href',
    `/inspect?vault=team%2Fharbor&note=decisions%2Fharbor-refunds.md&line=${ref.line}&as_of=2026-04-01`,
  );
  await user.tab();
  await user.tab();
  for (const [name, callback] of Object.entries(actions)) {
    expect(callback).not.toHaveBeenCalled();
    await user.tab();
    const control = screen.getByRole('button', { name: name.slice(2) });
    expect(control).toHaveFocus();
    expect(control).toHaveAccessibleDescription(question);
    await user.keyboard(' ');
    expect(callback).toHaveBeenCalledExactlyOnceWith(item);
  }
  expect(buildFollowups(input)).toEqual([item]);
  expect(localStorage).toHaveLength(0);
});

it('does not promote a near-duplicate, a second question, or silence', async () => {
  const { input, refunds, response } = await example();
  refunds.text.set(40, `- [fact] ${question.toUpperCase()}! #stated`);
  expect(buildFollowups(input)[0]).toMatchObject({ status: 'open', evidence: [] });
  refunds.text.set(40, '- [question] Could the deputy sign instead?');
  response.category = 'question';
  expect(buildFollowups(input)[0]?.evidence).toEqual([]);
  expect(
    buildFollowups({ ...input, work: [{ original, kind: 'question', answers: [] }] }),
  ).toMatchObject([{ status: 'open', evidence: [] }]);
});

it('keeps a paused proposal and an unfinished decision explicit even after a long wait', async () => {
  const { input, shipping, prompt } = await example();
  for (const kind of ['paused-proposal', 'unfinished-decision'] as const) {
    prompt.category = kind === 'paused-proposal' ? 'proposal' : 'decision';
    shipping.text.set(15, `- [${prompt.category}] Consider a deputy for refunds`);
    const candidate = { ref, position: 'deputy' };
    const [item] = buildFollowups({
      ...input,
      asOf: '2036-04-12',
      work: [{ original, kind, answers: [candidate, candidate] }],
    });
    expect(item).toMatchObject({ kind, status: 'candidate', evidence: [{ words: reply }] });
    expect(item?.evidence).toHaveLength(1);
  }
});

it('warns about missing citations and inferences even if marked as a resolution', async () => {
  const { input, response } = await example();
  response.sources = [{ target: 'Unavailable note', resolved: false }];
  expect(buildFollowups(input)[0]).toMatchObject({
    status: 'candidate',
    evidence: [{ caution: 'A citation is unavailable.' }],
  });
  response.sources = [];
  expect(buildFollowups(input)[0]?.evidence[0]?.caution).toBe('No citation to check.');
  response.sources = [{ target: 'Meeting', resolved: true }];
  response.provenance = 'inferred';
  expect(buildFollowups(input)[0]?.status).toBe('candidate');
});

it('withholds a retracted answer only once its replacement is known and effective', async () => {
  const { input, prompt, response, refunds } = await example();
  const correction: ObsLine = {
    ...response,
    category: 'supersedes',
    written: '2026-04-15',
    loc: { ...response.loc, lines: [41, 41], line_id: 'f01234567890' },
  };
  refunds.lines.push(correction);
  refunds.text.set(41, '- [supersedes] Withdrawn in error');
  response.superseded_by = [correction.loc];
  correction.valid = { from: '2026-04-05' };
  response.valid = { from: '2026-04-01', to: '2026-04-05' };
  // The server has already supplied an end derived from the backdated retraction.
  const before = buildFollowups(input);
  expect(before[0]?.status).toBe('resolution');
  expect(JSON.stringify(before)).not.toContain('f01234567890');
  expect(buildFollowups({ ...input, asOf: '2026-04-15' })[0]).toMatchObject({
    status: 'open',
    evidence: [{ role: 'withdrawn' }],
  });
  prompt.superseded_by = [response.loc];
  expect(buildFollowups({ ...input, asOf: '2026-04-15' })[0]).toMatchObject({
    status: 'review',
    evidence: [{ role: 'withdrawn' }],
  });
  render(
    <MemoryRouter>
      <Followups {...input} onReview={vi.fn()} onDismiss={vi.fn()} onResume={vi.fn()} />
    </MemoryRouter>,
  );
  await userEvent.setup().click(screen.getByText('Revisit unfinished work'));
  expect(screen.getByRole('link', { name: /harbor-refunds/ }).getAttribute('href')).toContain(
    'as_of=2026-04-01',
  );
  correction.valid = { from: '2026-05-01' };
  expect(buildFollowups({ ...input, asOf: '2026-04-15' })[0]?.status).toBe('resolution');
  correction.written = '2027';
  expect(buildFollowups({ ...input, asOf: '2026-06-01' })).toMatchObject([
    { status: 'resolution' },
  ]);
  correction.written = '2026-05';
  expect(buildFollowups({ ...input, asOf: '2026-05-15' })[0]?.evidence[0]?.role).toBe('unchecked');
  expect(buildFollowups({ ...input, asOf: '2026-06-01' })[0]?.evidence[0]?.role).toBe('withdrawn');
  refunds.lines.pop();
  expect(buildFollowups(input)[0]).toMatchObject({
    status: 'review',
    evidence: [{ role: 'unchecked' }],
  });
});

it('uses an exact stamp even when the observation is dated only to a year or month', async () => {
  const { input, prompt, response } = await example();
  prompt.date = '2026';
  response.date = '2026-04';
  expect(buildFollowups(input)[0]?.status).toBe('resolution');
  response.date = '2026-05';
  expect(buildFollowups(input)[0]?.status).toBe('open');
});

it('links both sides in the current note when neither has a selectable day', async () => {
  const { input, prompt, response, refunds } = await example();
  prompt.superseded_by = [response.loc];
  prompt.valid = { from: '2026-03-10', to: '2026-01-01' };
  response.valid = { from: '2026-01-01', to: '2026-01-01' };
  const correction: ObsLine = {
    ...response,
    category: 'supersedes',
    written: '2026-04-12',
    valid: { from: '2026-01-01' },
    loc: { ...response.loc, lines: [41, 41], line_id: '123456abcdef' },
  };
  refunds.lines.push(correction);
  refunds.text.set(41, '- [supersedes] The deputy rule was withdrawn.');
  response.superseded_by = [correction.loc];
  const [earlier] = buildFollowups({ ...input, asOf: '2026-04-11' });
  expect(earlier).toMatchObject({ status: 'resolution', evidence: [{ currentNoteOnly: true }] });
  expect(JSON.stringify(earlier)).not.toContain('123456abcdef');
  render(
    <MemoryRouter>
      <Followups {...input} onReview={vi.fn()} onResume={vi.fn()} onDismiss={vi.fn()} />
    </MemoryRouter>,
  );
  await userEvent.setup().click(screen.getByText('Revisit unfinished work'));
  const links = screen.getAllByRole('link', { name: /current note/i });
  expect(links.map((link) => link.getAttribute('href'))).toEqual([
    `/inspect?vault=team%2Fharbor&note=decisions%2Fharbor-shipping.md&line=${original.line}`,
    `/inspect?vault=team%2Fharbor&note=decisions%2Fharbor-refunds.md&line=${ref.line}`,
  ]);
  expect(screen.getByText(/original ended or was replaced/i)).toBeVisible();
});

it('keeps an item for review when its own replacement is outside the project', async () => {
  const { input, prompt } = await example();
  prompt.superseded_by = [{ ...prompt.loc, note: 'ops/elsewhere.md', line_id: 'f12345678901' }];
  const [item] = buildFollowups({ ...input, work: [{ original, kind: 'question', answers: [] }] });
  expect(item).toMatchObject({ status: 'review', originalState: 'unchecked', evidence: [] });
  expect(JSON.stringify(item)).not.toContain('elsewhere');
});

it('keeps both citations when two observations support the same answer', async () => {
  const { input, response, refunds } = await example();
  const second = { ...ref, line: '123456abcdef' };
  refunds.lines.push({
    ...response,
    loc: { ...response.loc, lines: [41, 41], line_id: second.line },
  });
  refunds.text.set(41, '- [fact] The deputy signed the last refund.');
  const [item] = buildFollowups({
    ...input,
    work: [
      { original, kind: 'question', answers: [answer, { ref: second, position: answer.position }] },
    ],
  });
  expect(item?.status).toBe('resolution');
  expect(item?.evidence.map((e) => e.line)).toEqual([ref.line, second.line]);
});

it('shows conflicting positions, drift and an explicit owner statement without choosing a winner', async () => {
  const { input, response, refunds } = await example();
  response.anchors = [
    {
      anchor: 'code://example.test/demo/refunds@abcdef0',
      basis: 'blob',
      drift: 'changed',
      line: 40,
    },
  ];
  const alternative = { ...ref, line: 'f12345678901' };
  refunds.lines.push({
    ...response,
    loc: { ...response.loc, line_id: alternative.line, lines: [41, 41] },
    anchors: [],
    sources: [],
    unsourced: 'the April call',
  });
  refunds.text.set(41, '- [decision] The manager signs instead.');
  const work = [
    {
      original,
      kind: 'question' as const,
      answers: [answer, { ref: alternative, position: 'manager', resolves: true as const }],
    },
  ];
  const view = (items: FollowupInput['work']) => (
    <MemoryRouter>
      <Followups
        {...input}
        work={items}
        project={{
          ...input.project,
          gaps: [
            { kind: 'queue', queue: 'drift', read: 0, total: null },
            { kind: 'cut', what: 'drift' },
          ],
        }}
        onReview={vi.fn()}
        onDismiss={vi.fn()}
        onResume={vi.fn()}
      />
    </MemoryRouter>
  );
  const { rerender } = render(view(work));
  await userEvent.setup().click(screen.getByText('Revisit unfinished work'));
  expect(screen.getByText('Conflicting answers')).toBeVisible();
  expect(screen.queryByText(/Incomplete reading/)).toBeNull();
  expect(screen.getByText('Check the cited code.')).toBeVisible();
  expect(screen.getByText(/Owner statement/)).toBeVisible();
  expect(screen.getAllByRole('link')).toHaveLength(3);
  expect(screen.queryByText('Explicit resolution')).toBeNull();
  response.superseded_by = [{ ...response.loc, note: 'ops/elsewhere.md' }];
  rerender(view(work));
  expect(screen.getByText('Needs review')).toBeVisible();
  rerender(view([]));
  expect(screen.queryByText('Revisit unfinished work')).toBeNull();
});

it('excludes expired, future, same-day and imprecisely dated answers', async () => {
  const { input, response } = await example();
  response.valid = { from: '2026-04-01', to: input.asOf };
  expect(buildFollowups(input)[0]?.status).toBe('open');
  response.valid = { from: '2026-05-01' };
  expect(buildFollowups(input)[0]?.evidence).toEqual([]);
  response.valid = { from: '2026-04-01' };
  response.date = '2026-05-01';
  expect(buildFollowups(input)[0]?.evidence).toEqual([]);
  delete response.date;
  for (const written of ['2026-03-10', '2026-04', '2026-04-13', '2026-02-29']) {
    response.written = written;
    expect(buildFollowups(input)[0]?.evidence).toEqual([]);
  }
  delete response.written;
  expect(buildFollowups(input)[0]?.evidence).toEqual([]);
  expect(buildFollowups({ ...input, asOf: '2026-03-09' })).toEqual([]);
  expect(buildFollowups({ ...input, asOf: 'bad date' })).toEqual([]);
});

it('drops stale references immediately when access, scope or day changes', async () => {
  const { input, shipping, refunds } = await example();
  const onReview = vi.fn();
  const view = (props: FollowupInput) => (
    <MemoryRouter>
      <Followups {...props} onReview={onReview} onResume={vi.fn()} onDismiss={vi.fn()} />
    </MemoryRouter>
  );
  const user = userEvent.setup();
  const { rerender } = render(view(input));
  await user.click(screen.getByText('Revisit unfinished work'));
  expect(screen.getByText(reply)).toBeVisible();
  rerender(view({ ...input, asOf: '2026-04-10' }));
  expect(screen.queryByText(reply)).toBeNull();
  const project = {
    ...input.project,
    notes: [shipping],
    gaps: [{ kind: 'unread' as const, count: 1, watched: 1 }],
  };
  rerender(view({ ...input, project }));
  expect(screen.getByText(/Incomplete reading/)).toBeVisible();
  expect(screen.getByText('Still open')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Review' }));
  expect(JSON.stringify(onReview.mock.calls)).not.toContain(REFUNDS);
  expect(screen.getAllByRole('link')).toHaveLength(1);
  rerender(view({ ...input, project: { ...project, notes: [refunds] } }));
  expect(screen.queryByText('Revisit unfinished work')).toBeNull();
  expect(screen.queryByText(question)).toBeNull();
  expect(screen.queryByText(reply)).toBeNull();
  for (const scope of [
    { ...PROJECT, vault: 'other' },
    { ...PROJECT, folder: 'ops' },
  ]) {
    expect(buildFollowups({ ...input, project: { ...input.project, scope } })).toEqual([]);
  }
});
