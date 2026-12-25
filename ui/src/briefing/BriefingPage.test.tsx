// The briefing as a person uses it, over what a real server answered for the Harbor root
// (testing.ts). The four questions of eval/briefing/README.md are the first four tests.

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useEffect, type ReactElement } from 'react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, type ApiClient } from '../api/client';
import type { Graph, GraphNote, ReadResult, Session } from '../api/generated';
import { SessionContext } from '../app/session-context';
import { KeyboardContext } from '../keyboard/context';
import type { DiscoveryProps } from '../recap/morning';
import BriefingPage from './BriefingPage';
import { BUDGET } from './load';
import { STORAGE_KEY, resetMemory, seenKey, type Memory } from './memory';
import { scopeKey } from './scope';
import {
  HARBOR,
  LAST_VISIT,
  LINE,
  PROJECT,
  DESK,
  REFUNDS,
  SHIPPING,
  TODAY,
  VAULT,
  harborClient,
  harborRead,
} from './testing';

const ALICE = 'person:alice';
const HERE = '/briefing?vault=team%2Fharbor&folder=decisions';
const LATE = 'The Harbor refund limit is 80 euros; replaces [[Harbor refunds#^0ca6a6b41913]]';
/** As a control names it: the link by its title. */
const LATE_SAID = 'The Harbor refund limit is 80 euros; replaces Harbor refunds';
const SATURDAYS = 'Harbor ships on Saturdays too';
const QUAY = 'Harbor parcels leave from the Quay warehouse';

function At() {
  const location = useLocation();
  return <p data-testid="at">{`${location.pathname}${location.search}`}</p>;
}

function open(
  path: string = HERE,
  {
    session = HARBOR.session,
    api = harborClient({ session }),
    page = <BriefingPage />,
  }: { api?: ApiClient; session?: Session; page?: ReactElement } = {},
) {
  return render(
    <SessionContext.Provider
      value={{
        state: { status: 'ready', session },
        api,
        signIn: () => undefined,
        signOut: () => undefined,
        retry: () => undefined,
      }}
    >
      <KeyboardContext.Provider
        value={{
          characterKeys: true,
          setCharacterKeys: () => undefined,
          overlayOpen: false,
          openKeyboardMap: () => undefined,
        }}
      >
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route path="/briefing" element={page} />
            <Route path="*" element={<At />} />
          </Routes>
        </MemoryRouter>
      </KeyboardContext.Provider>
    </SessionContext.Provider>,
  );
}

/** What the browser keeps for Alice, as the page would have stored it. */
function remember(memory: Partial<Memory>) {
  window.localStorage.setItem(
    STORAGE_KEY,
    JSON.stringify({
      v: 1,
      callers: { [ALICE]: { last: null, visits: {}, unfinished: {}, vaults: {}, ...memory } },
    }),
  );
  resetMemory();
}

function kept(): Memory | undefined {
  const stored = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? 'null') as {
    callers: Record<string, Memory>;
  } | null;
  return stored?.callers[ALICE];
}

/** Alice was last here on 9 March. */
function returning(more: Partial<Memory> = {}) {
  remember({
    visits: { [scopeKey(PROJECT)]: { day: LAST_VISIT, previous: null, since: null } },
    ...more,
  });
}

/** The visit as `returning` left it: no briefing has moved it on. */
const UNMOVED = { day: LAST_VISIT, previous: null, since: null };

const group = (name: string) => screen.findByRole('list', { name });
const cardOf = (words: string) => {
  const card = screen
    .getAllByRole('article')
    .find((article) => within(article).getByRole('heading', { level: 3 }).textContent === words);
  if (!card) throw new Error(`no item “${words}”`);
  return card;
};
const headings = (list: HTMLElement) =>
  within(list)
    .getAllByRole('heading', { level: 3 })
    .map((h) => h.textContent);

beforeEach(() => {
  // 11 March 2026, in the morning, where the reader is.
  vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 2, 11, 9, 0) });
  resetMemory();
});

afterEach(() => {
  vi.useRealTimers();
  resetMemory();
});

describe('what needs my attention since my last visit (eval/briefing)', () => {
  it('briefing-1: lists what changed since the last visit, and what still waits', async () => {
    returning();
    const api = harborClient();
    open(HERE, { api });
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
    expect(screen.getByRole('heading', { name: 'Briefing', level: 1 })).toBeInTheDocument();
    expect(
      screen.getByText(
        'From 2026-03-09, the day of your last visit, to today, 2026-03-11. That day is included, because write time is known only to the day.',
      ),
    ).toBeInTheDocument();
    expect(headings(await group('Unreviewed inferences'))).toEqual([
      'Saturday parcels need a second driver',
    ]);
    expect(headings(await group('Open questions'))).toEqual([
      'Who signs a refund above the limit while Alice is away?',
      'The courier contract names Finch, not Swift [[Harbor refunds#^f746d9d115f5]]',
    ]);
    expect(headings(await group('Stale evidence'))).toEqual([
      'Harbor prints its labels from the price list',
    ]);
    // The project is the folder: the desk's new decision and Scout's hunch about it, and
    // Alice's own hunch in her personal vault, are not in it.
    expect(screen.queryByText('The Harbor desk opens at eight')).not.toBeInTheDocument();
    expect(screen.queryByText('The desk is busiest on Mondays')).not.toBeInTheDocument();
    expect(screen.queryByText(/second Harbor desk/)).not.toBeInTheDocument();
    // Read-only, and without a search. Activity is for the recap above the project.
    expect(new Set(api.calls.map((c) => c.route))).toEqual(
      new Set(['activity', 'graph', 'read', 'review']),
    );
  });

  it('briefing-2: keeps the day a line was written down apart from the days it applies', async () => {
    returning();
    open();
    await group('Changes');
    // An observation added late: written down yesterday, in force since February.
    const late = within(cardOf(LATE));
    expect(late.getByText('Added late')).toBeInTheDocument();
    expect(
      late.getByText(
        'Added late: it has applied since 2026-02-16, and was written down on 2026-03-10. It is not a change that starts now.',
      ),
    ).toBeInTheDocument();
    expect(late.getByText('Written down').nextElementSibling).toHaveTextContent('2026-03-10');
    expect(late.getByText('Applies').nextElementSibling).toHaveTextContent('from 2026-02-16');
    expect(late.getByText('Said or observed').nextElementSibling).toHaveTextContent('2026-02-13');
    expect(late.getByText('The Harbor refund limit is 50 euros')).toBeInTheDocument();
    expect(late.getByText('(applied from 2026-02-02 until 2026-02-16)')).toBeInTheDocument();
    // A change effective today: written down a week ago.
    const today = within(cardOf(SATURDAYS));
    expect(today.getByText('Now in effect')).toBeInTheDocument();
    expect(
      today.getByText('In effect from today. It was written down earlier, on 2026-03-02.'),
    ).toBeInTheDocument();
    expect(today.getByText('Written down').nextElementSibling).toHaveTextContent('2026-03-02');
    expect(today.getByText('Applies').nextElementSibling).toHaveTextContent('from 2026-03-11');
    // Written down yesterday, and not in force yet.
    const later = within(cardOf(QUAY));
    expect(later.getByText('Starts later')).toBeInTheDocument();
    expect(later.getByText('Applies').nextElementSibling).toHaveTextContent('from 2026-04-01');
    // A line with no stamp is neither new nor old: it is counted, and its date stays unknown.
    const unplaced = screen.getByText('1 decision line cannot be placed in time');
    const details = unplaced.closest('details');
    if (!details) throw new Error('no details');
    expect(within(details).getByText('The Harbor courier is Swift')).toBeInTheDocument();
    expect(within(details).getByText('no stamp')).toBeInTheDocument();
  });

  it('lists a decision that a line outside the project replaced, with the way to that line', async () => {
    returning();
    const LABELS = 'Harbor prints its labels from the price list';
    const shipping = harborRead(SHIPPING);
    // Yesterday a note of the `ops` folder replaced the labels decision.
    const replaced: ReadResult = {
      ...shipping,
      lines: (shipping.lines ?? []).map((line) =>
        line.loc.line_id !== LINE.missingSource
          ? line
          : {
              ...line,
              valid: { from: line.valid?.from ?? '2026-02-02', to: '2026-03-10' },
              superseded_by: [
                {
                  vault: VAULT,
                  note: 'ops/labels.md',
                  checksum: 'sha256:0',
                  line_id: 'eeeeeeeeeeee',
                },
              ],
            },
      ),
    };
    const api = harborClient({
      override: ({ route, args }) =>
        route === 'read' && (args as { note: string }).note === SHIPPING ? replaced : undefined,
    });
    open(HERE, { api });
    // The 10th is the latest day of three of them in the window: they follow their notes.
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, LABELS, QUAY]);
    const card = within(cardOf(LABELS));
    expect(card.getByText('Replaced')).toBeInTheDocument();
    expect(
      card.getByText(
        /^It stopped applying on 2026-03-10, and a line replaces it\. That line is not among/,
      ),
    ).toBeInTheDocument();
    expect(card.getByRole('link', { name: 'A line of ops/labels.md' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=ops%2Flabels.md&line=eeeeeeeeeeee',
    );
  });

  it('words a line that a later line will replace as still applying, and one replaced as struck out', async () => {
    returning();
    const DESK_OPENS = 'The Harbor desk opens at eight';
    const desk = harborRead(DESK);
    // The desk's hour, in effect since the 10th, is replaced by the Quay line from 1 April.
    const pending: ReadResult = {
      ...desk,
      lines: (desk.lines ?? []).map((line) =>
        line.loc.line_id !== LINE.desk
          ? line
          : {
              ...line,
              valid: { from: '2026-03-10', to: '2026-04-01' },
              superseded_by: [
                { vault: VAULT, note: SHIPPING, checksum: 'sha256:0', line_id: LINE.scheduled },
              ],
            },
      ),
    };
    const api = harborClient({
      override: ({ route, args }) =>
        route === 'read' && (args as { note: string }).note === DESK ? pending : undefined,
    });
    open('/briefing?vault=team%2Fharbor', { api });
    await group('Changes');
    // It keeps its own card, with the way to the line that will replace it.
    const own = within(cardOf(DESK_OPENS));
    expect(own.getByText('New')).toBeInTheDocument();
    expect(own.getByRole('link', { name: `A line of ${SHIPPING}` })).toBeInTheDocument();
    // And the Quay card names it, not struck out, in the present tense.
    const quay = cardOf(QUAY);
    const will = within(quay).getByText(/^Will replace/);
    expect(will).toHaveTextContent('(applies from 2026-03-10 until 2026-04-01)');
    expect(within(will).getByText(DESK_OPENS).closest('.line-through')).toBeNull();
    // The late correction replaced the 50 euro line in February: struck out, past tense.
    const was = within(cardOf(LATE)).getByText(/^Replaces/);
    expect(was).toHaveTextContent('(applied from 2026-02-02 until 2026-02-16)');
    expect(
      within(was).getByText('The Harbor refund limit is 50 euros').closest('.line-through'),
    ).not.toBeNull();
  });

  it('remembers a line opened from those it cannot place', async () => {
    returning();
    const user = userEvent.setup();
    open();
    await group('Changes');
    const summary = screen.getByText('1 decision line cannot be placed in time');
    await user.click(summary);
    const details = summary.closest('details');
    if (!details) throw new Error('no details');
    await user.click(within(details).getByRole('link', { name: 'The Harbor courier is Swift' }));
    expect(kept()?.vaults[VAULT]?.opened).toEqual({
      note: REFUNDS,
      line: LINE.unstamped,
      group: 'change',
    });
    // Back on the briefing, the box names the line: it is still on the page, in that list.
    cleanup();
    resetMemory();
    open();
    const left = within(await screen.findByRole('region', { name: 'Where you left off' }));
    expect(left.getByRole('paragraph')).toHaveTextContent('The Harbor courier is Swift');
    expect(left.queryByText(/not in this briefing any more/)).not.toBeInTheDocument();
  });

  it('briefing-3: says so when it could not read everything, and does not move the visit on', async () => {
    returning();
    const refused = new ApiError(500, 'internal', 'the note could not be opened');
    const api = harborClient({
      override: ({ route, args }) =>
        route === 'read' && (args as { note: string }).note === SHIPPING ? refused : undefined,
    });
    open(HERE, { api });
    const coverage = within(await screen.findByRole('region', { name: 'Coverage' }));
    expect(coverage.getByRole('status')).toHaveAttribute('data-coverage', 'incomplete');
    expect(coverage.getByText('Incomplete.')).toBeInTheDocument();
    expect(coverage.getByText(/1 of 2 listed notes were read to the end\./)).toBeInTheDocument();
    expect(
      coverage.getByText(
        '“Harbor shipping” could not be read to its end: the note could not be opened',
      ),
    ).toBeInTheDocument();
    // The one change that was read is listed as one of more, not as all there is.
    const changes = within(screen.getByRole('region', { name: /^Changes/ }));
    expect(changes.getByRole('heading', { level: 2 })).toHaveTextContent('Changes 1 or more');
    expect(changes.getByText(/This group may be incomplete/)).toBeInTheDocument();
    // An empty group is not called empty.
    const questions = within(screen.getByRole('region', { name: /^Open questions/ }));
    expect(questions.getByText('None found in what was read.')).toBeInTheDocument();
    expect(
      questions.queryByText('No open question or dispute in this project.'),
    ).not.toBeInTheDocument();
    // The review queue was read whole, so that group is not marked.
    const inferences = within(screen.getByRole('region', { name: /^Unreviewed inferences/ }));
    expect(inferences.queryByText(/may be incomplete/)).not.toBeInTheDocument();
    // The next visit starts from the same day again.
    expect(kept()?.visits[scopeKey(PROJECT)]).toEqual(UNMOVED);
    await waitFor(() => {
      expect(kept()?.unfinished).toEqual({ [scopeKey(PROJECT)]: LAST_VISIT });
    });
  });

  it('briefing-4: review one item, open its evidence, and come back to it without a search', async () => {
    returning();
    const user = userEvent.setup();
    const api = harborClient();
    const first = open(HERE, { api });
    await group('Changes');
    // Review one item.
    await user.click(within(cardOf(LATE)).getByRole('button', { name: `Mark seen: ${LATE_SAID}` }));
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, QUAY]);
    expect(headings(screen.getByRole('list', { name: 'Changes, seen' }))).toEqual([LATE]);
    // Open its evidence: the Inspector, on that line of that note.
    const evidence = within(cardOf(LATE)).getByRole('link', {
      name: `Open evidence: ${LATE_SAID}`,
    });
    expect(evidence).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=decisions%2Fharbor-refunds.md&line=c850201323f6',
    );
    await user.click(evidence);
    expect(screen.getByTestId('at')).toHaveTextContent(
      '/inspect?vault=team%2Fharbor&note=decisions%2Fharbor-refunds.md&line=c850201323f6',
    );
    first.unmount();

    // Later, with nothing in the address: the briefing opens on the same project, shows
    // where the person left off, and what they had marked as seen is still marked.
    resetMemory();
    open('/briefing', { api });
    const left = within(await screen.findByRole('region', { name: 'Where you left off' }));
    expect(left.getByRole('paragraph')).toHaveTextContent(LATE);
    expect(left.getByRole('link', { name: 'Back to its evidence' })).toHaveAttribute(
      'href',
      '/inspect?vault=team%2Fharbor&note=decisions%2Fharbor-refunds.md&line=c850201323f6',
    );
    expect(left.getByRole('link', { name: 'Back to it on the Atlas' })).toHaveAttribute(
      'href',
      '/atlas?vault=team%2Fharbor&folder=decisions&note=decisions%2Fharbor-refunds.md&line=c850201323f6',
    );
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, QUAY]);
    expect(api.calls.some((c) => c.route === 'search')).toBe(false);
  });
});

describe('the window', () => {
  it('starts where an unfinished briefing did, however long ago, until one is read whole', async () => {
    // Tuesday the 10th, in a browser that remembers nothing: one note cannot be read.
    vi.setSystemTime(new Date(2026, 2, 10, 9, 0));
    let down = true;
    const api = harborClient({
      override: ({ route, args }) =>
        down && route === 'read' && (args as { note: string }).note === SHIPPING
          ? new ApiError(500, 'internal', 'the note could not be opened')
          : undefined,
    });
    const tuesday = open(HERE, { api });
    await screen.findByText('Incomplete.');
    expect(
      screen.getByText(/^From yesterday, 2026-03-09, to today, 2026-03-10\./),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(kept()?.unfinished).toEqual({ [scopeKey(PROJECT)]: '2026-03-09' });
    });
    expect(kept()?.visits).toEqual({});
    tuesday.unmount();

    // Friday the 13th. Falling back to yesterday would start on the 12th and pass over
    // the correction written down on the 10th.
    vi.setSystemTime(new Date(2026, 2, 13, 9, 0));
    resetMemory();
    down = false;
    open(HERE, { api });
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
    expect(
      screen.getByText(
        'From 2026-03-09 to today, 2026-03-13. An earlier briefing of this project could not be read whole, so this one starts where that one did.',
      ),
    ).toBeInTheDocument();
    // Read whole now: the visit moves on, and nothing is unfinished.
    await waitFor(() => {
      expect(kept()?.visits[scopeKey(PROJECT)]).toEqual({
        day: '2026-03-13',
        previous: null,
        since: '2026-03-09',
      });
    });
    expect(kept()?.unfinished).toEqual({});
    // The window on the page stays as it was.
    expect(screen.getByText(/^From 2026-03-09 to today, 2026-03-13\./)).toBeInTheDocument();
  });

  it('keeps the start of the window when the project could not be read at all', async () => {
    const api = harborClient({
      override: ({ route }) =>
        route === 'graph'
          ? new ApiError(409, 'not_indexed', 'the index is not built yet')
          : undefined,
    });
    open(HERE, { api });
    expect(await screen.findByRole('alert')).toHaveTextContent('the index is not built yet');
    await waitFor(() => {
      expect(kept()?.unfinished).toEqual({ [scopeKey(PROJECT)]: '2026-03-10' });
    });
    expect(kept()?.visits).toEqual({});
  });

  it('starts a day before the last visit on a hosted server, whose day may be behind', async () => {
    returning();
    const session: Session = { ...HARBOR.session, mode: 'hosted' };
    open(HERE, { session });
    await group('Changes');
    expect(
      screen.getByText(
        'From 2026-03-08, the day before your last visit on 2026-03-09, to today, 2026-03-11. The server’s day may be behind this browser’s, and write time is known only to the day.',
      ),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(kept()?.visits[scopeKey(PROJECT)]).toEqual({
        day: TODAY,
        previous: LAST_VISIT,
        since: '2026-03-08',
      });
    });
    // Recorded, and still the same window.
    expect(
      screen.getByText(/^From 2026-03-08, the day before your last visit/),
    ).toBeInTheDocument();
  });

  it('moves the visit on once the briefing was read whole', async () => {
    returning();
    open();
    const coverage = within(await screen.findByRole('region', { name: 'Coverage' }));
    expect(coverage.getByRole('status')).toHaveAttribute('data-coverage', 'complete');
    expect(coverage.getByText('Complete for what the server can tell.')).toBeInTheDocument();
    await waitFor(() => {
      expect(kept()?.visits[scopeKey(PROJECT)]).toEqual({
        day: TODAY,
        previous: LAST_VISIT,
        since: LAST_VISIT,
      });
    });
    // The window stays as it was for the rest of the day.
    expect(screen.getByText(/^From 2026-03-09, the day of your last visit/)).toBeInTheDocument();
  });

  it('starts from yesterday when the browser remembers no visit', async () => {
    open();
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
    expect(
      screen.getByText(
        'From yesterday, 2026-03-10, to today, 2026-03-11. This browser remembers no earlier visit to this project.',
      ),
    ).toBeInTheDocument();
    // The dispute was written down on the 9th: it is still open, whatever the window.
    expect(headings(await group('Open questions'))).toHaveLength(2);
  });

  it('takes a day from the address, and leaves the visit as it was', async () => {
    returning();
    open(`${HERE}&since=2026-02-01`);
    expect(headings(await group('Changes'))).toEqual([
      SATURDAYS,
      LATE,
      QUAY,
      'Harbor prints its labels from the price list',
      'The Harbor box supplier is Oak and Sons',
      'The Harbor courier is Swift',
    ]);
    expect(
      screen.getByText('From 2026-02-01, the day in the address, to today, 2026-03-11.'),
    ).toBeInTheDocument();
    // The courier started to apply in this window; its write date stays unknown.
    expect(
      within(cardOf('The Harbor courier is Swift')).getByText(
        'In effect since 2026-02-02. Nothing says when it was written down.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/decision lines? cannot be placed in time/)).not.toBeInTheDocument();
    // In so long a window the 80 euro line is no late addition: it also started in it.
    expect(within(cardOf(LATE)).getByText('New')).toBeInTheDocument();
    // The supplier has a write date and no effective date.
    expect(
      within(cardOf('The Harbor box supplier is Oak and Sons')).getByText(
        'It was written down on 2026-02-05. No date says when it applies.',
      ),
    ).toBeInTheDocument();
    expect(kept()?.visits[scopeKey(PROJECT)]).toEqual(UNMOVED);
  });

  it('says when the day in the address is none', async () => {
    returning();
    open(`${HERE}&since=2026-03-99`);
    await group('Changes');
    expect(screen.getByText(/“2026-03-99” is not a day up to today/)).toBeInTheDocument();
    expect(screen.getByText(/From 2026-03-09, the day of your last visit/)).toBeInTheDocument();
  });

  it('changes the window from the date field, in the address', async () => {
    returning();
    const user = userEvent.setup();
    open();
    await group('Changes');
    const since = screen.getByLabelText('Since');
    expect(since).toHaveValue('2026-03-09');
    fireEvent.change(since, { target: { value: '2026-03-11' } });
    expect(headings(await group('Changes'))).toEqual([SATURDAYS]);
    expect(screen.getByText(/the day in the address/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Since my last visit' }));
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
  });
});

describe('the project', () => {
  it('asks which project when several vaults can be read and none was shown before', async () => {
    const api = harborClient();
    open('/briefing', { api });
    expect(await screen.findByRole('heading', { name: 'Choose a project' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'team/harbor' })).toHaveAttribute(
      'href',
      '/briefing?vault=team%2Fharbor',
    );
    // The recap is of the whole memory, so it needs no project. No project was read.
    expect(await screen.findByText(/^The 24 hours up to /)).toBeInTheDocument();
    expect(new Set(api.calls.map((c) => c.route))).toEqual(new Set(['activity', 'graph']));
  });

  it('opens the only vault of a person who reads one', async () => {
    const session: Session = { ...HARBOR.session, vaults: { read: [VAULT], write: [] } };
    open('/briefing', { session });
    expect(await screen.findByText('The Harbor desk opens at eight')).toBeInTheDocument();
    expect(screen.getByLabelText('Vault')).toHaveValue(VAULT);
    expect(screen.getByLabelText('Folder')).toHaveValue('');
  });

  it('does not ask the server about a vault outside reach', async () => {
    const api = harborClient();
    open('/briefing?vault=team%2Fsecret', { api });
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'That is not in a vault you can read.',
    );
    expect(screen.queryByText('team/secret')).not.toBeInTheDocument();
    await screen.findByText(/^The 24 hours up to /);
    expect(JSON.stringify(api.calls)).not.toContain('team/secret');
  });

  it('says that a project holds no note, instead of calling an empty briefing complete', async () => {
    const [page] = HARBOR.vaults[VAULT] ?? [];
    if (!page) throw new Error('no captured graph');
    const none: Graph = {
      ...page,
      vaults: page.vaults.map((v) => ({ ...v, notes: 0, folders: [] })),
      edges: [],
    };
    const api = harborClient({
      override: ({ route }) => (route === 'graph' ? none : undefined),
    });
    open('/briefing?vault=team%2Fharbor&folder=decisons', { api });
    const coverage = within(await screen.findByRole('region', { name: 'Coverage' }));
    expect(coverage.getByText('Nothing to read.')).toBeInTheDocument();
    expect(coverage.queryByText(/Complete for what/)).not.toBeInTheDocument();
    // The folder in the address is offered in the form, so it can be seen and changed.
    expect(screen.getByLabelText('Folder')).toHaveValue('decisons');
  });

  it('narrows to a folder and widens to the vault from the form', async () => {
    returning();
    const user = userEvent.setup();
    open('/briefing?vault=team%2Fharbor');
    expect(await screen.findByText('The Harbor desk opens at eight')).toBeInTheDocument();
    const folder = screen.getByLabelText('Folder');
    expect(
      within(folder)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Every folder', 'decisions (2)', 'ops (1)']);
    await user.selectOptions(folder, 'ops');
    await waitFor(() => {
      expect(screen.queryByText(SATURDAYS)).not.toBeInTheDocument();
    });
    expect(screen.getByText('The Harbor desk opens at eight')).toBeInTheDocument();
    expect(headings(await group('Unreviewed inferences'))).toEqual([
      'The desk is busiest on Mondays',
    ]);
  });

  it('leads straight to the Atlas, on the project and on each item', async () => {
    returning();
    open();
    await group('Changes');
    expect(screen.getByRole('link', { name: 'Open this project on the Atlas' })).toHaveAttribute(
      'href',
      '/atlas?vault=team%2Fharbor&folder=decisions',
    );
    expect(
      within(cardOf(SATURDAYS)).getByRole('link', { name: `Show on Atlas: ${SATURDAYS}` }),
    ).toHaveAttribute(
      'href',
      '/atlas?vault=team%2Fharbor&folder=decisions&note=decisions%2Fharbor-shipping.md&line=89df43cd94f4',
    );
    // What waits in the Review queue leads there too.
    expect(
      within(cardOf('Saturday parcels need a second driver')).getByRole('link', {
        name: 'Open in Review: Saturday parcels need a second driver',
      }),
    ).toHaveAttribute('href', '/review?kind=inference');
  });
});

describe('pins, and what the browser keeps', () => {
  it('pins a line, keeps it across visits, and unpins it', async () => {
    returning();
    const user = userEvent.setup();
    const first = open();
    await group('Changes');
    await user.click(within(cardOf(QUAY)).getByRole('button', { name: `Pin: ${QUAY}` }));
    expect(headings(await group('Pinned'))).toEqual([QUAY]);
    expect(kept()?.vaults[VAULT]?.pins).toEqual([{ note: SHIPPING, line: LINE.scheduled }]);
    first.unmount();
    resetMemory();
    open();
    const pinned = await group('Pinned');
    expect(headings(pinned)).toEqual([QUAY]);
    await user.click(within(pinned).getByRole('button', { name: `Unpin: ${QUAY}` }));
    await waitFor(() => {
      expect(screen.queryByRole('list', { name: 'Pinned' })).not.toBeInTheDocument();
    });
  });

  it('shows a pinned line as its group does, and one in no group by itself', async () => {
    const user = userEvent.setup();
    const QUESTION = 'Who signs a refund above the limit while Alice is away?';
    const SUPPLIER = 'The Harbor box supplier is Oak and Sons';
    returning({
      vaults: {
        [VAULT]: {
          pins: [
            { note: SHIPPING, line: LINE.question },
            { note: REFUNDS, line: LINE.late },
            { note: SHIPPING, line: LINE.inference },
            { note: REFUNDS, line: LINE.undated },
          ],
          seen: [],
          opened: null,
        },
      },
    });
    open();
    const pinned = await group('Pinned');
    const card = (words: string) => {
      const found = within(pinned)
        .getAllByRole('article')
        .find((a) => within(a).getByRole('heading', { level: 3 }).textContent === words);
      if (!found) throw new Error(`no pin “${words}”`);
      return within(found);
    };
    // A question is not badged as a change, and a late correction keeps saying so.
    expect(card(QUESTION).getByText('Open')).toBeInTheDocument();
    expect(card(QUESTION).queryByText('Change')).not.toBeInTheDocument();
    expect(card(LATE).getByText('Added late')).toBeInTheDocument();
    expect(
      card(LATE).getByText(/^Added late: it has applied since 2026-02-16/),
    ).toBeInTheDocument();
    // A pinned inference still leads to the Review queue.
    expect(
      card('Saturday parcels need a second driver').getByRole('link', {
        name: /^Open in Review: /,
      }),
    ).toHaveAttribute('href', '/review?kind=inference');
    // The supplier is old and in no group: its pin is the line, with no group's badge.
    expect(card(SUPPLIER).getByText('Pinned')).toBeInTheDocument();
    expect(card(SUPPLIER).queryByText('Change')).not.toBeInTheDocument();
    // Opened from its pin, it is where the person left off, and the page still finds it.
    await user.click(card(SUPPLIER).getByRole('link', { name: `Show on Atlas: ${SUPPLIER}` }));
    expect(kept()?.vaults[VAULT]?.opened).toMatchObject({ note: REFUNDS, line: LINE.undated });
  });

  it('finds where the person left off among the pins', async () => {
    returning({
      vaults: {
        [VAULT]: {
          pins: [{ note: REFUNDS, line: LINE.undated }],
          seen: [],
          opened: { note: REFUNDS, line: LINE.undated, group: 'change' },
        },
      },
    });
    open();
    const left = within(await screen.findByRole('region', { name: 'Where you left off' }));
    expect(left.getByRole('paragraph')).toHaveTextContent(
      'The Harbor box supplier is Oak and Sons',
    );
    expect(left.queryByText(/not in this briefing any more/)).not.toBeInTheDocument();
  });

  it('says what became of a pin whose line or note is gone, and lets it go', async () => {
    const user = userEvent.setup();
    returning({
      vaults: {
        [VAULT]: {
          pins: [
            { note: REFUNDS, line: '000000000000' },
            { note: 'decisions/removed.md', line: 'aaaaaaaaaaaa' },
            { note: 'ops/harbor-desk.md', line: LINE.desk },
          ],
          seen: [],
          opened: null,
        },
      },
    });
    open();
    const pinned = within(await group('Pinned'));
    expect(
      pinned.getByText(
        'A pinned line of “Harbor refunds” is no longer in the note. A line’s id changes when its words change.',
      ),
    ).toBeInTheDocument();
    expect(
      pinned.getByText(
        'A pinned line of decisions/removed.md: that note is no longer in this project.',
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/1 more pin is in other folders of this vault/)).toBeInTheDocument();
    await user.click(pinned.getByRole('button', { name: 'Unpin: a line of decisions/removed.md' }));
    expect(kept()?.vaults[VAULT]?.pins).toHaveLength(2);
  });

  it('stores references only, and forgets them when asked', async () => {
    returning();
    const user = userEvent.setup();
    open();
    await group('Changes');
    await user.click(within(cardOf(LATE)).getByRole('button', { name: `Mark seen: ${LATE_SAID}` }));
    await user.click(within(cardOf(QUAY)).getByRole('button', { name: `Pin: ${QUAY}` }));
    const stored = window.localStorage.getItem(STORAGE_KEY) ?? '';
    expect(kept()?.vaults[VAULT]?.seen).toEqual([
      seenKey('change:current', { note: REFUNDS, line: LINE.late }),
    ]);
    // No words of a note, no title, and no token.
    expect(stored).not.toMatch(/euros|Quay|Harbor refunds|Harbor shipping/);
    expect(Object.keys(window.localStorage)).toEqual([STORAGE_KEY]);
    await user.click(screen.getByText('Kept in this browser'));
    expect(
      screen.getByText(/1 pin and 1 seen mark for this vault.*for person:alice/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Forget what this browser keeps' }));
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
    expect(screen.getByText(/^From yesterday, 2026-03-10/)).toBeInTheDocument();
  });

  it('stays on the project after Forget, when only the browser said which it was', async () => {
    returning({ last: { ...PROJECT } });
    const user = userEvent.setup();
    open('/briefing');
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
    await user.click(screen.getByText('Kept in this browser'));
    await user.click(screen.getByRole('button', { name: 'Forget what this browser keeps' }));
    expect(window.localStorage.getItem(STORAGE_KEY)).toBeNull();
    // Not the chooser: the address now names the project.
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
    expect(screen.queryByRole('heading', { name: 'Choose a project' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Folder')).toHaveValue('decisions');
  });

  it('shows another person nothing of what the first one kept', async () => {
    returning({
      last: { ...PROJECT },
      vaults: {
        [VAULT]: { pins: [{ note: REFUNDS, line: LINE.late }], seen: [], opened: null },
      },
    });
    const session: Session = {
      ...HARBOR.session,
      caller: { actor: 'person:bob', chain: ['person:bob'], identity_trust: 'credential' },
    };
    open(HERE, { session });
    await group('Changes');
    expect(screen.queryByRole('list', { name: 'Pinned' })).not.toBeInTheDocument();
    expect(screen.getByText(/^From yesterday/)).toBeInTheDocument();
  });
});

describe('reading', () => {
  it('shows the server’s refusal, and reads again when asked', async () => {
    returning();
    const user = userEvent.setup();
    let down = true;
    const api = harborClient({
      override: ({ route }) =>
        down && route === 'graph'
          ? new ApiError(409, 'not_indexed', 'the index is not built yet')
          : undefined,
    });
    open(HERE, { api });
    expect(await screen.findByRole('alert')).toHaveTextContent('the index is not built yet');
    expect(screen.queryByRole('region', { name: 'Coverage' })).not.toBeInTheDocument();
    // Nothing was read, so nothing is said about what changed, and the visit stays.
    expect(screen.queryByText(/No decision or replacement/)).not.toBeInTheDocument();
    expect(kept()?.visits[scopeKey(PROJECT)]).toEqual(UNMOVED);
    down = false;
    await user.click(screen.getByRole('button', { name: 'Try again' }));
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
  });

  it('keeps the earlier reading, marked as such, when reading again fails', async () => {
    const user = userEvent.setup();
    let down = false;
    const api = harborClient({
      override: ({ route, args }) =>
        down && route === 'graph'
          ? new ApiError(0, 'network', 'The Exograph server could not be reached.')
          : // One note is cut short, so the page offers to read again.
            route === 'read' && (args as { note: string }).note === REFUNDS
            ? { ...harborRead(REFUNDS), cut: true }
            : undefined,
    });
    open(HERE, { api });
    const coverage = within(await screen.findByRole('region', { name: 'Coverage' }));
    down = true;
    await user.click(coverage.getByRole('button', { name: 'Read again' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('could not be reached');
    expect(
      coverage.getByText('Reading the project again failed. What is shown is the earlier reading.'),
    ).toBeInTheDocument();
    expect(coverage.getByRole('status')).toHaveAttribute('data-coverage', 'incomplete');
    expect(headings(await group('Changes'))).toEqual([SATURDAYS, LATE, QUAY]);
  });

  it('reads a large project up to its budget, says so, and reads the rest when asked', async () => {
    returning();
    const user = userEvent.setup();
    const [page] = HARBOR.vaults[VAULT] ?? [];
    const model = page?.vaults[0]?.folders?.[0]?.notes[0];
    if (!page || !model) throw new Error('no captured graph');
    const extra: GraphNote[] = Array.from({ length: BUDGET.notes }, (_, i) => ({
      ...model,
      path: `decisions/z-${String(i).padStart(3, '0')}.md`,
      title: `Extra ${String(i)}`,
      categories: ['fact'],
    }));
    const big: Graph = {
      ...page,
      vaults: page.vaults.map((v) => ({
        ...v,
        notes: 2 + extra.length,
        folders: (v.folders ?? [])
          .filter((f) => f.path === 'decisions')
          .map((f) => ({ ...f, notes: [...f.notes, ...extra] })),
      })),
    };
    const empty = (note: string): ReadResult => ({
      loc: { vault: VAULT, note, checksum: `sha256:${'0'.repeat(64)}` },
      text: '',
      truncated: false,
      lines: [],
    });
    const api = harborClient({
      override: ({ route, args }) =>
        route === 'graph'
          ? big
          : route === 'read' && (args as { note: string }).note.includes('/z-')
            ? empty((args as { note: string }).note)
            : undefined,
    });
    open(HERE, { api });
    const coverage = within(await screen.findByRole('region', { name: 'Coverage' }));
    expect(coverage.getByText(/60 of 62 listed notes were read/)).toBeInTheDocument();
    expect(
      coverage.getByText(
        '2 notes were not read. None holds a decision, a replacement or a question, but a source missing from one would not show.',
      ),
    ).toBeInTheDocument();
    // Decisions were all read, so only the group that needs every note is marked.
    expect(
      within(screen.getByRole('region', { name: /^Changes/ })).queryByText(/may be incomplete/),
    ).not.toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: /^Stale evidence/ })).getByText(
        /may be incomplete/,
      ),
    ).toBeInTheDocument();
    // Every note with a decision was read, so Changes is whole and the visit moves on: a
    // project over the budget does not stay on its first window for ever.
    await waitFor(() => {
      expect(kept()?.visits[scopeKey(PROJECT)]?.day).toBe(TODAY);
    });
    expect(kept()?.unfinished).toEqual({});
    await user.click(coverage.getByRole('button', { name: 'Read every note' }));
    expect(await coverage.findByText('Complete for what the server can tell.')).toBeInTheDocument();
    expect(api.calls.filter((c) => c.route === 'read').length).toBe(60 + 62);
  });

  it('moves through the items with j and k', async () => {
    returning();
    const user = userEvent.setup();
    open();
    await group('Changes');
    await user.keyboard('j');
    expect(document.activeElement).toHaveAccessibleName(`Open evidence: ${SATURDAYS}`);
    await user.keyboard('j');
    expect(document.activeElement).toHaveAccessibleName(`Open evidence: ${LATE_SAID}`);
    await user.keyboard('k');
    expect(document.activeElement).toHaveAccessibleName(`Open evidence: ${SATURDAYS}`);
  });
});

describe('with the recap above the project', () => {
  /** The server's answer to who the caller is, which a test may change. */
  function changing(session: Session) {
    const api = harborClient();
    const now = { session };
    api.session = () => Promise.resolve(now.session);
    return { api, now };
  }

  it('keeps the project’s visit and the recap’s apart: opening the page marks no recap', async () => {
    open();
    await group('Changes');
    const mark = await screen.findByRole('button', { name: 'Mark as seen' });
    const recaps = () =>
      Object.keys(window.localStorage).filter((key) => key.startsWith('exograph.recap'));
    expect(kept()?.visits[scopeKey(PROJECT)]?.day).toBe(TODAY);
    expect(recaps()).toEqual([]);
    await userEvent.click(mark);
    expect(recaps()).toHaveLength(1);
    // One Forget takes away both.
    await userEvent.click(screen.getByText('Kept in this browser'));
    await userEvent.click(screen.getByRole('button', { name: 'Forget what this browser keeps' }));
    expect(recaps()).toEqual([]);
    expect(kept()).toBeUndefined();
  });

  it('takes a project off the page when its vault is taken away', async () => {
    const { api, now } = changing(HARBOR.session);
    open(HERE, { api });
    await group('Changes');
    const read = HARBOR.session.vaults.read.filter((vault) => vault !== VAULT);
    now.session = { ...HARBOR.session, vaults: { read, write: [] } };
    window.dispatchEvent(new Event('focus'));
    expect(await screen.findByText('That is not in a vault you can read.')).toBeInTheDocument();
    expect(screen.queryByText(LATE)).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: VAULT })).not.toBeInTheDocument();
  });

  it('tells the discovery card of the viewer, the project and the window, once it is asked for', async () => {
    const told: DiscoveryProps[] = [];
    function Card(props: DiscoveryProps) {
      useEffect(() => {
        told.push(props);
      });
      return <p>A discovery in {props.scope.folder}</p>;
    }
    returning();
    open(HERE, { page: <BriefingPage discovery={Card} /> });
    await group('Changes');
    await screen.findByRole('button', { name: 'Mark as seen' });
    expect(told).toEqual([]);
    await userEvent.click(screen.getByRole('button', { name: 'Rediscover something older' }));
    const card = screen.getByText('A discovery in decisions');
    const recap = screen.getByRole('region', { name: 'While you were away' });
    expect(recap.compareDocumentPosition(card)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    const last = told.at(-1);
    expect(last?.session.caller.actor).toBe(ALICE);
    expect(last?.scope).toEqual(PROJECT);
    expect(last?.loaded?.notes.length).toBeGreaterThan(0);
    expect(last?.window?.until).toBe(new Date(2026, 2, 11, 9, 0).getTime());
  });

  it('offers nothing older before a project is chosen', async () => {
    const Card = () => <p>A discovery</p>;
    open('/briefing?show=discover', { page: <BriefingPage discovery={Card} /> });
    await screen.findByRole('heading', { name: 'Choose a project' });
    expect(screen.queryByText('A discovery')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Look further back' })).not.toBeInTheDocument();
  });
});
