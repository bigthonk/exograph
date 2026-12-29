// The part of a row that says whether its line still stands is fetched apart from the
// panel (issue 1374). When it cannot be fetched, the row says so, and the panel is as
// usable as before: the definition, its text, the references and the linked lines.

import { screen, waitFor, within } from '@testing-library/react';
import { beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { graphClient, quietCanvas, renderApp } from '../test-helpers';
import type { Graph } from '../types';
import { anchor, codeServer, REPO } from './test-server';

// As when the file is not served: a network that went, or a build that was replaced.
vi.mock('./RowStanding', () => {
  throw new Error('Failed to fetch dynamically imported module');
});

const NO_NOTES: Graph = {
  vaults: [{ id: 'eng', notes: 0 }],
  reefs: [],
  edges: [],
  ticks: [],
  more: false,
};
const DISCOUNT = 'src/pricing/rules/discount.rs';
const SYMBOL = `/atlas?${new URLSearchParams({ repo: REPO, path: DISCOUNT, symbol: 'bulk_discount' }).toString()}`;

beforeAll(() => import('../AtlasPage'), 30_000);
beforeEach(quietCanvas);

it('says that the part could not be loaded, and keeps the rest of the panel', async () => {
  const server = codeServer();
  // One line cites the symbol twice, and the two comparisons differ.
  const since = anchor('twice.md', DISCOUNT, 'bulk_discount');
  if (since.drift) since.drift.drift = 'changed';
  server.links = [
    anchor('pricing.md', DISCOUNT, 'bulk_discount'),
    anchor('twice.md', DISCOUNT, 'bulk_discount'),
    since,
  ];
  const client = graphClient({ answer: () => NO_NOTES });
  const calls: Array<{ tool: string; args: Record<string, unknown> }> = [];
  client.call = (tool, args) => {
    calls.push({ tool, args });
    return Promise.resolve().then(() => server.answer(tool, args));
  };
  renderApp(client, SYMBOL);

  const panel = await waitFor(() => {
    const aside = screen
      .queryAllByRole('complementary')
      .find((el) => el.getAttribute('aria-labelledby') === 'atlas-code-details');
    if (!aside) throw new Error('no details panel');
    return aside;
  });
  const linked = await within(panel).findByRole('region', { name: 'Linked notes' });
  const link = await within(linked).findByRole('link', { name: 'pricing' });
  const row = link.closest('li');
  if (!row) throw new Error('no row');
  expect(
    await within(row).findByText(
      'This part of the page could not be loaded. Load the page again to try once more. Whether a newer line replaces this one is not known.',
    ),
  ).toBeVisible();
  // Unknown, and not "none": nothing was asked.
  expect(row).not.toHaveTextContent(/No newer line replaces it|Current since|Checking/);
  expect(calls.filter((c) => c.tool === 'read' && c.args['note'] !== undefined)).toHaveLength(0);
  // What `links` gave of the comparison needs no reading: it is said all the same.
  const twice = (await within(linked).findByRole('link', { name: 'twice' })).closest('li');
  expect(twice).toHaveTextContent(
    'This line cites this file more than once, and the comparisons differ. Open the line to see each.',
  );
  expect(twice).toHaveTextContent('Whether a newer line replaces this one is not known.');
  expect(twice?.querySelector('[data-drift]')).toBeNull();
  // The line itself, its words and what the anchor compares are there as before.
  expect(within(row).getByText('What pricing.md says')).toBeVisible();
  expect(row.querySelector('[data-drift]')).not.toBeNull();
  expect(within(panel).getByRole('heading', { level: 3, name: 'bulk_discount' })).toBeVisible();
  expect(await within(panel).findByRole('region', { name: 'Definition' })).toBeVisible();
  expect(within(panel).getByRole('region', { name: 'References in the code' })).toBeVisible();
});
