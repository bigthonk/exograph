import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import { quietCanvas, renderApp } from '../../atlas/test-helpers';
import { readSeen, viewerOf } from '../../recap/morning/seen';
import { STORAGE_KEY, resetMemory } from '../memory';
import { briefingHref } from '../scope';
import {
  HARBOR,
  LINE,
  PROJECT,
  REFUNDS,
  SHIPPING,
  TODAY,
  harborClient,
  harborRead,
} from '../testing';

const preview = () => screen.findByRole('region', { name: 'Upcoming decisions' });
const page = briefingHref(PROJECT, TODAY);

beforeEach(() => {
  quietCanvas();
  vi.stubEnv('TZ', 'Europe/Paris');
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-03-11T09:00:00+01:00') });
  resetMemory();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  resetMemory();
});

it('briefing-1 and briefing-2: leads to an older write before its start without marking anything seen', async () => {
  const api = harborClient({
    override: ({ route, args }) => {
      if (route === 'review' && !(args as { kind?: string }).kind)
        return { total: 0, items: [], more: false };
      if (route === 'links') return { more: false, edges: [] };
      return undefined;
    },
  });
  const router = renderApp(api, page);
  const panel = await preview();
  expect(panel).toHaveTextContent('2026-03-12 through 2026-04-10');
  expect(panel).toHaveTextContent('Starts on 2026-04-01');
  expect(panel).not.toHaveTextContent(/Saturdays|refund/);
  expect(screen.getByRole('list', { name: 'Changes' })).not.toHaveTextContent('Quay warehouse');
  const before = localStorage.getItem(STORAGE_KEY);
  expect(before).not.toContain(LINE.scheduled);
  await userEvent.click(within(panel).getByRole('link', { name: /Quay warehouse/ }));
  expect(router.state.location.search).toContain('line=' + LINE.scheduled);
  expect(await screen.findByRole('option', { selected: true })).toHaveTextContent('Quay warehouse');
  expect(localStorage.getItem(STORAGE_KEY)).toBe(before);
  expect(readSeen(viewerOf(HARBOR.session))).toBeNull();
});

it('moves the start into Effective changes at local midnight on an open page', async () => {
  vi.setSystemTime(new Date('2026-03-10T23:59:00+01:00'));
  renderApp(harborClient(), briefingHref(PROJECT));
  expect(await preview()).toHaveTextContent('Saturdays');
  vi.setSystemTime(new Date('2026-03-11T00:01:00+01:00'));
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(await preview()).not.toHaveTextContent('Saturdays');
  expect(screen.getByRole('region', { name: 'Effective changes' })).toHaveTextContent('Saturdays');
});

it('clears the old project on a switch to an inaccessible vault without reading it', async () => {
  const api = harborClient();
  const router = renderApp(api, page);
  expect(await preview()).toHaveTextContent('Quay warehouse');
  await act(() => router.navigate(briefingHref({ vault: 'private', folder: null })));
  expect(await screen.findByText('That is not in a vault you can read.')).toBeVisible();
  expect(screen.queryByRole('region', { name: 'Upcoming decisions' })).toBeNull();
  expect(api.calls.some(({ args }) => (args as { vault?: string }).vault === 'private')).toBe(
    false,
  );
});

it('briefing-3: a refused note and an empty listing each prevent a negative result', async () => {
  const api = harborClient({
    override: ({ route, args }) =>
      route === 'read' && (args as { note: string }).note === SHIPPING
        ? new ApiError(404, 'not_found', 'Note unavailable')
        : undefined,
  });
  const router = renderApp(api, page);
  expect(await preview()).toHaveTextContent('Incomplete');
  expect(await preview()).not.toHaveTextContent(/Quay|No scheduled/);
  await act(() => router.navigate(briefingHref({ vault: 'org', folder: null })));
  expect(await preview()).toHaveTextContent('No notes');
  expect(await preview()).not.toHaveTextContent('No scheduled');
});

it('reports a quiet window only after a complete reading', async () => {
  vi.setSystemTime(new Date('2026-04-01T09:00:00+02:00'));
  const refunds = harborRead(REFUNDS);
  renderApp(
    harborClient({
      override: ({ route, args }) =>
        route === 'read' && (args as { note: string }).note === REFUNDS
          ? {
              ...refunds,
              lines: refunds.lines?.filter((line) => line.loc.line_id !== LINE.undated),
            }
          : undefined,
    }),
    page,
  );
  expect(await preview()).toHaveTextContent('No scheduled');
});

it('shows the nearest three changes, with exact retirement links and a read-only expansion', async () => {
  const shipping = harborRead(SHIPPING);
  renderApp(
    harborClient({
      override: ({ route, args }) =>
        route === 'read' && (args as { note: string }).note === SHIPPING
          ? {
              ...shipping,
              lines: shipping.lines?.map((line) =>
                line.category === 'decision' && line.valid
                  ? { ...line, valid: { ...line.valid, to: '2026-04-02' } }
                  : line,
              ),
            }
          : undefined,
    }),
    page,
  );
  const panel = await preview();
  const rows = within(panel).getAllByRole('listitem');
  expect(rows).toHaveLength(4);
  expect(rows[0]).toHaveTextContent('Starts on 2026-04-01');
  expect(rows[1]).toHaveTextContent('Stops applying on 2026-04-02');
  expect(rows[1]).toHaveTextContent('Cited source unavailable');
  expect(rows[3]).not.toBeVisible();
  const before = localStorage.getItem(STORAGE_KEY);
  await userEvent.click(within(panel).getByText('1 more scheduled change'));
  expect(rows[3]).toBeVisible();
  expect(within(panel).getByRole('link', { name: /Saturdays/ })).toHaveAttribute(
    'href',
    expect.stringContaining('line=' + LINE.today),
  );
  expect(localStorage.getItem(STORAGE_KEY)).toBe(before);
  expect(readSeen(viewerOf(HARBOR.session))).toBeNull();
});
