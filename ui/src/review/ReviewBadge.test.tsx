import { act, render, screen, waitFor, within } from '@testing-library/react';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { Review } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { publishMemoryChange } from '../live/changes';
import { STATUS, fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { REVIEW_CHANGED } from './data';

function queue(total: number): Review {
  return { total, items: [], more: false };
}

function renderApp(answers: Parameters<typeof fakeClient>[0]) {
  const client = fakeClient(answers);
  const router = createMemoryRouter(ROUTES, { initialEntries: ['/status'] });
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return client;
}

function views() {
  return screen.getAllByRole('navigation', { name: 'Views' });
}

describe('the Review badge', () => {
  it('shows the length of the review queue beside Review, with a spoken label', async () => {
    const client = renderApp({ status: STATUS, review: queue(12) });
    await waitFor(() => {
      for (const nav of views()) {
        expect(within(nav).getByRole('link', { name: 'Review, 12 to review' })).toBeVisible();
      }
    });
    // One count for the whole queue, not status.vault.drifted.
    expect(client.calls).toContainEqual({ tool: 'review', args: { limit: 1 } });
  });

  it('shows nothing when the queue is empty, and reads it again when the inbox changes', async () => {
    const answers: Record<string, unknown> = { status: STATUS, review: queue(0) };
    const client = renderApp(answers);
    await waitFor(() => {
      expect(client.calls.filter((c) => c.tool === 'review').length).toBeGreaterThan(0);
    });
    for (const nav of views()) {
      expect(within(nav).getByRole('link', { name: 'Review' })).toBeInTheDocument();
    }
    answers['review'] = queue(3);
    act(() => {
      window.dispatchEvent(new Event(REVIEW_CHANGED));
    });
    await waitFor(() => {
      expect(screen.getAllByRole('link', { name: 'Review, 3 to review' })).toHaveLength(2);
    });
  });

  it.each([
    ['an assistant writes while the page is open', () => publishMemoryChange('write')],
    ['the window gets the focus', () => window.dispatchEvent(new Event('focus'))],
  ])('reads the queue again when %s', async (_, change) => {
    const answers: Record<string, unknown> = { status: STATUS, review: queue(0) };
    const client = renderApp(answers);
    await waitFor(() => {
      expect(client.calls.filter((c) => c.tool === 'review').length).toBeGreaterThan(0);
    });
    answers['review'] = queue(4);
    act(() => {
      change();
    });
    await waitFor(
      () => {
        expect(screen.getAllByRole('link', { name: 'Review, 4 to review' })).toHaveLength(2);
      },
      { timeout: 3000 },
    );
  });

  it('leaves a count on its way to finish when the next reading comes', async () => {
    const client = fakeClient({ status: STATUS });
    const counts: Array<{ signal: AbortSignal | undefined; resolve: (review: Review) => void }> =
      [];
    client.get = ((route: string, query: unknown, options?: { signal?: AbortSignal }) => {
      client.calls.push({ tool: route as 'review', args: query });
      if (route !== 'review') return Promise.reject(new Error(`no answer for ${route}`));
      return new Promise<Review>((resolve) => {
        counts.push({ signal: options?.signal, resolve });
      });
    }) as typeof client.get;
    const router = createMemoryRouter(ROUTES, { initialEntries: ['/status'] });
    render(
      <ThemeProvider>
        <SessionProvider client={client}>
          <RouterProvider router={router} />
        </SessionProvider>
      </ThemeProvider>,
    );
    // The frame shows the badge in both of its navigations: two counts.
    await waitFor(() => {
      expect(counts).toHaveLength(2);
    });
    // Two readings while the first count is still on its way.
    act(() => {
      publishMemoryChange('write');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 2300));
    });
    expect(counts).toHaveLength(2);
    expect(counts.map((count) => count.signal?.aborted)).toEqual([false, false]);
    await act(async () => {
      for (const count of counts) count.resolve(queue(5));
      await Promise.resolve();
    });
    expect(await screen.findAllByRole('link', { name: 'Review, 5 to review' })).toHaveLength(2);
    // Once it is back, a reading asks again.
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        expect(counts).toHaveLength(4);
      },
      { timeout: 3000 },
    );
  });

  it('rests the readings for the time a refused count asks for', async () => {
    const answers: Record<string, unknown> = { status: STATUS, review: queue(1) };
    const client = renderApp(answers);
    const counts = () => client.calls.filter((c) => c.tool === 'review').length;
    await screen.findAllByRole('link', { name: 'Review, 1 to review' });
    const first = counts();
    const refused = Promise.reject(new ApiError(429, 'refused', 'Later.', undefined, undefined, 2));
    refused.catch(() => undefined);
    answers['review'] = refused;
    // The rest runs from the refusal, a quarter of a second or more after this.
    const from = Date.now();
    act(() => {
      publishMemoryChange('look');
    });
    await waitFor(
      () => {
        expect(counts()).toBe(first + 2);
      },
      { timeout: 3000 },
    );
    answers['review'] = queue(4);
    act(() => {
      publishMemoryChange('look');
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 1300));
    });
    expect(counts()).toBe(first + 2);
    expect(
      await screen.findAllByRole('link', { name: 'Review, 4 to review' }, { timeout: 3000 }),
    ).toHaveLength(2);
    expect(Date.now() - from).toBeGreaterThanOrEqual(2000);
  });
});
