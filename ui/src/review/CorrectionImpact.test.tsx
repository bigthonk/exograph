import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Link, LinksResult, NoteLoc, ReadResult, Session } from '../api/generated';
import { ALICE, appendResult, fakeApi, signedIn, WRITER } from '../compose/testing';
import { publishMemoryChange } from '../live/changes';
import { CHECKSUM, noteLoc, obsLine } from '../provenance/testing';
import { CorrectionImpact } from './CorrectionImpact';
import { dependents } from './impact';
import { resetImpactProgress, STORAGE_PREFIX } from './impactProgress';
import ReviewPage from './ReviewPage';

afterEach(() => {
  vi.restoreAllMocks();
  resetImpactProgress();
});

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
  result: LinksResult | Error | (() => LinksResult | Error | Promise<LinksResult>),
  url = path,
  source: ReadResult | Error | (() => ReadResult) = read,
  session: Session = { ...WRITER, vaults: { read: [vault], write: [vault] } },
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
      if (route === 'links') return typeof result === 'function' ? result() : result;
      return new Error('unexpected call');
    },
    { sessions: true },
  );
  const rendered = render(
    signedIn(
      <Routes>
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/inspect" element={<h1>Inspector</h1>} />
      </Routes>,
      { api, path: url, session },
    ),
  );
  return { ...rendered, api, user: userEvent.setup() };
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

const first: LinksResult = { more: true, cursor: 'next', edges: [citation] };
const more = () => screen.findByRole('button', { name: 'Load more links' });

function replies(...pages: (LinksResult | Error | Promise<LinksResult>)[]) {
  return () => pages.shift() ?? new Error('unexpected page');
}

function delayedPage() {
  let finish!: (reply: LinksResult) => void;
  const pending = new Promise<LinksResult>((resolve) => {
    finish = resolve;
  });
  return { pending, finish };
}

it('reaches the dependent after 55 references by keyboard, following one cursor at a time', async () => {
  const references = Array.from({ length: 55 }, (_, n) => ({
    ...citation,
    from: { ...seats, note: `reference-${String(n)}.md` },
  }));
  const { api, user } = openReview(
    replies(
      { ...first, edges: references.slice(0, 50) },
      { more: false, edges: [...references.slice(50), citation, citation, mention] },
    ),
  );
  const button = await more();
  expect(api.calls.filter((call) => call.tool === 'links')).toHaveLength(1);
  expect(screen.queryByText(/Sell one ticket/)).toBeNull();
  button.focus();
  await user.keyboard('{Enter}');
  await screen.findByText(/Sell one ticket/);
  expect(screen.getByText(/Pages checked in org: 2/)).toHaveFocus();
  const requests = api.calls.filter((call) => call.tool === 'links');
  expect(requests.map((call) => call.args)).toEqual([
    expect.objectContaining({ limit: 50 }),
    { ...(requests[0]?.args as object), cursor: 'next' },
  ]);
  expect(screen.getByText('Direct (56)')).toBeInTheDocument();
  expect(screen.getByText('Indirect (1)')).toBeInTheDocument();
  expect(screen.getByText(/Sell one ticket/).parentElement).toHaveTextContent(
    'tickets.md mentions seats.md cites capacity.md',
  );
  expect(screen.queryByText(/Incomplete/)).toBeNull();
});

it('recomputes the shortest visible path and never connects through a hidden intermediate', async () => {
  const hidden = { ...seats, vault: 'person/other' };
  const { user } = openReview(
    replies(
      { ...first, edges: [citation, mention] },
      {
        more: false,
        edges: [
          { ...mention, to: old, name: 'depends_on' },
          { ...citation, from: hidden },
          { ...mention, from: { ...tickets, note: 'hidden.md' }, to: hidden },
        ],
      },
    ),
  );
  await screen.findByText('Indirect (1)');
  await user.click(await more());
  await screen.findByText('Direct (2)');
  expect(screen.getByText(/Sell one ticket/).parentElement).toHaveTextContent(
    'tickets.md depends_on capacity.md',
  );
  expect(screen.queryByText(/Indirect|hidden.md/)).toBeNull();
  expect(screen.getByText(/Incomplete/)).toBeInTheDocument();
});

it.each([false, true])(
  'cancels with Escape after Tab (shift=%s), restores focus and ignores a late answer even after retry',
  async (shift) => {
    const { pending, finish } = delayedPage();
    const { api, user } = openReview(replies(first, pending, { more: false, edges: [] }));
    const button = await more();
    await user.click(button);
    await screen.findByRole('button', { name: 'Cancel' });
    await user.tab({ shift });
    expect(button).not.toHaveFocus();
    if (shift) expect(screen.getByRole('link', { name: 'Corrected' })).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(button).toHaveFocus();
    await user.keyboard('{Enter}');
    await screen.findByText('Direct (1)');
    await act(async () => {
      finish({ more: false, edges: [mention] });
      await pending;
    });
    expect(screen.queryByText(/Sell one ticket|Incomplete/)).toBeNull();
    expect(api.calls.filter((call) => call.tool === 'links')).toHaveLength(3);
  },
);

it('drops previous pages and verifies the correction again when the cursor expires', async () => {
  const { api, user } = openReview(
    replies(
      first,
      new ApiError(410, 'cursor_expired', 'changed'),
      { ...first, edges: [] },
      { more: false, edges: [] },
    ),
  );
  await user.click(await more());
  await screen.findByText(/started over/i);
  expect(screen.getByRole('heading', { name: 'What needs review?' })).toHaveFocus();
  expect(screen.queryByText(/chairs/)).toBeNull();
  expect(api.calls.filter((call) => call.tool === 'read')).toHaveLength(2);
  await user.click(await more());
  await screen.findByText(/No matching links/);
  expect(screen.queryByText(/started over/i)).toBeNull();
});

it('clears the previous reader’s pages and ignores an in-flight page on a session change', async () => {
  const { pending, finish } = delayedPage();
  const next = replies(first, pending);
  const api = fakeApi((tool) => (tool === 'read' ? read : next()));
  const { rerender } = render(signedIn(<CorrectionImpact />, { api, path }));
  await userEvent.setup().click(await more());
  const other = fakeApi(() => new Error('not found'));
  rerender(signedIn(<CorrectionImpact />, { api: other, path, session: ALICE }));
  expect(screen.queryByText(/chairs|hall seats/)).toBeNull();
  await act(async () => {
    finish({ more: false, edges: [mention] });
    await pending;
  });
  await screen.findByText(/could not be verified/);
  expect(screen.queryByText(/chairs|ticket/)).toBeNull();
  expect(other.calls.map((call) => call.tool)).toEqual(['read']);
});

it('stops at four pages with more links still unchecked', async () => {
  let page = 0;
  const { user } = openReview(() => ({ more: true, cursor: String(++page), edges: [] }));
  for (let i = 0; i < 3; i++) await user.click(await more());
  await screen.findByText(/page limit/i);
  expect(screen.queryByRole('button', { name: 'Load more links' })).toBeNull();
  expect(screen.queryByText(/No matching links/)).toBeNull();
  expect(page).toBe(4);
});

it('keeps the first page on a network failure and reports earlier cuts after retry', async () => {
  const { user } = openReview(
    replies({ ...first, cut: true }, new Error('offline'), { more: false, edges: [mention] }),
  );
  await user.click(await more());
  await screen.findByText(/next page was unavailable/);
  expect(screen.getByText(/chairs/)).toBeInTheDocument();
  await user.click(await more());
  await screen.findByText('Indirect (1)');
  expect(screen.getByText(/Incomplete/)).toBeInTheDocument();
  expect(screen.queryByText(/next page was unavailable|Load more links/)).toBeNull();
});

it('drops earlier rows if a later page names another revision of an intermediate', async () => {
  const { user } = openReview(
    replies(first, {
      more: false,
      edges: [{ ...mention, to: { ...seats, checksum: `sha256:${'3'.repeat(64)}` } }],
    }),
  );
  await user.click(await more());
  await screen.findByText(/A note changed/);
  expect(screen.queryByText(/chairs|ticket|No matching links/)).toBeNull();
});

it('keeps valid rows but reports incomplete coverage for a malformed target checksum', () => {
  const answer = walk(citation, { ...mention, to: { ...seats, checksum: 'not-a-hash' } });
  expect(answer.rows).toHaveLength(1);
  expect(answer.incomplete).toBe(true);
  expect(answer.changed).toBeUndefined();
});

it('starts with a fresh first page when a live read sees a new source revision', async () => {
  let source = read;
  const { user } = openReview(
    replies(first, { more: false, edges: [mention] }, { more: false, edges: [] }),
    path,
    () => source,
  );
  await user.click(await more());
  await screen.findByText('Indirect (1)');
  const checksum = `sha256:${'2'.repeat(64)}`;
  const updated = { ...correction, checksum };
  source = {
    ...read,
    loc: { ...capacity, checksum },
    lines: [
      obsLine({ loc: { ...old, checksum }, superseded_by: [updated] }),
      obsLine({ loc: updated, category: 'supersedes' }),
    ],
  };
  act(() => publishMemoryChange('look'));
  await screen.findByText(/No matching links/, {}, { timeout: 3000 });
  expect(screen.queryByText(/chairs|ticket/)).toBeNull();
});

it('stops when the next cursor repeats', async () => {
  const { user } = openReview(first);
  await user.click(await more());
  expect(screen.getByText(/Incomplete/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Load more links' })).toBeNull();
});

it('distinguishes missing edges without a cursor from an empty result', async () => {
  openReview({ more: true });
  await screen.findByText(/Incomplete/);
  expect(screen.queryByText(/No matching links|Load more links/)).toBeNull();
});

function walk(...edges: Link[]) {
  return dependents(old, 'feedfacecafe', [{ more: false, edges }]);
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
  expect(walk({ ...citation, to: null as unknown as NoteLoc }).incomplete).toBe(true);
  expect(walk({ ...citation, depth: Number.NaN }).incomplete).toBe(true);
  expect(
    dependents(old, 'feedfacecafe', [{ edges: [] } as unknown as LinksResult]).incomplete,
  ).toBe(true);
  expect(walk(mention).incomplete).toBe(true);
  expect(walk({ ...citation, cut: true }).incomplete).toBe(true);
  expect(walk({ ...citation, depth: 4 }).incomplete).toBe(true);
  expect(walk(...Array<Link>(51).fill(citation)).incomplete).toBe(true);
  expect(dependents(old, 'feedfacecafe', [{ more: true, edges: [] }]).incomplete).toBe(true);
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
    edges: [{ ...citation, to: { ...capacity, checksum: `sha256:${'4'.repeat(64)}` } }],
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

it('resumes personal progress across interruption on page two and restart without retaining note text or writing to the server', async () => {
  const page1: LinksResult = { more: true, cursor: 'p2', edges: [citation] };
  const page2: LinksResult = { more: true, cursor: 'p3', edges: [mention] };

  const firstVisit = openReview(replies(page1, page2));
  await screen.findByText(/Set out 80 chairs/);

  // Opening does not implicitly mark dependents inspected.
  expect(screen.getByText(/0 of 1 loaded dependent inspected/)).toBeInTheDocument();
  expect(screen.getByText(/Unread pages remain unresolved/)).toBeInTheDocument();
  expect(Object.keys(window.localStorage).filter((k) => k.startsWith(STORAGE_PREFIX))).toEqual([]);

  // Explicitly mark page 1 dependent inspected, then advance to page 2.
  await firstVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  expect(screen.getByText(/1 of 1 loaded dependent inspected/)).toBeInTheDocument();
  expect(screen.getByText(/Unread pages remain unresolved/)).toBeInTheDocument();
  expect(screen.queryByText(/All visible dependents inspected/)).toBeNull();

  await firstVisit.user.click(await more());
  await screen.findByText(/Sell one ticket/);
  await firstVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: tickets.md, line 222222222222' }),
  );
  expect(screen.getByText(/2 of 2 loaded dependents inspected/)).toBeInTheDocument();
  expect(screen.getByText(/Unread pages remain unresolved/)).toBeInTheDocument();

  // Stored progress retains no note text or line bodies, and makes zero shared writes.
  const progressKeys = Object.keys(window.localStorage).filter((k) => k.startsWith(STORAGE_PREFIX));
  expect(progressKeys).toHaveLength(2);
  const rawStored = progressKeys
    .map((k) => `${k}:${window.localStorage.getItem(k) ?? ''}`)
    .join('\n');
  expect(rawStored).not.toMatch(/80 people|40 people|80 chairs|Sell one ticket|Seating|Capacity/);
  expect(
    firstVisit.api.calls.every((call) => ['review', 'read', 'links'].includes(call.tool)),
  ).toBe(true);
  expect(firstVisit.api.opened).toEqual([]);

  // Interruption and restart: unmount completely and open a fresh session on the same URL.
  firstVisit.unmount();
  resetImpactProgress();

  const secondVisit = openReview(replies(page1, page2));
  await screen.findByText(/Set out 80 chairs/);

  // Page 1 check is restored; unread page 2 stays visibly unresolved and its note text is not cached.
  expect(
    screen.getByRole('button', { name: 'Mark unresolved: seats.md, line 111111111111' }),
  ).toBeInTheDocument();
  expect(screen.queryByText(/Sell one ticket/)).toBeNull();
  expect(screen.getByText(/Unread pages remain unresolved/)).toBeInTheDocument();
  expect(screen.getByText(/1 saved check not in the loaded pages/)).toBeInTheDocument();

  // Loading page 2 again restores the page 2 check; page 3 still stays visibly unresolved.
  await secondVisit.user.click(await more());
  await screen.findByText(/Sell one ticket/);
  expect(
    screen.getByRole('button', { name: 'Mark unresolved: tickets.md, line 222222222222' }),
  ).toBeInTheDocument();
  expect(screen.getByText(/2 of 2 loaded dependents inspected/)).toBeInTheDocument();
  expect(screen.getByText(/Unread pages remain unresolved/)).toBeInTheDocument();
  expect(screen.queryByText(/saved check not in the loaded pages/)).toBeNull();
  expect(
    secondVisit.api.calls.every((call) => ['review', 'read', 'links'].includes(call.tool)),
  ).toBe(true);
  expect(secondVisit.api.opened).toEqual([]);
});

it('reopens a dependent when its revision changes and lets the caller re-inspect it', async () => {
  const firstVisit = openReview({ more: false, edges: [citation, mention] });
  await screen.findByText(/Set out 80 chairs/);

  await firstVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  await firstVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: tickets.md, line 222222222222' }),
  );
  expect(screen.getByText(/All visible dependents inspected/)).toBeInTheDocument();
  firstVisit.unmount();

  // seats.md changed revision; tickets.md stayed at the same revision.
  const nextChecksum = `sha256:${'5'.repeat(64)}`;
  const changedSeats = { ...seats, checksum: nextChecksum };
  const secondVisit = openReview({
    more: false,
    edges: [
      { ...citation, from: changedSeats },
      { ...mention, to: { vault, note: seats.note, checksum: nextChecksum } },
    ],
  });
  await screen.findByText(/Set out 80 chairs/);

  expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
  expect(screen.getByText(/1 remaining/)).toBeInTheDocument();
  expect(screen.getByText(/1 changed since last check and reopened/)).toBeInTheDocument();
  expect(screen.getByText('Reopened · changed')).toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  ).toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: 'Mark unresolved: tickets.md, line 222222222222' }),
  ).toBeInTheDocument();

  // Re-inspecting seats.md at the new revision resolves it again.
  await secondVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  expect(screen.getByText(/All visible dependents inspected/)).toBeInTheDocument();
  expect(screen.queryByText('Reopened · changed')).toBeNull();
  secondVisit.unmount();

  // Editing the dependent line itself produces a new line_id and checksum: starts unresolved.
  const editedSeats = {
    ...noteLoc(5, '777777777777', vault, 'seats.md'),
    checksum: `sha256:${'6'.repeat(64)}`,
  };
  openReview({ more: false, edges: [{ ...citation, from: editedSeats }] });
  await screen.findByText(/0 of 1 loaded dependent inspected/);
  expect(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 777777777777' }),
  ).toBeInTheDocument();
});

it('warns on a replacement correction and starts fresh progress for the replacement without leaking unreadable vaults', async () => {
  const corr2 = noteLoc(3, 'cafebabedead', vault, note);
  const hiddenReplacement = noteLoc(4, '999999999999', 'person/secret', 'secret.md');
  const readWithReplacement: ReadResult = {
    loc: capacity,
    text:
      original +
      '\n- [supersedes] ' +
      replacement +
      ' #stated\n- [supersedes] The hall seats 30 people. Replaces [[Capacity#^feedfacecafe]] #stated',
    lines: [
      obsLine({ loc: old, superseded_by: [correction] }),
      obsLine({
        loc: correction,
        category: 'supersedes',
        superseded_by: [corr2, hiddenReplacement],
      }),
      obsLine({ loc: corr2, category: 'supersedes' }),
    ],
    truncated: false,
  };

  // Mark seats.md inspected under the first correction.
  const firstVisit = openReview({ more: false, edges: [citation] }, path, read);
  await screen.findByText(/Set out 80 chairs/);
  await firstVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  expect(screen.getByText(/All visible dependents inspected/)).toBeInTheDocument();
  firstVisit.unmount();

  // Revisit after corr2 replaces corr1.
  const secondVisit = openReview({ more: false, edges: [citation] }, path, readWithReplacement);
  await screen.findByText(/This correction was replaced by a newer correction/);
  expect(screen.getByRole('region', { name: 'What needs review?' })).not.toHaveTextContent(
    /secret|999999999999/,
  );
  expect(screen.queryByText(/All visible dependents inspected/)).toBeNull();

  // Follow the replacement correction link: progress starts fresh (0 inspected), no writes.
  await secondVisit.user.click(
    screen.getByRole('link', { name: /Check replacement correction \(cafebabedead\)/ }),
  );
  await screen.findByText(/0 of 1 loaded dependent inspected/);
  expect(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  ).toBeInTheDocument();
  expect(
    secondVisit.api.calls.every((call) => ['review', 'read', 'links'].includes(call.tool)),
  ).toBe(true);
  secondVisit.unmount();

  // Another direct replacement of the original line also links to a separate fresh check.
  const altReplacement = noteLoc(4, 'deadbeef0001', vault, note);
  const readWithOriginalAlt: ReadResult = {
    loc: capacity,
    text:
      original +
      '\n- [supersedes] ' +
      replacement +
      ' #stated\n- [supersedes] The hall seats 25 people. Replaces [[Capacity#^abcdef123456]] #stated',
    lines: [
      obsLine({ loc: old, superseded_by: [correction, altReplacement] }),
      obsLine({ loc: correction, category: 'supersedes' }),
      obsLine({ loc: altReplacement, category: 'supersedes' }),
    ],
    truncated: false,
  };
  const thirdVisit = openReview({ more: false, edges: [citation] }, path, readWithOriginalAlt);
  await screen.findByText(/Another replacement exists for the original line/);
  await thirdVisit.user.click(
    screen.getByRole('link', { name: /Check replacement correction \(deadbeef0001\)/ }),
  );
  await screen.findByText(/0 of 1 loaded dependent inspected/);
});

it('does not disclose unreadable replacement pointers and treats cut readable pointers as shortened', async () => {
  const hiddenReplacement = noteLoc(4, '999999999999', 'person/secret', 'secret.md');
  const readHiddenOnly: ReadResult = {
    ...read,
    lines: [
      obsLine({ loc: old, superseded_by: [correction, hiddenReplacement] }),
      obsLine({ loc: correction, category: 'supersedes', superseded_by: [hiddenReplacement] }),
    ],
  };
  const hiddenVisit = openReview({ more: false, edges: [citation] }, path, readHiddenOnly);
  await screen.findByText(/Set out 80 chairs/);
  await hiddenVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  const panel = screen.getByRole('region', { name: 'What needs review?' });
  expect(panel).not.toHaveTextContent(
    /replaced by a newer correction|Another replacement exists|secret|999999999999/i,
  );
  expect(screen.getByText(/All visible dependents inspected/)).toBeInTheDocument();
  hiddenVisit.unmount();

  const cutReadable: NoteLoc = { ...noteLoc(4, 'aaaaaaaaaaaa', vault, note), cut: true };
  const readCutPointer: ReadResult = {
    ...read,
    lines: [
      obsLine({ loc: old, superseded_by: [correction] }),
      obsLine({ loc: correction, category: 'supersedes', superseded_by: [cutReadable] }),
    ],
  };
  openReview({ more: false, edges: [citation] }, path, readCutPointer);
  await screen.findByText(/The source note was shortened/);
  expect(screen.queryByText(/replaced by a newer correction/i)).toBeNull();
  expect(screen.queryByText(/All visible dependents inspected/)).toBeNull();
});

it('keeps personal progress isolated per caller and per project', async () => {
  // Caller Ada marks seats.md inspected in org.
  const adaVisit = openReview({ more: false, edges: [citation, mention] });
  await screen.findByText(/Set out 80 chairs/);
  await adaVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
  adaVisit.unmount();

  // Caller Alice opens the exact same URL in the same browser: starts at 0 inspected.
  const aliceVisit = openReview({ more: false, edges: [citation, mention] }, path, read, ALICE);
  await screen.findByText(/Set out 80 chairs/);
  expect(screen.getByText(/0 of 2 loaded dependents inspected/)).toBeInTheDocument();
  await aliceVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: tickets.md, line 222222222222' }),
  );
  expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
  await aliceVisit.user.click(screen.getByRole('button', { name: 'Clear progress' }));
  expect(screen.getByText(/0 of 2 loaded dependents inspected/)).toBeInTheDocument();
  aliceVisit.unmount();

  // Ada's progress in org is still intact.
  const adaBack = openReview({ more: false, edges: [citation, mention] });
  await screen.findByText(/Set out 80 chairs/);
  expect(
    screen.getByRole('button', { name: 'Mark unresolved: seats.md, line 111111111111' }),
  ).toBeInTheDocument();
  adaBack.unmount();

  // Same note/lines in another project/vault starts fresh for Ada.
  const otherVault = 'team/ops';
  const opsOld = noteLoc(1, 'abcdef123456', otherVault, note);
  const opsCorr = noteLoc(2, 'feedfacecafe', otherVault, note);
  const opsSeats = noteLoc(5, '111111111111', otherVault, 'seats.md');
  const opsRead: ReadResult = {
    ...read,
    loc: { ...capacity, vault: otherVault },
    lines: [
      obsLine({ loc: opsOld, superseded_by: [opsCorr] }),
      obsLine({ loc: opsCorr, category: 'supersedes' }),
    ],
  };
  openReview(
    {
      more: false,
      edges: [{ ...citation, from: opsSeats, to: { ...capacity, vault: otherVault } }],
    },
    path.replace('vault=org', `vault=${encodeURIComponent(otherVault)}`),
    opsRead,
    { ...WRITER, vaults: { read: [vault, otherVault], write: [vault, otherVault] } },
  );
  await screen.findByText(/0 of 1 loaded dependent inspected/);
});

it('keeps incomplete paths and shortened source notes visibly unresolved even when loaded rows are inspected', async () => {
  const { user } = openReview({ more: false, edges: [citation, { ...mention, cut: true }] }, path, {
    ...read,
    truncated: true,
  });
  await screen.findByText(/Set out 80 chairs/);
  await user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  expect(screen.getByText(/1 of 1 loaded dependent inspected/)).toBeInTheDocument();
  expect(screen.getByText(/Unchecked paths remain unresolved/)).toBeInTheDocument();
  expect(screen.queryByText(/All visible dependents inspected/)).toBeNull();
});

it('rejects malformed edges missing or forging a checksum or line identifier and isolates storage warnings per caller', async () => {
  expect(
    dependents(old, 'feedfacecafe', [
      { more: false, edges: [{ ...citation, from: { ...seats, checksum: '' } }] },
    ]),
  ).toEqual({ rows: [], incomplete: true });
  expect(
    dependents(old, 'feedfacecafe', [
      { more: false, edges: [{ ...citation, from: { ...seats, checksum: 'Set out 80 chairs' } }] },
    ]),
  ).toEqual({ rows: [], incomplete: true });
  expect(
    dependents(old, 'feedfacecafe', [
      { more: false, edges: [{ ...citation, from: { ...seats, line_id: 'Set out 80 chairs' } }] },
    ]),
  ).toEqual({ rows: [], incomplete: true });
  // Malformed target line_id (arbitrary text or empty string) must mark incomplete, never negative.
  expect(
    dependents(old, 'feedfacecafe', [
      { more: false, edges: [{ ...citation, to: { ...capacity, line_id: 'Set out 80 chairs' } }] },
    ]),
  ).toEqual({ rows: [], incomplete: true });
  expect(
    dependents(old, 'feedfacecafe', [
      { more: false, edges: [{ ...citation, to: { ...capacity, line_id: '' } }] },
    ]),
  ).toEqual({ rows: [], incomplete: true });
  // Non-string runtime fields must not coerce or throw.
  expect(
    dependents(old, 'feedfacecafe', [
      {
        more: false,
        edges: [
          {
            ...citation,
            from: { ...seats, line_id: 111111111111 as unknown as string },
          },
          {
            ...citation,
            from: { ...seats, note: null as unknown as string },
          },
        ],
      },
    ]),
  ).toEqual({ rows: [], incomplete: true });

  // Persist Alice's check first, then fail Ada's write and confirm Alice does not get Ada's warning.
  const aliceSeed = openReview({ more: false, edges: [citation] }, path, read, ALICE);
  await screen.findByText(/Set out 80 chairs/);
  await aliceSeed.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  aliceSeed.unmount();

  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('quota exceeded', 'QuotaExceededError');
  });
  const adaVisit = openReview({ more: false, edges: [citation] });
  await screen.findByText(/Set out 80 chairs/);
  await adaVisit.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  expect(screen.getByText(/Browser storage is unavailable/)).toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: 'Mark unresolved: seats.md, line 111111111111' }),
  ).toBeInTheDocument();
  adaVisit.unmount();

  // Alice's persisted bucket still reads cleanly with no false storage-unavailable warning.
  openReview({ more: false, edges: [citation] }, path, read, ALICE);
  await screen.findByText(/All visible dependents inspected/);
  expect(screen.queryByText(/Browser storage is unavailable/)).toBeNull();
});

const unmarkSeats = 'Mark unresolved: seats.md, line 111111111111';
const undos = [unmarkSeats, 'Clear progress'];
const markSeats = { name: 'Mark inspected: seats.md, line 111111111111' };
const markTickets = { name: 'Mark inspected: tickets.md, line 222222222222' };
const savedChecks = () =>
  Object.keys(window.localStorage).filter((key) => key.startsWith(STORAGE_PREFIX));

/** Blocks every read and write of browser storage until the returned function is called. */
function blockStorage(): () => void {
  const spies = (['getItem', 'setItem', 'removeItem'] as const).map((method) =>
    vi.spyOn(Storage.prototype, method).mockImplementation(() => {
      throw new DOMException('blocked', 'SecurityError');
    }),
  );
  return () => {
    for (const spy of spies) spy.mockRestore();
  };
}

/** Refuses any access to browser storage, also to a count of its keys, until the returned function is called. */
function refuseStorage(): () => void {
  const spy = vi.spyOn(window, 'localStorage', 'get').mockImplementation(() => {
    throw new DOMException('blocked', 'SecurityError');
  });
  return () => {
    spy.mockRestore();
  };
}

/** What an open page gets when another page has written `key`, or emptied storage (`null`). */
const storageArea = window.localStorage;
function announce(key: string | null, newValue: string | null = null) {
  act(() => {
    window.dispatchEvent(new StorageEvent('storage', { key, newValue, storageArea }));
  });
}

it.each(undos)(
  'keeps a saved check unresolved after "%s" on its temporary copy while storage is blocked',
  async (undo) => {
    const both: LinksResult = { more: false, edges: [citation, mention] };

    // Save the check of seats.md, then close the page.
    const seeded = openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    await seeded.user.click(screen.getByRole('button', markSeats));
    expect(savedChecks()).toHaveLength(1);
    seeded.unmount();
    resetImpactProgress();

    // Reopen: the page reads the saved check. Then reads and writes are blocked, and
    // the saved check does not show.
    const outage = openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
    const restore = blockStorage();
    announce(null);
    expect(screen.getByText(/0 of 2 loaded dependents inspected/)).toBeInTheDocument();
    await outage.user.click(screen.getByRole('button', markSeats));
    expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
    await outage.user.click(screen.getByRole('button', { name: undo }));
    expect(screen.getByText(/0 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(screen.queryByText(/Not removed/)).toBeNull();

    // Storage recovers. The next edit marks tickets.md: seats.md stays unresolved.
    restore();
    await outage.user.click(screen.getByRole('button', markTickets));
    expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(screen.getByRole('button', markSeats)).toBeInTheDocument();
    expect(savedChecks()).toHaveLength(1);
    outage.unmount();
    resetImpactProgress();

    // Restart.
    openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(screen.getByRole('button', markSeats)).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Mark unresolved: tickets.md, line 222222222222' }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/Browser storage is unavailable/)).toBeNull();
  },
);

it.each(undos)(
  'says that "%s" removed nothing on a page opened while storage cannot be read, and removes the check when asked again after recovery',
  async (undo) => {
    const both: LinksResult = { more: false, edges: [citation, mention] };
    const notRemoved =
      'Not removed. Your saved checks cannot be read right now, so what you marked stays. Try again once they can be read.';

    // Save the check of seats.md, then close the page.
    const seeded = openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    await seeded.user.click(screen.getByRole('button', markSeats));
    const [key = ''] = savedChecks();
    const before = window.localStorage.getItem(key);
    seeded.unmount();
    resetImpactProgress();

    // Opened during the outage: the saved check does not show, and seats.md is marked again.
    const restore = refuseStorage();
    const outage = openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    expect(screen.getByText(/0 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    await outage.user.click(screen.getByRole('button', markSeats));
    expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();

    // The mark stays, and the reader is told.
    await outage.user.click(screen.getByRole('button', { name: undo }));
    expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent(notRemoved);
    expect(screen.getByRole('button', { name: unmarkSeats })).toBeInTheDocument();

    // Storage recovers and nothing was removed. Asked again, the check goes.
    restore();
    expect(window.localStorage.getItem(key)).toBe(before);
    await outage.user.click(screen.getByRole('button', { name: undo }));
    expect(screen.getByText(/0 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(savedChecks()).toHaveLength(0);
    outage.unmount();
    resetImpactProgress();

    // Restart.
    openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    expect(screen.getByText(/0 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(screen.queryByRole('alert')).toBeNull();
  },
);

// What tells the first page of the later save, before its next edit.
const tellings = [
  'no storage event',
  'a storage event',
  'a storage event that comes after the next edit, as after a return from the back/forward cache',
];

it.each(
  undos.flatMap((undo) =>
    ['empty storage', 'a saved check'].flatMap((start) =>
      ['that read the saved checks before', 'opened during the outage'].flatMap((page) =>
        tellings.map((told) => [undo, start, page, told]),
      ),
    ),
  ),
)(
  'keeps a check that a second page saves at the same revision after "%s" while storage is blocked, starting with %s, on a page %s, with %s',
  async (undo, start, page, told) => {
    const both: LinksResult = { more: false, edges: [citation, mention] };
    const known = page === 'that read the saved checks before';

    // What a page saves for seats.md, taken from a real save. For a start with empty
    // storage it is undone again.
    const seeded = openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    await seeded.user.click(screen.getByRole('button', markSeats));
    const [key = ''] = savedChecks();
    const record = JSON.parse(window.localStorage.getItem(key) ?? '') as { t: number };
    if (start === 'empty storage')
      await seeded.user.click(screen.getByRole('button', { name: unmarkSeats }));
    seeded.unmount();
    resetImpactProgress();
    const at = start === 'empty storage' ? 0 : 1;
    expect(savedChecks()).toHaveLength(at);

    // The first page is open when storage goes out of reach, or is opened after that.
    let restore = () => {};
    if (!known) restore = refuseStorage();
    const first = openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    if (known) {
      expect(
        screen.getByText(new RegExp(`${String(at)} of 2 loaded dependents inspected`)),
      ).toBeInTheDocument();
      restore = refuseStorage();
      announce(null);
    }
    expect(screen.getByText(/0 of 2 loaded dependents inspected/)).toBeInTheDocument();

    // seats.md is marked there and the mark is undone. A page that has not read the
    // saved checks keeps the mark and says so.
    await first.user.click(screen.getByRole('button', markSeats));
    expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
    await first.user.click(screen.getByRole('button', { name: undo }));
    expect(
      screen.getByText(new RegExp(`${known ? '0' : '1'} of 2 loaded dependents inspected`)),
    ).toBeInTheDocument();
    expect(screen.queryAllByText(/Not removed/)).toHaveLength(known ? 0 : 1);
    restore();

    // A second page saves seats.md at the same revision and is closed.
    const newValue = JSON.stringify({ ...record, t: record.t + 1 });
    window.localStorage.setItem(key, newValue);
    if (told === 'a storage event') {
      announce(key, newValue);
      expect(screen.getByText(/1 of 2 loaded dependents inspected/)).toBeInTheDocument();
    }

    // The next edit on the first page marks tickets.md: the check of seats.md stays.
    await first.user.click(screen.getByRole('button', markTickets));
    if (told === tellings[2]) announce(key, newValue);
    expect(screen.getByText(/2 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(savedChecks()).toHaveLength(2);
    expect(window.localStorage.getItem(key)).toBe(newValue);
    first.unmount();
    resetImpactProgress();

    // Restart.
    openReview(both);
    await screen.findByText(/Set out 80 chairs/);
    expect(screen.getByText(/2 of 2 loaded dependents inspected/)).toBeInTheDocument();
    expect(screen.queryByText(/Browser storage is unavailable/)).toBeNull();
    expect(window.localStorage.getItem(key)).toBe(newValue);
  },
);

it('does not claim a negative result when the source note was shortened', async () => {
  // Save a check first, then reopen with an empty links page and a truncated source note.
  const seeded = openReview({ more: false, edges: [citation] });
  await screen.findByText(/Set out 80 chairs/);
  await seeded.user.click(
    screen.getByRole('button', { name: 'Mark inspected: seats.md, line 111111111111' }),
  );
  seeded.unmount();

  openReview({ more: false, edges: [] }, path, { ...read, truncated: true });
  await screen.findByText(/The source note was shortened/);
  expect(screen.getByText(/Matching links could not be confirmed/)).toBeInTheDocument();
  expect(screen.getByText(/coverage is unconfirmed/)).toBeInTheDocument();
  expect(screen.queryByText(/No matching links/)).toBeNull();
  expect(screen.queryByText(/does not match any current visible dependent/)).toBeNull();
});

it('keeps keyboard focus on an inspection button when pagination moves its row from Indirect to Direct', async () => {
  const { pending, finish } = delayedPage();
  const { user } = openReview(replies({ ...first, edges: [citation, mention] }, pending));
  await screen.findByText('Indirect (1)');

  await user.click(await more());
  const ticketsToggle = screen.getByRole('button', {
    name: 'Mark inspected: tickets.md, line 222222222222',
  });
  ticketsToggle.focus();
  expect(ticketsToggle).toHaveFocus();

  await act(async () => {
    finish({ more: false, edges: [{ ...mention, to: old, name: 'depends_on' }] });
    await pending;
  });

  await screen.findByText('Direct (2)');
  expect(
    screen.getByRole('button', { name: 'Mark inspected: tickets.md, line 222222222222' }),
  ).toHaveFocus();
});

it('does not silently redirect a focused path link when pagination replaces an intermediate hop', async () => {
  const other = noteLoc(8, '444444444444', vault, 'other.md');
  const { pending, finish } = delayedPage();
  const { user } = openReview(replies({ ...first, edges: [citation, mention] }, pending));
  await screen.findByText('Indirect (1)');

  await user.click(await more());
  const indirect = screen.getByText('Indirect (1)').parentElement;
  expect(indirect).not.toBeNull();
  const seatsLink = within(indirect as HTMLElement).getByRole('link', { name: 'seats.md' });
  seatsLink.focus();
  expect(seatsLink).toHaveFocus();

  // Page 2 supplies an equally short preferred citation path through other.md instead of seats.md.
  await act(async () => {
    finish({
      more: false,
      edges: [
        { ...citation, from: other, to: capacity },
        { ...mention, name: 'src', from: tickets, to: { ...capacity, note: other.note } },
      ],
    });
    await pending;
  });

  await screen.findByText('Direct (2)');
  expect(screen.getByText(/Sell one ticket/).parentElement).toHaveTextContent(
    'tickets.md cites other.md cites capacity.md',
  );
  expect(document.activeElement).not.toHaveAttribute(
    'href',
    '/inspect?vault=org&note=other.md&line=444444444444',
  );
  expect(
    screen.getByRole('button', { name: 'Mark inspected: tickets.md, line 222222222222' }),
  ).toHaveFocus();
});
