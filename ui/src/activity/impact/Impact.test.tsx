import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes, useLocation, useNavigate } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import type { LinksArgs, ReadArgs } from '../../api/generated';
import { ALICE, fakeApi, signedIn } from '../../compose/testing';
import { publishMemoryChange } from '../../live/changes';
import { MOTION_KEY } from '../../theme/initial';
import { ThemeProvider } from '../../theme/theme';
import ActivityPage from '../ActivityPage';
import { FIRST_AGENT, SECOND_AGENT, IDS, LAUNCH, LOG, story, VAULT } from '../transfers/fixture';

const source = {
  by: FIRST_AGENT,
  id: IDS.rehearse,
  t: '2026-12-01T09:00:00Z',
  text: 'Rehearse the rollback with the engineer on call',
};
const receiver = {
  by: SECOND_AGENT,
  id: IDS.rehearsed,
  note: LOG,
  t: '2026-12-02T10:10:00Z',
  text: `Rehearsed the rollback [[Juniper launch#^${IDS.rehearse}]]`,
  points: [{ name: 'mentions', to: IDS.rehearse }],
  served: [LAUNCH],
};
const read = { by: SECOND_AGENT.actor, t: '2026-12-02T10:00:00.000Z', names: [IDS.rehearse] };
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

function show(
  data = story([source, receiver], [read, read]),
  path = '/activity?prov=stated',
  viewer = session,
) {
  const api = fakeApi((route, args) => {
    switch (route) {
      case 'activity':
        return { writes: data.writes, more: false };
      case 'trace':
        return { events: data.calls };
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
          <Route path="/activity" element={<ActivityPage />} />
          <Route path="*" element={<Location />} />
        </Routes>
      </ThemeProvider>,
      { api, path, session: viewer },
    ),
  );
  return { user: userEvent.setup(), api };
}

beforeEach(() => {
  vi.setSystemTime(new Date('2026-12-04T10:00:00Z'));
});

afterEach(() => {
  vi.useRealTimers();
  window.localStorage.removeItem(MOTION_KEY);
  vi.restoreAllMocks();
});

it('traces the Juniper next task through both records, keeping the view and filters on Back', async () => {
  window.localStorage.setItem(MOTION_KEY, 'reduce');
  const retry = { ...receiver, session: 'retry', id: IDS.endorsed, t: '2026-12-03T10:00:00Z' };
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
  await user.click(screen.getByRole('link', { name: 'Destination in Atlas' }));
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
  expect(screen.getByRole('link', { name: 'Source in Atlas' })).toHaveAttribute(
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
  const { user, api } = show(story([source, endorsement], [read]), reuse + '&evidence=action');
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
