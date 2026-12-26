import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes } from 'react-router';
import { expect, it, vi } from 'vitest';

import type { Link, LinksResult, NoteLoc, ReadResult } from '../api/generated';
import { appendResult, fakeApi, signedIn, WRITER } from '../compose/testing';
import { CHECKSUM, noteLoc, obsLine } from '../provenance/testing';
import { dependents } from './impact';
import ReviewPage from './ReviewPage';

// eval/impact, with Capacity as a reviewable observation (sources/ is read-only).
const vault = 'org';
const note = 'capacity.md';
const capacity = { vault, note, checksum: CHECKSUM };
const old = noteLoc(1, 'abcdef123456', vault, note);
const correction = noteLoc(2, 'feedfacecafe', vault, note);
const original = '- [decision] The hall seats 80 people.';
const replacement = 'The hall seats 40 people. Replaces [[Capacity#^abcdef123456]]';
const read: ReadResult = {
  loc: capacity,
  text: original + '\n- [supersedes] ' + replacement + ' #stated',
  lines: [
    obsLine({ loc: old, superseded_by: [correction] }),
    obsLine({ loc: correction, category: 'supersedes' }),
  ],
  truncated: false,
};
const seats = noteLoc(5, '111111111111', vault, 'seats.md');
const tickets = noteLoc(6, '222222222222', vault, 'tickets.md');
const citation: Link = {
  kind: 'relation',
  name: 'src',
  from: seats,
  to: capacity,
  depth: 1,
  text: '- [decision] Set out 80 chairs. src:[[Capacity]]',
};
const mention: Link = {
  kind: 'relation',
  name: 'mentions',
  from: tickets,
  to: { ...capacity, note: seats.note },
  depth: 2,
  text: '- [decision] Sell one ticket per seat. See [[Seating]]',
};
const path = '/review?vault=org&note=capacity.md&line=abcdef123456&correction=feedfacecafe';

function openReview(
  result: LinksResult | Error,
  url = path,
  source: ReadResult | Error | (() => ReadResult) = read,
) {
  let saved = false;
  const api = fakeApi(
    (route) => {
      if (route === 'review') {
        const items =
          saved || url !== '/review'
            ? []
            : [
                {
                  ...old,
                  kind: 'defect',
                  reason: 'no provenance tag',
                  provenance: null,
                  text: original,
                },
              ];
        return { items, total: items.length, more: false };
      }
      if (route === 'review_draft')
        return {
          title: 'Capacity',
          text: replacement,
          expected_checksum: CHECKSUM,
          offered_sources: [],
          anchors: [],
        };
      if (route === 'review_correct') {
        saved = true;
        return appendResult({
          vault,
          note,
          observations: [{ category: 'supersedes', text: replacement, provenance: 'stated' }],
        });
      }
      if (route === 'read') return typeof source === 'function' ? source() : source;
      if (route === 'links') return result;
      return new Error('unexpected call');
    },
    { sessions: true },
  );
  render(
    signedIn(
      <Routes>
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/inspect" element={<h1>Inspector</h1>} />
      </Routes>,
      { api, path: url, session: { ...WRITER, vaults: { read: [vault], write: [vault] } } },
    ),
  );
  return { api, user: userEvent.setup() };
}

it('shows the corrected capacity, direct citation and indirect mention after saving, without following served evidence or cycling', async () => {
  const lunch = noteLoc(3, '333333333333', vault, 'lunch.md');
  const { api, user } = openReview(
    {
      more: false,
      edges: [
        { ...citation, from: correction, to: old, name: 'supersedes' },
        { ...citation, from: lunch, kind: 'evidence' },
        citation,
        mention,
        { ...mention, depth: 3, from: seats, to: { ...capacity, note: tickets.note } },
      ],
    },
    '/review',
  );
  (await screen.findByRole('button', { name: 'Correct' })).focus();
  await user.keyboard('{Enter}');
  await user.type(await screen.findByLabelText('Where the owner stated it'), 'Fire inspection');
  await user.keyboard('{Control>}{Enter}{/Control}');
  const panel = await screen.findByRole('region', { name: 'What needs review?' });
  const view = within(panel);
  await view.findByText(/Set out 80 chairs/);
  expect(view.getByRole('link', { name: 'Original' })).toHaveAttribute(
    'href',
    '/inspect?vault=org&note=capacity.md&line=abcdef123456',
  );
  expect(view.getByRole('link', { name: 'Corrected' })).toHaveAttribute(
    'href',
    '/inspect?vault=org&note=capacity.md&line=feedfacecafe',
  );
  expect(panel).toHaveTextContent(/80 people.*40 people/);
  expect(panel).toHaveTextContent(
    /Direct.*seats.md cites capacity.md.*Indirect.*tickets.md mentions seats.md cites capacity.md/,
  );
  expect(panel).not.toHaveTextContent('lunch');
  expect(view.getAllByText(/Set out 80 chairs/)).toHaveLength(1);
  expect(api.calls.filter((c) => c.tool === 'links')).toEqual([
    {
      tool: 'links',
      args: {
        vault,
        note,
        direction: 'in',
        kind: ['relation'],
        depth: 3,
        limit: 50,
        verbosity: 'detailed',
      },
    },
  ]);
  expect(
    api.calls.filter((c) => !['review', 'read', 'links'].includes(c.tool)).map((c) => c.tool),
  ).toEqual(['review_draft', 'review_correct']);
  const ticket = view.getByRole('link', { name: 'tickets.md' });
  expect(ticket).toHaveAttribute('href', '/inspect?vault=org&note=tickets.md&line=222222222222');
  ticket.focus();
  await user.tab();
  expect(document.activeElement).toHaveAttribute(
    'href',
    '/inspect?vault=org&note=seats.md&line=111111111111',
  );
  await user.keyboard('{Enter}');
  await screen.findByRole('heading', { name: 'Inspector' });
});

it('cannot bridge a hidden note, a same-path twin or a missing hop on a shared review link', async () => {
  const hidden: NoteLoc = { ...seats, vault: 'person/other' };
  openReview({
    more: false,
    edges: [
      { ...citation, from: hidden },
      { ...mention, to: hidden },
      mention,
      { ...citation, to: { ...capacity, vault: hidden.vault } },
    ],
  });
  await screen.findByText(/Incomplete/);
  expect(screen.getByRole('region', { name: 'What needs review?' })).not.toHaveTextContent(
    /other|seats.md|tickets.md|chairs/,
  );
});

it('keeps the citation when the same line also mentions Capacity and rejects pointers to other lines', async () => {
  openReview({
    more: false,
    edges: [
      { ...citation, name: 'mentions' },
      citation,
      { ...mention, to: { ...seats, line_id: '123456abcdef' } },
      { ...citation, from: tickets, to: correction },
    ],
  });
  const panel = await screen.findByRole('region', { name: 'What needs review?' });
  await within(panel).findByText('cites', { exact: false });
  expect(within(panel).getAllByRole('link', { name: 'seats.md' })).toHaveLength(1);
  expect(panel).not.toHaveTextContent(/tickets.md|mentions/);
});

it('stops at the depth limit even when the server expanded two lines together', async () => {
  const third = noteLoc(1, 'dddddddddddd', vault, 'door.md');
  const fourth = noteLoc(1, 'eeeeeeeeeeee', vault, 'signs.md');
  openReview({
    more: false,
    edges: [
      citation,
      mention,
      { ...mention, depth: 3, from: third, to: tickets },
      { ...mention, depth: 3, from: fourth, to: third },
    ],
  });
  await screen.findByText(/Incomplete/);
  expect(screen.getByRole('link', { name: 'door.md' })).toBeInTheDocument();
  expect(screen.queryByRole('link', { name: 'signs.md' })).toBeNull();
});

it('bounds a large result and avoids a cut edge even when its text is present', async () => {
  openReview({
    more: false,
    edges: [
      { ...citation, cut: true },
      ...Array.from({ length: 50 }, (_, n) => ({
        ...citation,
        from: { ...seats, note: `candidate-${String(n)}.md` },
      })),
    ],
  });
  await screen.findByText(/Incomplete/);
  expect(screen.getAllByRole('link', { name: /candidate-/ })).toHaveLength(49);
  expect(screen.queryByRole('link', { name: 'seats.md' })).toBeNull();
});

it('does not expand a link to a correction it cannot read back', async () => {
  const { api } = openReview({ more: false, edges: [citation] }, path, new Error('not found'));
  await screen.findByText(/could not be verified/);
  expect(api.calls.some((c) => c.tool === 'links')).toBe(false);
});

it('reports an empty walk and lets a reader close it without writing', async () => {
  const { api, user } = openReview({ more: false, edges: [] });
  await screen.findByText(/No matching links/);
  expect(screen.queryByText(/Incomplete/)).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Close' }));
  expect(screen.queryByRole('region', { name: 'What needs review?' })).toBeNull();
  expect(api.calls.every((c) => ['review', 'read', 'links'].includes(c.tool))).toBe(true);
});

it('reports missing link data separately from an empty answer', async () => {
  openReview(new Error('not found'));
  await screen.findByText(/Incoming links unavailable/);
  expect(screen.queryByText(/No matching links/)).toBeNull();
});

it('does not query or display a correction outside the session', async () => {
  const { api } = openReview({ more: false, edges: [citation] }, path.replace('org', 'private'));
  await screen.findByText(/could not be verified/);
  expect(api.calls.every((c) => c.tool === 'review')).toBe(true);
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  expect(screen.getByRole('region', { name: 'What needs review?' })).not.toHaveTextContent(
    /private|80 people|40 people/,
  );
});

function walk(...edges: Link[]) {
  return dependents(old, 'feedfacecafe', { more: false, edges });
}

it('follows a pointer through another line in the corrected note, in either edge order', () => {
  const rows = noteLoc(3, 'aaaaaaaaaaaa', vault, note);
  const first = { ...citation, from: rows, to: old };
  const second = { ...citation, to: rows };
  for (const edges of [
    [first, second],
    [second, first],
  ]) {
    const answer = walk(...edges);
    expect(answer.rows.map((row) => row.path.map((step) => step.from))).toEqual([
      [rows],
      [seats, rows],
    ]);
    expect(answer.incomplete).toBe(false);
  }
});

it('finds a third hop within the second server level and reports the depth bound', () => {
  const other = noteLoc(7, 'aaaaaaaaaaaa', vault, seats.note);
  const answer = walk(citation, { ...mention, to: other }, { ...mention, from: other, to: seats });
  expect(answer.rows[2]?.path.map((step) => step.from)).toEqual([tickets, other, seats]);
  expect(answer.incomplete).toBe(true);
});

it('ignores complete branches about other lines and replacement pointers', () => {
  const other = noteLoc(3, 'aaaaaaaaaaaa', vault, note);
  expect(walk({ ...citation, to: other }, mention)).toEqual({ rows: [], incomplete: false });
  const answer = walk(
    citation,
    { ...citation, name: 'supersedes', from: other, to: old },
    {
      ...mention,
      name: 'supersedes',
      from: noteLoc(8, 'bbbbbbbbbbbb', vault, seats.note),
      to: seats,
    },
  );
  expect(answer.rows.map((row) => row.path[0]?.from)).toEqual([seats]);
  expect(answer.incomplete).toBe(false);
});

it('distinguishes a partial or malformed page from an empty one', () => {
  expect(walk(mention).incomplete).toBe(true);
  expect(walk({ ...citation, cut: true }).incomplete).toBe(true);
  expect(walk({ ...citation, depth: 4 }).incomplete).toBe(true);
  expect(walk(...Array<Link>(51).fill(citation)).incomplete).toBe(true);
  expect(dependents(old, 'feedfacecafe', { more: true, edges: [] }).incomplete).toBe(true);
});

it('opens a non-observation relation at its line and version', async () => {
  openReview({
    more: false,
    edges: [
      { ...citation, from: { ...capacity, note: 'plan.md', lines: [7, 7] }, name: 'depends_on' },
    ],
  });
  expect(await screen.findByRole('link', { name: 'plan.md' })).toHaveAttribute(
    'href',
    '/inspect?vault=org&note=plan.md&at=7.ab12cd34',
  );
});

it('can recheck the source after an edit between read and links', async () => {
  const { api, user } = openReview({
    more: false,
    edges: [{ ...citation, to: { ...capacity, checksum: 'different' } }],
  });
  await screen.findByText(/Incomplete/);
  expect(screen.queryByText(/chairs/)).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Check again' }));
  await screen.findByText(/Incomplete/);
  expect(api.calls.filter((c) => c.tool === 'read')).toHaveLength(2);
});

it('waits for the replacement pointer before asking for incoming links', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  try {
    let indexed = false;
    const { api } = openReview({ more: false, edges: [citation] }, path, () =>
      indexed ? read : { ...read, lines: [obsLine({ loc: old })] },
    );
    await screen.findByText(/Checking the correction/);
    for (let i = 0; i < 4; i++)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });
    expect(api.calls.some((c) => c.tool === 'links')).toBe(false);
    indexed = true;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1000);
    });
    expect(await screen.findByText(/Set out 80 chairs/)).toBeInTheDocument();
  } finally {
    vi.useRealTimers();
  }
});
