import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes, useLocation, useNavigate } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { LinksArgs, ReadArgs } from '../../api/generated';
import { SessionProvider } from '../../app/session';
import { useSession } from '../../app/session-context';
import { ALICE, fakeApi, signedIn } from '../../compose/testing';
import { publishMemoryChange, subscribeMemoryReadings } from '../../live/changes';
import { MOTION_KEY } from '../../theme/initial';
import { ThemeProvider } from '../../theme/theme';
import ActivityPage from '../ActivityPage';
import { FIRST_AGENT, SECOND_AGENT, IDS, LAUNCH, LOG, story, VAULT } from '../transfers/fixture';

const source = {
  by: FIRST_AGENT,
  id: IDS.rehearse,
  t: '2025-12-01T09:00:00Z',
  text: 'Rehearse the rollback with the engineer on call',
};
const receiver = {
  by: SECOND_AGENT,
  id: IDS.rehearsed,
  note: LOG,
  t: '2025-12-02T10:10:00Z',
  text: `Rehearsed the rollback [[Juniper launch#^${IDS.rehearse}]]`,
  points: [{ name: 'mentions', to: IDS.rehearse }],
  served: [LAUNCH],
};
const read = { by: SECOND_AGENT.actor, t: '2025-12-02T10:00:00.000Z', names: [IDS.rehearse] };
const session = { ...ALICE, vaults: { read: [VAULT, 'org'], write: [] } };

function Location() {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  return (
    <button
      onClick={() => {
        void navigate(-1);
      }}
    >
      Back from {pathname}
      {search}
    </button>
  );
}

function Ready() {
  return useSession().state.status === 'ready' ? <ActivityPage /> : null;
}

function show(
  data = story([source, receiver], [read, read]),
  path = '/activity?prov=stated',
  viewer = session,
  override?: (tool: string, args: unknown) => unknown,
  older?: string,
) {
  const api = fakeApi((route, args) => {
    const answer = override?.(route, args);
    if (answer !== undefined) return answer;
    switch (route) {
      case 'activity':
        return { writes: data.writes, more: false };
      case 'trace':
        return { events: data.calls, older };
      case 'links':
        return {
          more: false,
          edges: data.links?.filter(
            ({ from }) => 'note' in from && from.line_id === (args as LinksArgs).line_id,
          ),
        };
      case 'read':
        return data.reads?.find(({ loc }) => 'note' in loc && loc.note === (args as ReadArgs).note);
      default:
        throw new Error(route);
    }
  });
  api.session = () => Promise.resolve(viewer);
  render(
    signedIn(
      <ThemeProvider>
        <Routes>
          <Route
            path="/activity"
            element={
              <SessionProvider client={api}>
                <Ready />
              </SessionProvider>
            }
          />
          <Route path="*" element={<Location />} />
        </Routes>
      </ThemeProvider>,
      { api, path, session: viewer },
    ),
  );
  return { user: userEvent.setup(), api };
}

afterEach(() => {
  window.localStorage.removeItem(MOTION_KEY);
  vi.restoreAllMocks();
});

it('traces the Juniper next task through both records, keeping the view and filters on Back', async () => {
  window.localStorage.setItem(MOTION_KEY, 'reduce');
  const retry = { ...receiver, session: 'retry', id: IDS.endorsed, t: '2025-12-03T10:00:00Z' };
  const { user, api } = show(story([source, receiver, retry], [read, read]));
  await screen.findByRole('list', { name: 'Agent writes' });
  expect(api.calls.map(({ tool }) => tool)).toEqual(['activity']);
  screen.getByRole('link', { name: 'Knowledge reuse' }).focus();
  await user.keyboard('{Enter}');
  const list = await screen.findByRole('list', { name: 'Knowledge transfers' });
  expect(within(list).getAllByRole('listitem')).toHaveLength(2);
  expect(list).toHaveTextContent('Recorded once more, and counted once');
  expect(list).toHaveTextContent('Repeated reads counted once');
  expect(list).toHaveTextContent('This agent had been sent the line before');
  expect(list).toHaveTextContent(source.text);
  for (const title of ['Used by another agent', 'Memories recalled', 'Reused across sessions']) {
    expect(screen.getByRole('article', { name: title })).toHaveTextContent('1 of 1');
  }
  expect(screen.getByRole('article', { name: 'Contradictions resolved' })).toHaveTextContent(
    'None found so far',
  );
  for (const title of [
    'Claims independently reinforced',
    'New relationships verified',
    'Explanations avoided',
  ]) {
    expect(screen.getByRole('article', { name: title })).toHaveTextContent('Unavailable');
  }
  await user.selectOptions(screen.getByLabelText('Evidence type'), 'citation');
  expect(within(list).getAllByRole('listitem')).toHaveLength(1);
  const frame = vi.spyOn(window, 'requestAnimationFrame');
  screen.getByRole('button', { name: /Show handoff/ }).focus();
  await user.keyboard(' ');
  const evidence = await screen.findByRole('region', { name: 'Handoff evidence' });
  expect(evidence).toHaveTextContent('Cited use');
  expect(document.querySelector('[data-traveller]')).toBeInTheDocument();
  expect(frame).not.toHaveBeenCalled();
  await user.tab();
  expect(screen.getByRole('button', { name: /^Source/ })).toHaveFocus();
  for (const [role, line] of [
    ['Source', IDS.rehearse],
    ['Destination', IDS.rehearsed],
  ] as const) {
    screen.getByRole('button', { name: new RegExp('^' + role) }).focus();
    await user.keyboard('{Enter}');
    const back = screen.getByRole('button', { name: /Back from \/inspect/ });
    expect(back).toHaveTextContent('line=' + line);
    await user.click(back);
    await screen.findByRole('list', { name: 'Knowledge transfers' });
    expect(screen.getByLabelText('Evidence type')).toHaveValue('citation');
    await user.click(screen.getByRole('button', { name: /Show handoff/ }));
  }
  await user.click(screen.getByRole('link', { name: /^Destination in Atlas/ }));
  const back = screen.getByRole('button', { name: /Back from \/atlas/ });
  expect(back).toHaveTextContent(
    'vault=team%2Fjuniper&folder=work&note=work%2Flog.md&line=' + IDS.rehearsed,
  );
  await user.click(back);
  expect(await screen.findByLabelText('Evidence type')).toHaveValue('citation');
  await user.click(screen.getByRole('link', { name: 'Write log' }));
  expect(screen.getByLabelText('Provenance')).toHaveValue('stated');
});

const reuse = '/activity?view=reuse';

it('shows an unrelated later write as a gap and leaves a read without a destination', async () => {
  const unrelated = { ...receiver, points: [], text: 'The budget page has moved' };
  const { user } = show(story([source, unrelated], [read, read]), reuse);
  const list = await screen.findByRole('list', { name: 'Knowledge transfers' });
  expect(list).toHaveTextContent('A read alone cannot prove later use');
  expect(list).not.toHaveTextContent(unrelated.text);
  expect(screen.getByText(/Citations 0/)).toHaveTextContent('Linked actions 0 · Recorded reads 1');
  expect(screen.getByRole('article', { name: 'Used by another agent' })).toHaveTextContent(
    '0 of 1',
  );
  await user.click(screen.getByText('What the records can show'));
  expect(screen.getByText(/not counted as use/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: /Show handoff/ }));
  expect(screen.getByText('Recorded read')).toBeVisible();
  expect(screen.queryByRole('link', { name: /Destination/ })).toBeNull();
  expect(document.querySelector('[data-traveller]')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Return to original view' }));
  expect(screen.getByRole('button', { name: /Show handoff/ })).toHaveFocus();
});

it('shows a direct citation without a trace or a path, without claiming a read', async () => {
  show(story([source, { ...receiver, served: [] }]), reuse);
  const list = await screen.findByRole('list', { name: 'Knowledge transfers' });
  expect(list).toHaveTextContent('No earlier read of it by this agent is on record');
  expect(list).toHaveTextContent('Preview unavailable');
  expect(screen.queryByRole('button', { name: /Show handoff/ })).toBeNull();
  expect(screen.getByText(/Citations 1/)).toHaveTextContent('Recorded reads unknown');
  expect(screen.getByRole('article', { name: 'Memories recalled' })).toHaveTextContent(
    'Unavailable',
  );
  expect(screen.getByRole('article', { name: 'Used by another agent' })).toHaveTextContent(
    '1 of 1',
  );
  expect(screen.getByRole('link', { name: /^Source in Atlas/ })).toHaveAttribute(
    'href',
    '/atlas?vault=team%2Fjuniper&folder=decisions&note=decisions%2Fjuniper-launch.md&line=' +
      IDS.rehearse,
  );
});

it('withdraws the animation, addresses and metrics if access changes on refresh', async () => {
  const endorsement = {
    ...receiver,
    points: [{ name: 'endorses', to: IDS.rehearse }],
    category: 'endorsed',
  };
  const data = story([source, endorsement], [read]);
  const { user, api } = show(data, reuse + '&evidence=action');
  await user.click(await screen.findByRole('button', { name: /Show handoff/ }));
  expect(screen.getByText('Linked action')).toBeVisible();
  expect(screen.getByText(/Citations 0/)).toHaveTextContent('Linked actions 1 · Recorded reads 1');
  expect(document.querySelector('[data-traveller]')).toBeInTheDocument();
  api.session = () => Promise.resolve({ ...session, vaults: { read: ['org'], write: [] } });
  publishMemoryChange('look');
  await screen.findByRole('alert', {}, { timeout: 3000 });
  expect(document.querySelector('[data-traveller]')).toBeNull();
  expect(document.body).not.toHaveTextContent(source.text);
  expect(screen.queryAllByRole('article')).toHaveLength(0);
  expect(screen.getAllByRole('link')).toHaveLength(1);
  data.writes = [];
  data.calls = [];
  await user.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText(/No transfers could be verified/)).toBeVisible();
  expect(document.body).not.toHaveTextContent(source.text);
});

it('keeps the open handoff and keyboard focus on a same-viewer refresh', async () => {
  const { user, api } = show(undefined, reuse + '&evidence=citation');
  await user.click(await screen.findByRole('button', { name: /Show handoff/ }));
  const button = screen.getByRole('button', { name: /^Source/ });
  button.focus();
  const count = api.calls.length;
  publishMemoryChange('look');
  await waitFor(
    () => {
      expect(api.calls.length).toBe(2 * count);
    },
    { timeout: 3000 },
  );
  expect(button).toHaveFocus();
  expect(screen.getByRole('region', { name: 'Handoff evidence' })).toBeVisible();
});

it('recovers from a network failure and keeps a citation when its note is not indexed', async () => {
  let offline = true;
  const { user } = show(undefined, reuse, session, (tool, args) => {
    if (offline) return new ApiError(0, 'network', 'Offline');
    if (tool === 'read' && (args as ReadArgs).note === LOG) {
      return new ApiError(409, 'not_indexed', 'Index pending');
    }
    return undefined;
  });
  expect(await screen.findByRole('alert')).toHaveTextContent('The server could not be reached');
  offline = false;
  await user.click(screen.getByRole('button', { name: 'Try again' }));
  expect(await screen.findByRole('list', { name: 'Knowledge transfers' })).toHaveTextContent(
    'Preview unavailable',
  );
  expect(screen.getByRole('article', { name: 'Used by another agent' })).toHaveTextContent(
    '1 of 1',
  );
  await user.click(screen.getByText('What the records can show'));
  expect(screen.getByText(/A note that was asked for could not be read/)).toBeVisible();
});

it('marks missing links unknown and fails closed on an out-of-scope response', async () => {
  const data = story([source, receiver], [read]);
  show(data, reuse, session, (tool) =>
    tool === 'links' ? new ApiError(404, 'not_found', 'No links') : undefined,
  );
  expect(await screen.findByText(/Citations unknown/)).toHaveTextContent('Linked actions unknown');
  expect(screen.queryByRole('link', { name: /^Destination in Atlas/ })).toBeNull();
  data.writes = story([{ ...source, vault: 'team/restricted' }]).writes;
  publishMemoryChange('look');
  expect(await screen.findByRole('alert', {}, { timeout: 3000 })).toHaveTextContent(
    /what you may read changed/i,
  );
  expect(document.body).not.toHaveTextContent('restricted');
  expect(document.body).not.toHaveTextContent(source.text);
});

it('does not follow a hidden source from a visible write or expose its address or totals', async () => {
  // This viewer can see the destination in org, but no record of the source or its read.
  const data = story([source, { ...receiver, vault: 'org', served: [] }]);
  data.writes = data.writes?.filter((w) => w.vault === 'org');
  data.links = [];
  const { api } = show(data, reuse, { ...session, vaults: { read: ['org'], write: [] } });
  await screen.findByText(/No transfers could be verified/);
  expect(document.body).not.toHaveTextContent(source.text);
  expect(document.body).not.toHaveTextContent('first-assistant');
  expect(document.body).not.toHaveTextContent(LAUNCH);
  expect(screen.getAllByRole('link')).toHaveLength(1);
  expect(screen.getByRole('article', { name: 'Used by another agent' })).toHaveTextContent(
    'Unavailable',
  );
  expect(JSON.stringify(api.calls)).not.toContain(VAULT);
});

it.each([false, true])(
  'picks up a queued refresh, including after Retry-After (%s)',
  async (busy) => {
    const { user, api } = show();
    await screen.findByRole('list', { name: 'Agent writes' });
    let finish = () => {};
    const waiting = new Promise<typeof session>((resolve, reject) => {
      finish = () => {
        if (busy) reject(new ApiError(429, 'internal', 'Busy', undefined, undefined, 1));
        else resolve(session);
      };
    });
    const first = vi.spyOn(api, 'session').mockImplementationOnce(() => waiting);
    await user.click(screen.getByRole('link', { name: 'Knowledge reuse' }));
    await waitFor(() => {
      expect(first).toHaveBeenCalled();
    });
    await new Promise<void>((resolve) => {
      const stop = subscribeMemoryReadings(() => {
        stop();
        resolve();
      });
      publishMemoryChange('look');
    });
    finish();
    await waitFor(
      () => {
        expect(api.calls.filter((c) => c.tool === 'trace')).toHaveLength(busy ? 2 : 4);
      },
      { timeout: 3000 },
    );
    expect(await screen.findByRole('list', { name: 'Knowledge transfers' })).toBeVisible();
  },
);

it.each([
  ['older calls', { ...read, by: FIRST_AGENT.actor }, 'previous', /Not all recorded calls/],
  [
    'a short unnamed read',
    { by: read.by, t: read.t, lines: 1 },
    undefined,
    /does not tell which it sent/,
  ],
] as const)('leaves reads unknown for %s', async (_, call, older, reason) => {
  const { user } = show(story([source], [call]), reuse, session, undefined, older);
  expect(await screen.findByText(/Citations 0/)).toHaveTextContent('Recorded reads unknown');
  expect(screen.getByRole('article', { name: 'Used by another agent' })).toHaveTextContent(
    'Unavailable',
  );
  await user.click(screen.getByText('What the records can show'));
  expect(screen.getByText(reason)).toBeVisible();
});

it('leaves uses unknown when the pointer has no matching relation yet', async () => {
  const data = story([source, { ...receiver, points: [] }], [read]);
  show(data, reuse);
  expect(await screen.findByText(/Citations unknown/)).toHaveTextContent(
    'Linked actions unknown · Recorded reads 1',
  );
  expect(screen.queryByRole('link', { name: /^Destination in Atlas/ })).toBeNull();
});

it('moves focus to the first newly shown row and restores the length on Back', async () => {
  const sources = Array.from({ length: 11 }, (_, i) => ({
    ...source,
    text: 'Task ' + String(i),
    id: String(i).padStart(12, 'a'),
  }));
  const { user } = show(story(sources, [{ ...read, names: sources.map((s) => s.id) }]), reuse);
  (await screen.findByRole('button', { name: 'Show more transfers' })).focus();
  await user.keyboard('{Enter}');
  const list = screen.getByRole('list', { name: 'Knowledge transfers' });
  const last = within(list).getAllByRole('listitem')[10];
  expect(last).toHaveFocus();
  await user.tab();
  await user.keyboard('{Enter}');
  await user.click(screen.getByRole('button', { name: /Back from \/inspect/ }));
  const restored = await screen.findByRole('list', { name: 'Knowledge transfers' });
  expect(within(restored).getAllByRole('listitem')).toHaveLength(11);
});

it('marks the gap if the server clock puts the citation beyond the cutoff', async () => {
  const { user } = show(
    story([source, { ...receiver, t: new Date(Date.now() + 300_000).toISOString() }], [read]),
    reuse,
  );
  expect(await screen.findByText(/Citations unknown/)).toBeVisible();
  await user.click(screen.getByText('What the records can show'));
  expect(screen.getByText(/later than this view’s cutoff/)).toBeVisible();
});

it.each(['continued', 'capped', 'wrong vault'])(
  'checks supplemental destination spans (%s)',
  async (mode) => {
    const data = story([source, receiver], [read]);
    const result = data.reads?.find(({ loc }) => 'note' in loc && loc.note === LOG);
    if (!result || !('note' in result.loc)) throw new Error('missing log');
    const { loc } = result;
    let spans = 0;
    const { user } = show(data, reuse + '&evidence=citation', session, (tool, args) => {
      if (tool !== 'read' || (args as ReadArgs).note !== LOG) return undefined;
      spans++;
      if (mode === 'wrong vault') return { ...result, loc: { ...loc, vault: 'team/restricted' } };
      if (mode === 'continued' && spans === 2) return result;
      return { loc, text: '', lines: [], truncated: true, next: [spans + 1, spans + 2] };
    });
    if (mode === 'wrong vault') {
      expect(await screen.findByRole('alert')).toHaveTextContent(/what you may read changed/i);
      expect(document.body).not.toHaveTextContent(source.text);
      return;
    }
    expect(await screen.findByText(/Citations 1/)).toHaveTextContent('Linked actions 0');
    expect(spans).toBe(mode === 'continued' ? 2 : 10);
    if (mode === 'continued') {
      expect(screen.getByRole('button', { name: /Show handoff/ })).toBeVisible();
    } else {
      await user.click(screen.getByText('What the records can show'));
      expect(screen.getByText(/limit of calls/)).toBeVisible();
    }
  },
);
