import { act, cleanup, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import { quietCanvas, renderApp } from '../../atlas/test-helpers';
import { written } from '../../recap/morning/testing';
import { resetMemory } from '../memory';
import { briefingHref } from '../scope';
import { HARBOR, LINE, PROJECT, SHIPPING, TODAY, harborClient, harborRead } from '../testing';

const page = briefingHref(PROJECT);
const comparison = () => screen.findByRole('region', { name: 'Effective changes' });

function open(unread = false) {
  const api = harborClient({
    override: ({ route, args }) => {
      if (route === 'review' && !(args as { kind?: string }).kind)
        return { total: 0, items: [], more: false };
      if (route === 'links') return { more: false, edges: [] };
      if (route === 'read' && (args as { note: string }).note === SHIPPING && unread)
        return new ApiError(404, 'not_found', 'Note unavailable');
      return undefined;
    },
  });
  return renderApp(api, page);
}

beforeEach(() => {
  quietCanvas();
  vi.stubEnv('TZ', 'Europe/Paris');
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-03-11T00:05:00+01:00') });
  resetMemory();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  resetMemory();
});

it('briefing-1 and briefing-2: on a quiet day the first screen leads to the scheduled decision', async () => {
  const router = open();
  const panel = await comparison();
  const recap = screen.getByRole('region', { name: 'While you were away' });
  expect(panel.compareDocumentPosition(recap)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(panel).toHaveTextContent('In effect from 2026-03-11');
  expect(panel).not.toHaveTextContent(/refund|Quay|desk/);
  const link = within(panel).getByRole('link', { name: /Harbor ships on Saturdays/ });
  await userEvent.click(link);
  expect(router.state.location.search).toContain('line=' + LINE.today);
  expect(await screen.findByRole('option', { selected: true })).toHaveTextContent(
    'Harbor ships on Saturdays',
  );
});

it('holds the comparison for the day, then compares against that day on the next visit', async () => {
  open();
  expect(await comparison()).toHaveTextContent('Saturdays');
  cleanup();
  resetMemory();
  open();
  expect(await comparison()).toHaveTextContent('Saturdays');
  cleanup();
  resetMemory();
  vi.setSystemTime(new Date('2026-03-12T09:00:00+01:00'));
  open();
  expect(await comparison()).not.toHaveTextContent('Saturdays');
});

it('uses local midnight on an open page even when a write bears tomorrow’s stamp', async () => {
  vi.setSystemTime(new Date('2026-03-10T23:59:00+01:00'));
  const shipping = harborRead(SHIPPING);
  const api = harborClient({
    override: ({ route, args }) =>
      route === 'read' && (args as { note: string }).note === SHIPPING
        ? {
            ...shipping,
            lines: shipping.lines?.map((line) => ({ ...line, written: '2026-03-11' })),
          }
        : undefined,
  });
  renderApp(api, page);
  expect(await comparison()).not.toHaveTextContent('Saturdays');
  expect(screen.getByRole('list', { name: 'Changes' })).toHaveTextContent('Quay warehouse');
  const reads = () => api.calls.filter((c) => c.route === 'read').length;
  const before = reads();
  vi.setSystemTime(new Date('2026-03-11T00:01:00+01:00'));
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(await within(await comparison()).findByRole('link', { name: /Saturdays/ })).toBeVisible();
  expect(reads()).toBeGreaterThan(before);
});

it('lists expirations and missing sources, with links behind the first three citations', async () => {
  const shipping = harborRead(SHIPPING);
  const api = harborClient({
    override: ({ route, args }) =>
      route === 'read' && (args as { note: string }).note === SHIPPING
        ? {
            ...shipping,
            lines: shipping.lines?.map((line) =>
              line.loc.line_id === LINE.missingSource
                ? { ...line, valid: { from: '2026-02-05', to: TODAY } }
                : line,
            ),
          }
        : undefined,
  });
  renderApp(api, briefingHref(PROJECT, '2026-02-10'));
  const panel = await comparison();
  expect(panel).toHaveTextContent('Stopped applying on 2026-03-11');
  expect(panel).toHaveTextContent('Cited source unavailable');
  expect(panel).not.toHaveTextContent('[[');
  const earlier = within(panel).getByRole('link', { name: /50 euros/ });
  expect(earlier).not.toBeVisible();
  await userEvent.click(within(panel).getByText('1 more effective change'));
  expect(earlier).toBeVisible();
  expect(within(panel).getAllByRole('link')).toHaveLength(4);
});

it('shows an empty listing as unavailable for comparison', async () => {
  renderApp(harborClient(), briefingHref({ vault: 'org', folder: null }));
  const panel = await comparison();
  expect(panel).toHaveTextContent('No notes were listed');
  expect(panel).not.toHaveTextContent('No change');
});

it('summarizes starts covered by agent writes once, newest day first', async () => {
  const shipping = harborRead(SHIPPING);
  const write = written(
    'scout.1',
    '2026-03-10T22:00:00Z',
    'agent:scout',
    SHIPPING,
    ['Harbor prints its labels', 'Harbor ships on Saturdays too'],
    PROJECT.vault,
  );
  write.lines = write.lines.map((line, i) => ({
    ...line,
    line_id: i === 0 ? LINE.missingSource : LINE.today,
  }));
  const api = harborClient({
    override: ({ route, args }) => {
      if (route === 'activity') return { writes: [write], more: false };
      if (route === 'read' && (args as { note: string }).note === SHIPPING)
        return {
          ...shipping,
          lines: shipping.lines?.map((line) =>
            line.loc.line_id === LINE.missingSource
              ? { ...line, valid: { from: '2026-03-10' } }
              : line,
          ),
        };
      return undefined;
    },
  });
  renderApp(api, briefingHref(PROJECT, '2026-03-09'));
  const panel = await comparison();
  const summaries = await within(panel).findAllByText(/in the activity recap below/);
  expect(summaries.map((p) => p.textContent)).toEqual([
    '1 decision in effect from 2026-03-11 in the activity recap below.',
    '1 decision in effect from 2026-03-10 in the activity recap below.',
  ]);
  expect(within(panel).queryByRole('link')).not.toBeInTheDocument();
});

it('uses the visit itself despite the hosted write margin, and follows an explicit Since', async () => {
  const hosted = () => harborClient({ session: { ...HARBOR.session, mode: 'hosted' } });
  renderApp(hosted(), page);
  expect(await comparison()).toHaveTextContent('Saturdays');
  cleanup();
  resetMemory();
  vi.setSystemTime(new Date('2026-03-12T09:00:00+01:00'));
  const router = renderApp(hosted(), page);
  expect(await comparison()).toHaveTextContent('Comparing ' + TODAY);
  expect(await comparison()).not.toHaveTextContent('Saturdays');
  await act(() => router.navigate(briefingHref(PROJECT, '2026-03-09')));
  expect(await comparison()).toHaveTextContent('Saturdays');
});

it('briefing-3: a refused note is a gap, and a later complete visit recovers the change', async () => {
  open(true);
  const panel = await comparison();
  expect(panel).toHaveTextContent(/incomplete/i);
  expect(panel).not.toHaveTextContent(/Saturdays|No change/i);
  cleanup();
  resetMemory();
  vi.setSystemTime(new Date('2026-03-14T09:00:00+01:00'));
  open();
  expect(await comparison()).toHaveTextContent('Saturdays');
});
