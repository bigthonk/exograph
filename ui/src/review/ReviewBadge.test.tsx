import { act, render, screen, waitFor, within } from '@testing-library/react';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import type { Review } from '../api/generated';
import { ROUTES } from '../app/router';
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
});
