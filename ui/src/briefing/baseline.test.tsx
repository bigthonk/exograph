import '../test/classic-atlas';
// The evaluation's baseline (eval/briefing/README.md): what the existing home, the Atlas,
// shows a returning person for the same Harbor root. It answers none of the briefing's
// four questions on the page it opens with, which is why the briefing exists. These
// assertions held before the briefing was written and hold beside it: the Atlas is not
// changed here.

import { screen, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { quietCanvas, renderApp } from '../atlas/test-helpers';
import { harborClient } from './testing';

/** The Harbor server, with what the frame asks besides: the Review badge's count. */
function client() {
  return harborClient({
    override: ({ route, args }) =>
      route === 'review' && (args as { kind?: string }).kind === undefined
        ? { total: 3, items: [], more: false }
        : undefined,
  });
}

beforeEach(() => {
  quietCanvas();
  vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 2, 11, 9, 0) });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the Atlas home, for a person who returns', () => {
  it('shows the vaults and their note counts, and none of what changed', async () => {
    // The Atlas by its own address, wherever `/` leads once the shell registers the briefing.
    const router = renderApp(client(), '/atlas');
    await screen.findByRole('heading', { name: 'Atlas', level: 1 });
    const tree = await screen.findByRole('tree', { name: 'Vaults you can read' });
    await within(tree).findByRole('treeitem', { name: /^team\/harbor, / });
    expect(router.state.location.pathname).toBe('/atlas');
    // briefing-1: nothing says what changed since the last visit, or that a line waits.
    expect(screen.queryByText(/80 euros/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Saturdays/)).not.toBeInTheDocument();
    expect(screen.queryByText(/second driver/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Who signs a refund/)).not.toBeInTheDocument();
    expect(screen.queryByText(/price list/)).not.toBeInTheDocument();
    // briefing-2: no write date and no effective date of any line.
    expect(screen.queryByText(/2026-03-10/)).not.toBeInTheDocument();
    expect(screen.queryByText(/2026-02-16/)).not.toBeInTheDocument();
    // briefing-3: nothing says how much of the memory the page read.
    expect(screen.queryByText(/Incomplete|Complete for what/)).not.toBeInTheDocument();
    // briefing-4: nothing to mark as seen, and no way back to where the person was.
    expect(screen.queryByRole('button', { name: /seen/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/left off/i)).not.toBeInTheDocument();
  });

  it('says of each vault only its name and how many notes it holds', async () => {
    renderApp(client(), '/atlas');
    const tree = await screen.findByRole('tree', { name: 'Vaults you can read' });
    await within(tree).findByRole('treeitem', { name: /^team\/harbor, / });
    // To reach yesterday's correction from here, a person picks the vault, then a folder,
    // then a note, with no sign of which one holds it.
    expect(
      within(tree)
        .getAllByRole('treeitem')
        .map((item) => item.getAttribute('aria-label')),
    ).toEqual([
      'agent/scout, 0 notes',
      'org, 0 notes',
      'person/alice, 1 note',
      'team/harbor, 3 notes',
    ]);
  });
});
