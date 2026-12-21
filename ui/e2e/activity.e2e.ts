// Agent Activity (issue 34 M3; design spec 8.5 and 16): the AI writes into the vaults the
// person reads, newest first, with the lines each wrote, filtered from the URL, read from
// the real server's GET /api/activity.
//
// The fixture's agent, alice-assistant acting for alice, wrote two notes through MCP:
// person/alice vendor-shortlist.md (one #inferred line) and org handbook/release-train.md
// (a #hunch line and an #inferred line). alice reads both vaults; bob reads org only.

import type { Page } from '@playwright/test';

import { AI_LINES } from './support/vaults.ts';
import { expect, open, test } from './support/test.ts';

const ACTOR = 'agent:alice-assistant';

/** The write rows of the Agent writes list, each named "<actor> wrote to <note>". */
function writes(page: Page) {
  return page.getByRole('list', { name: 'Agent writes' }).getByRole('article');
}

test.describe('Agent Activity', () => {
  test('lists the AI writes of every readable vault with their lines, and filters them from the URL', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/activity');
    await expect(page.getByRole('heading', { level: 1, name: 'Activity' })).toBeVisible();
    const vendor = page.getByRole('article', { name: `${ACTOR} wrote to vendor-shortlist.md` });
    const train = page.getByRole('article', {
      name: `${ACTOR} wrote to handbook/release-train.md`,
    });
    await expect(vendor).toContainText(AI_LINES.vendor);
    await expect(train).toContainText(AI_LINES.train);
    await expect(train).toContainText(AI_LINES.rollbacks);
    await expect(writes(page)).toHaveCount(2);
    // The page shows what the route answers, write for write.
    const { status, body } = await world.alice.get('activity');
    expect(status).toBe(200);
    const listed = (body as { writes: Array<{ note: string; lines: unknown[] }> }).writes;
    expect(listed.map((w) => w.note).sort()).toEqual([
      'handbook/release-train.md',
      'vendor-shortlist.md',
    ]);
    // In the route's order, which is newest first.
    const shown = await writes(page).evaluateAll((rows) =>
      rows.map((row) => row.getAttribute('aria-label') ?? ''),
    );
    expect(shown).toEqual(listed.map((w) => `${ACTOR} wrote to ${w.note}`));

    // Filters live in the URL: one tag keeps the writes with such a line, and only it.
    await open(page, world.alice, '/activity?prov=hunch');
    await expect(writes(page)).toHaveCount(1);
    await expect(train).toContainText(AI_LINES.train);
    await expect(train).not.toContainText(AI_LINES.rollbacks);
    await open(page, world.alice, `/activity?vault=${encodeURIComponent('person/alice')}`);
    await expect(writes(page)).toHaveCount(1);
    await expect(vendor).toBeVisible();
    await open(page, world.alice, '/activity?agent=nobody');
    await expect(page.getByText('No agent writes match these filters.')).toBeVisible();

    // A line opens in the Inspector.
    await open(page, world.alice, `/activity?vault=${encodeURIComponent('person/alice')}`);
    await vendor.getByRole('link', { name: new RegExp(AI_LINES.vendor) }).click();
    await expect(page).toHaveURL(/\/inspect\?vault=person%2Falice&note=vendor-shortlist\.md/);
    await expect(page.getByRole('heading', { level: 1, name: 'Inspector' })).toBeVisible();
  });

  test('bob sees the agent’s write to a vault he reads, and nothing of the one he does not', async ({
    page,
    world,
  }) => {
    await open(page, world.bob, '/activity');
    await expect(
      page.getByRole('article', { name: `${ACTOR} wrote to handbook/release-train.md` }),
    ).toContainText(AI_LINES.train);
    await expect(writes(page)).toHaveCount(1);
    await expect(page.getByRole('main')).not.toContainText('vendor-shortlist');
    await expect(page.getByRole('main')).not.toContainText(AI_LINES.vendor);
    // The route answers alike, and a vault bob cannot read is one that does not exist.
    const hidden = await world.bob.get('activity', { vault: 'person/alice' });
    const none = await world.bob.get('activity', { vault: 'person/nobody' });
    expect(hidden.status).toBe(404);
    expect(JSON.stringify(hidden.body).replaceAll('person/alice', 'X')).toBe(
      JSON.stringify(none.body).replaceAll('person/nobody', 'X'),
    );
  });
});
