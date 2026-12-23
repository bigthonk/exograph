// The prototype's page (issue 423), mounted: what the page itself does around its store.
// The store's own rules are in loader.test.ts.

import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError, type ApiClient } from '../../../api/client';
import { answerFromWorld, makeFixtureWorld } from '../../fixture';
import { quietCanvas } from '../../test-helpers';
import type { Graph, GraphQuery } from '../../types';
import { Prototype } from './Prototype';

const READABLE = ['eng', 'ops'];
const world = makeFixtureWorld(READABLE, 60);

/** A client whose graph answers come from `world`, unless `refuse` throws for the query. */
function client(refuse: (query: GraphQuery) => void) {
  const queries: GraphQuery[] = [];
  const get = ((route: string, query?: GraphQuery) => {
    if (route !== 'graph') return Promise.reject(new Error(`unexpected route ${route}`));
    const asked = query ?? {};
    queries.push(asked);
    try {
      refuse(asked);
    } catch (error) {
      return Promise.reject(error instanceof Error ? error : new Error(String(error)));
    }
    return Promise.resolve<Graph>(answerFromWorld(world, asked, { pageSize: 200 }));
  }) as ApiClient['get'];
  return { api: { get }, queries };
}

const listingsOf = (queries: readonly GraphQuery[], vault: string) =>
  queries.filter((q) => q.vault === vault).length;

beforeEach(() => {
  quietCanvas();
  vi.useFakeTimers({ shouldAdvanceTime: true });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('the prototype page', () => {
  it('does not list a failed vault again with every look of its timer', async () => {
    let broken = true;
    const { api, queries } = client((query) => {
      if (broken && query.vault === 'eng') throw new ApiError(500, 'internal', 'Broken.');
    });
    render(<Prototype api={api} readable={READABLE} initialVault="eng" pollSeconds={1} />);
    expect(await screen.findByText(/Broken\./)).toBeInTheDocument();
    expect(listingsOf(queries, 'eng')).toBe(1);
    const overviews = () => queries.filter((q) => q.vault === undefined).length;
    const before = overviews();
    // Three looks: with no cursor kept each reads the overview again, which gives the
    // page a new overview to render; the failed vault stays as it is.
    for (let look = 0; look < 3; look++) {
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1000);
      });
    }
    expect(overviews()).toBe(before + 3);
    expect(listingsOf(queries, 'eng')).toBe(1);
    expect(screen.getByText(/Broken\./)).toBeInTheDocument();

    // The person asks: it is listed again.
    broken = false;
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    await user.click(screen.getByRole('button', { name: 'Check for changes' }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(listingsOf(queries, 'eng')).toBe(2);
    expect(screen.queryByText(/Broken\./)).not.toBeInTheDocument();
  });

  it('lists a failed vault again when the person picks it again', async () => {
    let broken = true;
    const { api, queries } = client((query) => {
      if (broken && query.vault === 'eng') throw new ApiError(500, 'internal', 'Broken.');
    });
    render(<Prototype api={api} readable={READABLE} initialVault="eng" pollSeconds={0} />);
    // The status says what failed and how to try again.
    expect(
      await screen.findByText('eng could not be listed: Broken. Check for changes tries again.'),
    ).toBeInTheDocument();
    expect(listingsOf(queries, 'eng')).toBe(1);

    // The vault is focused already, so picking it changes nothing the page keeps.
    broken = false;
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime.bind(vi) });
    const row = screen
      .getAllByRole('button')
      .find((button) => button.getAttribute('aria-current') === 'true');
    if (!row) throw new Error('no row of the focused vault');
    await user.click(row);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(50);
    });
    expect(listingsOf(queries, 'eng')).toBe(2);
    expect(screen.queryByText(/Broken\./)).not.toBeInTheDocument();
  });
});
