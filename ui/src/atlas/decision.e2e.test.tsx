// #372. Can someone starting with the old date identify the replacement,
// its author and evidence, and get back to the same place?
import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it } from 'vitest';

import { graphClient, quietCanvas, renderApp } from './test-helpers';

beforeEach(quietCanvas);

it.each(['map', 'list'])(
  'traces Thursday from the %s entry by keyboard without leaving the overview',
  async (entry) => {
    const user = userEvent.setup();
    window.localStorage.setItem('exograph.motion', 'reduce');
    const client = graphClient();
    const router = renderApp(client, '/atlas/fixture/' + entry);
    const old = await screen.findByRole('button', { name: /Thursday/ });
    expect(document.documentElement).toHaveAttribute('data-motion', 'reduce');
    old.focus();
    await user.keyboard('{Enter}');
    const focus = within(await screen.findByRole('region', { name: 'Decision focus' }));
    expect(focus.getByText('The launch is Friday.')).toBeVisible();
    expect(screen.getByRole('button', { name: /Friday/ })).not.toHaveAccessibleName(
      /code:\/\/|#\^/,
    );
    expect(focus.getByText('Replaced by')).toBeVisible();
    expect(focus.getAllByText(/alice/i).length).toBeGreaterThan(0);
    expect(focus.getByText(/launch\.ts#schedule@aaaaaaaaaaaa/, { selector: 'code' })).toBeVisible();
    expect(focus.getByText(/Launch announcement/)).toBeVisible();
    expect(focus.getByText(/Support rota/)).toBeVisible();
    const source = focus.getByText('Release check');
    source.focus();
    await user.keyboard('{Enter}');
    expect(focus.getByText(/Nobody gave a reason/)).toBeVisible();
    expect(router.state.location.pathname).toBe('/atlas/fixture/' + entry);
    await user.keyboard('{Escape}');
    expect(source).toHaveFocus();
    expect(source).toHaveAttribute('aria-expanded', 'false');
    await user.keyboard('{Escape}');
    expect(old).toHaveFocus();
    expect(screen.queryByRole('region', { name: 'Decision focus' })).toBeNull();
    expect(client.graphCalls).toEqual([]);
    expect(client.calls.some(({ tool }) => tool === 'read')).toBe(false);
  },
);

it('keeps the selected date and open source when changing entry points', async () => {
  const user = userEvent.setup();
  const router = renderApp(graphClient(), '/atlas/fixture/map');
  await user.click(await screen.findByRole('button', { name: /Thursday/ }));
  await user.click(screen.getByRole('button', { name: 'Release check' }));
  const selection = router.state.location.search;
  expect(Object.fromEntries(new URLSearchParams(selection))).toEqual({
    vault: 'person/alice',
    note: 'projects/launch.md',
    decision: 'fb86963a4323',
    line: 'fb86963a4323',
    source: 'sources/release-check.md',
  });
  await user.click(screen.getByRole('link', { name: 'List' }));
  expect(router.state.location.search).toBe(selection);
  expect(screen.getByText(/Nobody gave a reason/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Back to overview' }));
  expect(router.state.location.search).toBe('?vault=person%2Falice');
});

it('opens the first line from a decision-only fixture link', async () => {
  renderApp(
    graphClient(),
    '/atlas/fixture/list?vault=person%2Falice&note=projects%2Flaunch.md&decision=fb86963a4323',
  );
  const focus = await screen.findByRole('region', { name: 'Decision focus' });
  expect(focus).toHaveTextContent(/Thursday/);
  expect(focus).toHaveTextContent(/Friday/);
});

it.each(['map', 'list'])('keeps the trailing slash %s fixture isolated', async (entry) => {
  const client = graphClient();
  renderApp(client, `/atlas/fixture/${entry}/`);
  expect(await screen.findByRole('button', { name: /Thursday/ })).toBeVisible();
  expect(client.graphCalls).toEqual([]);
});

it('handles Escape with keyboard focus on the prototype switch', async () => {
  const user = userEvent.setup();
  renderApp(graphClient(), '/atlas/fixture/map');
  await user.click(await screen.findByRole('button', { name: /Thursday/ }));
  const list = screen.getByRole('link', { name: 'List' });
  list.focus();
  await user.keyboard('{Enter}');
  await screen.findByRole('region', { name: 'Decision list' });
  await user.keyboard('{Escape}');
  expect(screen.queryByRole('region', { name: 'Decision focus' })).toBeNull();
  expect(screen.getByRole('button', { name: /Thursday/ })).toHaveFocus();
});
