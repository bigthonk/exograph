import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import { answerFromWorld, makeFixtureWorld } from '../atlas/fixture';
import { graphClient, quietCanvas, renderApp } from '../atlas/test-helpers';
import { publishMemoryChange } from '../live/changes';
import { SESSION, STATUS, fakeClient } from '../test/fixtures';

const fresh = {
  ...STATUS,
  vault: { ...STATUS.vault, notes: 0, lines: 0 },
  totals: { ...STATUS.totals, repos: 0 },
  repos: [],
};

const empty = {
  vaults: [{ id: 'eng', notes: 0 }],
  reefs: [],
  edges: [],
  ticks: [],
  more: false,
};

beforeEach(quietCanvas);

/**
 * The welcome page's own question, whether the memory is empty: `status` as it is. The
 * Atlas asks for `status` in detail as well, for its list of repositories.
 */
const ownQuestion = (tool: string, args: unknown) =>
  tool === 'status' && JSON.stringify(args) === '{}';
const ownCalls = (call: { mock: { calls: ReadonlyArray<readonly unknown[]> } }) =>
  call.mock.calls.filter(([tool, args]) => ownQuestion(tool as string, args));

it('welcome-1: offers three ways to start and a keyboard path back to the Atlas', async () => {
  const user = userEvent.setup();
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  const router = renderApp(client, '/');
  const sample = await screen.findByRole('button', { name: 'Try the sample' });
  expect(screen.getByRole('button', { name: 'Connect a client' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Bring notes' })).toBeVisible();
  const calls = client.calls.slice();
  const graphs = client.graphCalls.slice();
  const sessions = structuredClone(client.sessions);
  sample.focus();
  await user.keyboard('{Enter}');
  expect(screen.getByRole('heading', { name: 'Sample memory' })).toBeVisible();
  await user.keyboard('{Enter}');
  expect(screen.getByText('Superseded')).toBeVisible();
  expect(screen.getByText(/Exograph 0\.2\.0 shipped the portable Rust build/)).toBeVisible();
  expect(screen.getByText(/Maintainer · Stated · Release notes/)).toBeVisible();
  await user.tab();
  await user.keyboard('{Enter}');
  expect(screen.queryByText('Superseded')).toBeNull();
  expect(screen.queryByText(/Exograph 0\.2\.0 shipped the portable Rust build/)).toBeNull();
  expect(screen.queryByText(/Maintainer · Stated · Release notes/)).toBeNull();
  await user.keyboard('{Escape}');
  expect(sample).toHaveFocus();
  expect(client.calls).toEqual(calls);
  expect(client.graphCalls).toEqual(graphs);
  expect(client.sessions).toEqual(sessions);
  await user.click(screen.getByRole('button', { name: 'Open Atlas' }));
  expect(screen.getByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
  expect(router.state.location.pathname).toBe('/atlas');
  expect(screen.queryByRole('button', { name: 'Try the sample' })).toBeNull();
});

it.each([
  ['source notes', { ...fresh, vault: STATUS.vault }, '7 notes in sources/ are ready to search.'],
  ['a repository', { ...fresh, totals: STATUS.totals }, 'No notes on the map yet'],
  [
    'unreadable files',
    { ...fresh, vault: { ...fresh.vault, skipped: { unreadable: 1, oversize: 0 } } },
    'No notes you can read yet.',
  ],
] as const)('keeps the existing Atlas for a root with %s', async (_, status, said) => {
  const client = graphClient({ answer: () => empty, tools: { status } });
  renderApp(client);
  expect(await screen.findByRole('heading', { name: said })).toBeVisible();
  expect(client.calls).toContainEqual({ tool: 'status', args: {} });
  expect(screen.queryByText('Try the sample')).toBeNull();
});

it('says that imported notes are there, and leads to Search', async () => {
  const one = { ...fresh, vault: { ...fresh.vault, notes: 1 } };
  const client = graphClient({ answer: () => empty, tools: { status: one } });
  const router = renderApp(client);
  expect(
    await screen.findByRole('heading', { name: '1 note in sources/ is ready to search.' }),
  ).toBeVisible();
  expect(screen.queryByText('No notes you can read yet.')).toBeNull();
  await userEvent.click(screen.getByRole('link', { name: 'Open Search' }));
  expect(router.state.location.pathname).toBe('/search');
});

it('counts no sources from a map the server left part of out', async () => {
  const client = graphClient({
    answer: () => ({ ...empty, cut: true }),
    tools: { status: { ...fresh, vault: STATUS.vault } },
  });
  renderApp(client);
  expect(await screen.findByRole('heading', { name: 'No notes on the map yet.' })).toBeVisible();
  expect(screen.queryByText(/ready to search/)).toBeNull();
});

it('does not say that there are no notes when the server cannot count them', async () => {
  const client = graphClient({ answer: () => empty });
  vi.spyOn(client, 'call').mockRejectedValue(new ApiError(500, 'internal', 'Broken'));
  renderApp(client, '/atlas?vault=eng');
  expect(await screen.findByRole('heading', { name: 'No notes on the map yet.' })).toBeVisible();
  expect(screen.queryByText('No notes you can read yet.')).toBeNull();
});

it('waits for a slow local catalog retry without superseding its answer', async () => {
  let attempts = 0;
  const client = graphClient({
    answer: () => {
      attempts += 1;
      if (attempts === 1) throw new ApiError(409, 'not_indexed', 'Creating the catalog');
      // Slower than the next retry delay.
      return new Promise<typeof empty>((resolve) => setTimeout(() => resolve(empty), 950));
    },
    tools: { status: fresh },
  });
  renderApp(client);
  await waitFor(() => expect(attempts).toBe(2));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull();
  expect(await screen.findByText('Try the sample', {}, { timeout: 3500 })).toBeVisible();
  expect(attempts).toBe(2);
});

it('keeps a refused date visible after falling back to an empty Atlas at Now', async () => {
  const client = graphClient({
    answer: (query) => {
      if (query.as_of) throw new ApiError(400, 'invalid_argument', 'as_of must be a day');
      return empty;
    },
    tools: { status: fresh },
  });
  const router = renderApp(client, '/atlas?as_of=main');
  await waitFor(() => expect(router.state.location.search).toBe(''));
  expect(await screen.findByText('No notes on the map yet')).toBeVisible();
  expect(screen.getByRole('alert')).toHaveTextContent('as_of must be a day');
  expect(client.calls.some((call) => ownQuestion(call.tool, call.args))).toBe(false);
});

it('checks status afresh when returning from a filtered Atlas', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  const router = renderApp(client);
  await screen.findByText('Try the sample');
  await act(() => router.navigate('/atlas?vault=eng'));
  let resolveStatus: (data: typeof STATUS) => void = () => undefined;
  const status = new Promise<typeof STATUS>((resolve) => {
    resolveStatus = resolve;
  });
  const call = vi.spyOn(client, 'call').mockReturnValue(status);
  await act(() => router.navigate('/atlas'));
  expect(call).toHaveBeenCalled();
  expect(screen.queryByText('Try the sample')).toBeNull();
  await act(async () => {
    resolveStatus(STATUS);
    await status;
  });
  expect(screen.queryByText('Try the sample')).toBeNull();
});

it('leaves a deep link alone even with no derived notes', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  renderApp(client, '/atlas?as_of=2026-01-01');
  expect(await screen.findByText('No notes on the map at this date')).toBeVisible();
  expect(client.calls.some((call) => ownQuestion(call.tool, call.args))).toBe(false);
  expect(screen.queryByText('Try the sample')).toBeNull();
});

it('keeps session failures in the existing sign-in flow', async () => {
  renderApp(fakeClient({}, new ApiError(401, 'refused', 'rejected')));
  expect(await screen.findByLabelText('Token')).toBeVisible();
  expect(screen.queryByText('Try the sample')).toBeNull();
});

it('offers retry, never a sample, while the root is unreachable', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  const call = vi.spyOn(client, 'call').mockRejectedValue(new ApiError(0, 'network', 'Offline'));
  renderApp(client);
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('Offline');
  expect(screen.queryByText('No notes you can read yet.')).toBeNull();
  expect(screen.queryByRole('button', { name: 'New note' })).toBeNull();
  expect(screen.queryByText('Try the sample')).toBeNull();
  call.mockRestore();
  await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('Try the sample')).toBeVisible();
});

it('hides empty actions if Open Atlas fails to refresh the graph', async () => {
  let online = true;
  const client = graphClient({
    answer: () => {
      if (!online) throw new ApiError(0, 'network', 'Refresh failed');
      return empty;
    },
    tools: { status: fresh },
  });
  renderApp(client);
  const open = await screen.findByRole('button', { name: 'Open Atlas' });
  online = false;
  await userEvent.click(open);
  expect(await screen.findByRole('alert')).toHaveTextContent('Refresh failed');
  expect(screen.queryByText('No notes you can read yet.')).toBeNull();
  expect(screen.queryByRole('button', { name: 'New note' })).toBeNull();
});

it('keeps a failed vault listing and its retry visible on returning to the landing page', async () => {
  const client = graphClient({
    answer: (query) => {
      if (query.vault) throw new ApiError(503, 'internal', 'Listing failed');
      return empty;
    },
    tools: { status: fresh },
  });
  const router = renderApp(client, '/atlas?vault=eng');
  expect(await screen.findByRole('alert')).toHaveTextContent('Listing failed');
  await act(() => router.navigate('/atlas'));
  expect(screen.getByRole('alert')).toHaveTextContent('Listing failed');
  expect(screen.getByRole('button', { name: 'Try again' })).toBeVisible();
  expect(screen.queryByText('Try the sample')).toBeNull();
});

it('keeps focus on Live firing when toggling it on a repository-only Atlas', async () => {
  const client = graphClient({
    answer: () => empty,
    tools: { status: { ...fresh, totals: STATUS.totals } },
  });
  const router = renderApp(client, '/atlas?live=1');
  await screen.findByText('No notes on the map yet');
  const toggle = screen.getByRole('button', { name: 'Live firing' });
  toggle.focus();
  await userEvent.keyboard('{Enter}');
  expect(router.state.location.search).toBe('');
  await screen.findByText('No notes on the map yet');
  expect(toggle).toHaveFocus();
  await userEvent.keyboard('{Enter}');
  expect(router.state.location.search).toBe('?live=1');
  expect(toggle).toHaveFocus();
});

it('keeps local filters when switching Live firing off clears the URL', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  const router = renderApp(client, '/atlas?live=1');
  await screen.findByText('No notes on the map yet');
  const filters = screen.getByRole('region', { name: 'Atlas filters' });
  const drifted = within(filters).getByRole('checkbox', { name: 'Drifted code anchors' });
  await userEvent.click(drifted);
  const toggle = screen.getByRole('button', { name: 'Live firing' });
  await userEvent.click(toggle);
  expect(router.state.location.search).toBe('');
  expect(toggle).toHaveFocus();
  expect(drifted).toBeChecked();
  expect(client.calls.some((call) => ownQuestion(call.tool, call.args))).toBe(false);
});

it('waits for an open vault to refresh after returning from a past date', async () => {
  let fail: ((error: Error) => void) | undefined;
  const client = graphClient({
    answer: (query) => {
      if (!query.vault || query.as_of) return empty;
      return new Promise<typeof empty>((_, reject) => {
        fail = reject;
      });
    },
    tools: { status: fresh },
  });
  const router = renderApp(client, '/atlas?vault=eng&as_of=2026-01-01');
  await waitFor(() =>
    expect(client.graphCalls).toContainEqual({ vault: 'eng', as_of: '2026-01-01' }),
  );
  await screen.findByText('No notes on the map at this date');
  await act(() => router.navigate('/atlas'));
  await waitFor(() => expect(fail).toBeDefined());
  expect(client.calls.some((call) => ownQuestion(call.tool, call.args))).toBe(false);
  expect(screen.queryByText('Try the sample')).toBeNull();
  fail?.(new ApiError(503, 'internal', 'Refresh refused'));
  expect(await screen.findByRole('alert')).toHaveTextContent('Refresh refused');
});

it('recovers an interrupted vault refresh when the server rejects the next date', async () => {
  const listings: Array<() => void> = [];
  const client = graphClient({
    answer: (query) => {
      if (query.as_of === 'main') throw new ApiError(400, 'invalid_argument', 'Invalid date');
      if (!query.vault || query.as_of) return empty;
      return new Promise<typeof empty>((resolve) => {
        listings.push(() => resolve(empty));
      });
    },
    tools: { status: fresh },
  });
  const router = renderApp(client, '/atlas?vault=eng&as_of=2026-01-01');
  await waitFor(() =>
    expect(client.graphCalls).toContainEqual({ vault: 'eng', as_of: '2026-01-01' }),
  );
  await screen.findByText('No notes on the map at this date');
  await act(() => router.navigate('/atlas'));
  await waitFor(() => expect(listings).toHaveLength(1));
  await act(() => router.navigate('/atlas?as_of=main'));
  const dismiss = await screen.findByRole('button', { name: 'Dismiss' });
  await waitFor(() => expect(listings).toHaveLength(2));
  listings[0]?.();
  await userEvent.click(dismiss);
  expect(screen.queryByText('Try the sample')).toBeNull();
  expect(client.calls.some((call) => ownQuestion(call.tool, call.args))).toBe(false);
  listings[1]?.();
  expect(await screen.findByText('Try the sample')).toBeVisible();
});

it('keeps an explicit status retry pending while a filtered Atlas lists a vault', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  let finish: (() => void) | undefined;
  const pending = new Promise<typeof fresh>((resolve) => {
    finish = () => resolve(fresh);
  });
  const call = vi
    .spyOn(client, 'call')
    .mockRejectedValueOnce(new ApiError(503, 'internal', 'Busy'))
    .mockReturnValue(pending);
  const router = renderApp(client);
  const retry = await screen.findByRole('button', { name: 'Try again' });
  await userEvent.click(screen.getByRole('button', { name: 'Live firing' }));
  await userEvent.click(retry);
  expect(ownCalls(call)).toHaveLength(2);
  const signal = call.mock.calls[1]?.[2]?.signal;
  await act(() => router.navigate('/atlas?live=1&vault=eng'));
  await waitFor(() => expect(client.graphCalls).toContainEqual({ vault: 'eng' }));
  const vault = await screen.findByRole('treeitem', { name: /^eng, / });
  await waitFor(() => expect(vault).not.toHaveAttribute('aria-busy'));
  expect(signal?.aborted).toBe(false);
  expect(screen.queryByText('No notes on the map yet')).toBeNull();
  expect(screen.queryByRole('button', { name: 'New note' })).toBeNull();
  finish?.();
  expect(await screen.findByText('No notes on the map yet')).toBeVisible();
  expect(screen.queryByText('Try the sample')).toBeNull();
  expect(ownCalls(call)).toHaveLength(2);
});

it('requires fresh status after a date change supersedes an explicit retry', async () => {
  const source = { path: 'sources/rota.md', title: 'On call' };
  const client = graphClient({
    answer: (query) =>
      query.vault && !query.as_of
        ? { ...empty, vaults: [{ id: 'eng', notes: 0, sources: [source] }] }
        : empty,
  });
  let finish: (() => void) | undefined;
  const stale = new Promise<typeof fresh>((resolve) => {
    finish = () => resolve(fresh);
  });
  let finishCurrent: (() => void) | undefined;
  const current = new Promise<typeof fresh>((resolve) => {
    finishCurrent = () => resolve({ ...fresh, vault: { ...fresh.vault, notes: 1 } });
  });
  const call = vi
    .spyOn(client, 'call')
    .mockRejectedValueOnce(new ApiError(503, 'internal', 'Busy'))
    .mockReturnValueOnce(stale)
    .mockReturnValue(current);
  const router = renderApp(client);
  await userEvent.click(await screen.findByRole('button', { name: 'Try again' }));
  expect(ownCalls(call)).toHaveLength(2);
  await act(() => router.navigate('/atlas?vault=eng&as_of=2026-01-01'));
  await waitFor(() =>
    expect(client.graphCalls).toContainEqual({ vault: 'eng', as_of: '2026-01-01' }),
  );
  await screen.findByText('No notes on the map yet.');
  const beforeReturn = client.graphCalls.length;
  await act(() => router.navigate('/atlas'));
  await waitFor(() =>
    expect(client.graphCalls.slice(beforeReturn)).toContainEqual({ vault: 'eng' }),
  );
  await waitFor(() => expect(ownCalls(call)).toHaveLength(3));
  await act(async () => {
    finish?.();
    await stale;
  });
  expect(call.mock.calls[1]?.[2]?.signal?.aborted).toBe(true);
  expect(screen.queryByText('Try the sample')).toBeNull();
  finishCurrent?.();
  expect(await screen.findByText('1 note in sources/ is ready to search.')).toBeVisible();
  expect(screen.queryByText('Try the sample')).toBeNull();
  expect(await screen.findByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
});

it('honours a status retry delay across Live firing changes and local filters', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  const call = vi
    .spyOn(client, 'call')
    .mockRejectedValue(
      new ApiError(429, 'refused', 'Too many requests.', undefined, undefined, 60),
    );
  renderApp(client);
  const retry = await screen.findByRole('button', { name: 'Try again' });
  const toggle = screen.getByRole('button', { name: 'Live firing' });
  await userEvent.click(toggle);
  expect(screen.queryByText('No notes you can read yet.')).toBeNull();
  await userEvent.click(toggle);
  const filters = screen.getByRole('region', { name: 'Atlas filters' });
  await userEvent.click(within(filters).getByRole('checkbox', { name: 'Drifted code anchors' }));
  expect(screen.queryByText('No notes you can read yet.')).toBeNull();
  expect(screen.queryByRole('button', { name: 'New note' })).toBeNull();
  expect(ownCalls(call)).toHaveLength(1);
  expect(retry).toBeVisible();
  expect(retry).toHaveAttribute('aria-disabled', 'true');
});

it('checks again when the person retries a refused status request', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  const call = vi
    .spyOn(client, 'call')
    .mockRejectedValueOnce(new ApiError(503, 'internal', 'Busy'));
  renderApp(client);
  const retry = await screen.findByRole('button', { name: 'Try again' });
  const toggle = screen.getByRole('button', { name: 'Live firing' });
  await userEvent.click(toggle);
  await userEvent.click(retry);
  expect(await screen.findByText('No notes on the map yet')).toBeVisible();
  expect(screen.queryByText('Try the sample')).toBeNull();
  expect(ownCalls(call)).toHaveLength(2);
  await userEvent.click(toggle);
  expect(await screen.findByText('Try the sample')).toBeVisible();
  expect(ownCalls(call)).toHaveLength(3);
});

it('measures the Atlas at the current window height after leaving Welcome', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  renderApp(client);
  const open = await screen.findByRole('button', { name: 'Open Atlas' });
  vi.stubGlobal('innerHeight', 440);
  try {
    window.dispatchEvent(new Event('resize'));
    await userEvent.click(open);
    expect(document.querySelector('[data-atlas-held]')).toHaveStyle({ height: '420px' });
  } finally {
    vi.unstubAllGlobals();
  }
});

it.each([
  ['local', true],
  ['hosted', false],
] as const)('leads someone who can write to Setup on a %s root: %s', async (mode, offered) => {
  const client = graphClient({
    answer: () => empty,
    tools: { status: fresh },
    session: { ...SESSION, mode },
  });
  const router = renderApp(client);
  await userEvent.click(await screen.findByRole('button', { name: 'Connect a client' }));
  const open = screen.queryByRole('button', { name: 'Open Setup' });
  expect(open !== null).toBe(offered);
  if (!open) return;
  await userEvent.click(open);
  expect(router.state.location.pathname).toBe('/setup');
});

it('offers hosted guidance without local commands or a write action for a reader', async () => {
  const client = graphClient({
    answer: () => empty,
    tools: { status: fresh },
    session: { ...SESSION, mode: 'hosted', vaults: { read: ['eng'], write: [] } },
  });
  renderApp(client);
  const connect = await screen.findByRole('button', { name: 'Connect a client' });
  expect(screen.queryByRole('button', { name: 'New note' })).toBeNull();
  await userEvent.click(connect);
  expect(screen.getByRole('dialog')).toHaveTextContent('separate credential');
  // Setup connects a local root only.
  expect(screen.queryByRole('button', { name: 'Open Setup' })).toBeNull();
  await userEvent.keyboard('{Escape}');
  await userEvent.click(screen.getByRole('button', { name: 'Bring notes' }));
  expect(screen.getByRole('dialog')).toHaveTextContent('Ask the root owner');
});

it('gives way to the Atlas when the first note is saved elsewhere, with no reload', async () => {
  // An assistant in another window saves the first note while the welcome page is open.
  let graph: typeof empty | undefined = empty;
  const client = graphClient({
    answer: (query) => graph ?? first(query),
    tools: { status: fresh },
  });
  const world = makeFixtureWorld(['eng'], 3);
  const first = (query: Parameters<typeof answerFromWorld>[1]) => answerFromWorld(world, query);
  renderApp(client, '/');
  expect(await screen.findByText('No notes you can read yet.')).toBeVisible();
  const statusCalls = client.calls.filter((call) => ownQuestion(call.tool, call.args)).length;

  graph = undefined;
  act(() => {
    publishMemoryChange('write');
  });

  await waitFor(
    () => {
      expect(screen.queryByText('No notes you can read yet.')).toBeNull();
    },
    { timeout: 3000 },
  );
  expect(screen.getByRole('heading', { name: 'Atlas', level: 1 })).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Try the sample' })).toBeNull();
  // The map answered; the count of sources and repositories was not asked for again.
  expect(client.calls.filter((call) => ownQuestion(call.tool, call.args))).toHaveLength(
    statusCalls,
  );
});

it('stays as it is, without a flicker, while nothing has been saved', async () => {
  const client = graphClient({ answer: () => empty, tools: { status: fresh } });
  renderApp(client, '/');
  const heading = await screen.findByText('No notes you can read yet.');
  const graphs = client.graphCalls.length;
  const gone = vi.fn();
  const observer = new MutationObserver(() => {
    if (!heading.isConnected) gone();
  });
  observer.observe(document.body, { childList: true, subtree: true });
  act(() => {
    publishMemoryChange('look');
  });
  await waitFor(
    () => {
      expect(client.graphCalls.length).toBeGreaterThan(graphs);
    },
    { timeout: 3000 },
  );
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
  observer.disconnect();
  expect(gone).not.toHaveBeenCalled();
  expect(screen.getByText('No notes you can read yet.')).toBeVisible();
});
