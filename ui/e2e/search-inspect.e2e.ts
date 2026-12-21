// Cmd+K to the Inspector, faceted Search, and line-level provenance (design spec 5,
// 8.2 and 8.3), against the real server's search, read and links.

import { expect, open, test } from './support/test.ts';
import { inspectorLoadsNotes, needs, searchListsHits } from './support/features.ts';
import { AI_LINES, HANDBOOK } from './support/vaults.ts';

test.describe('Cmd+K, Search and the Inspector', () => {
  test('Cmd+K finds a note line as it is typed, and Enter opens it in the Inspector', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/atlas');
    await page.keyboard.press('ControlOrMeta+k');
    const input = page.getByRole('combobox', { name: 'Search commands, views and notes' });
    await expect(input).toBeFocused();
    await input.fill('Thursday afternoons');
    const commands = page.getByRole('listbox', { name: 'Commands' });
    // Typed: "Search for ..." first, then live note hits.
    await expect(commands.getByRole('option', { name: /Search for/ })).toBeVisible();
    const hit = commands.getByRole('option', { name: new RegExp(HANDBOOK.title) });
    const live = await hit.waitFor({ timeout: 8_000 }).then(
      () => true,
      () => false,
    );
    needs(live, 'search', 'live note hits in the command palette (design spec 5)');
    await expect(hit).toContainText('org');
    // Arrow to the hit and run it.
    for (let i = 0; i < 10 && (await hit.getAttribute('aria-selected')) !== 'true'; i++) {
      await page.keyboard.press('ArrowDown');
    }
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/inspect\?vault=org&note=handbook%2Fdeploy-policy\.md/);
    const loaded = await inspectorLoadsNotes(page, world.alice, HANDBOOK.vault, HANDBOOK.path);
    needs(loaded, 'inspector', 'the Inspector view loading a note (design spec 8.3)');
    await expect(page.getByRole('listbox').first()).toContainText(HANDBOOK.line);
  });

  test('Search lists hits with provenance, filters by prov:inferred, and Enter opens the hit', async ({
    page,
    world,
  }) => {
    needs(
      await searchListsHits(page, world.alice, 'Kestrelquill'),
      'search',
      'the faceted Search view (design spec 8.2)',
    );
    const main = page.getByRole('main');
    await expect(
      main.getByRole('link', { name: /Vendor shortlist|vendor-shortlist/ }).first(),
    ).toBeVisible();
    await page.goto(world.alice.link('/search?q=Kestrelquill&prov=inferred'));
    await expect(main.getByText('inferred').first()).toBeVisible();
    await expect(main.getByText(/Filtered in this view from \d+ hits/)).toBeVisible();
    await main
      .getByRole('link', { name: /Vendor shortlist|vendor-shortlist/ })
      .first()
      .focus();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/inspect\?vault=person%2Falice&note=vendor-shortlist\.md/);
  });

  test('the Inspector shows the lineage of an AI line: who, for whom, on what evidence, when', async ({
    page,
    world,
  }) => {
    needs(
      await inspectorLoadsNotes(page, world.alice, 'person/alice', 'vendor-shortlist.md'),
      'inspector',
      'the Inspector view loading a note (design spec 8.3)',
    );
    const lines = page.getByRole('listbox').first();
    await expect(
      page.getByText('Select a line to see who wrote it, on what evidence, and what replaced it.'),
    ).toBeVisible();
    await lines.focus();
    await page.keyboard.press('j');
    const option = lines.getByRole('option', { name: new RegExp(AI_LINES.vendor) });
    await expect(option).toHaveAttribute('aria-selected', 'true');
    await expect(option).toContainText('inferred');
    await expect(page).toHaveURL(/line=[0-9a-f]{12}/);
    for (const heading of ['Author', 'Evidence', 'Time', 'Replacement', 'Cited by']) {
      await expect(page.getByRole('heading', { name: heading })).toBeVisible();
    }
    const author = page.getByRole('region', { name: 'Author' });
    await expect(author).toContainText('agent:alice-assistant');
    await expect(author).toContainText('person:alice');
    await expect(author).toContainText(/AI/);
    await expect(page.getByRole('region', { name: 'Evidence' })).toContainText(
      'Vendor call 2026-12-04',
    );
    // Superseding is offered on an #inferred line of a writable vault.
    await expect(page.getByRole('button', { name: 'Supersede' })).toBeVisible();
  });
});
