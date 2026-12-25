// Cmd+K to the Inspector, faceted Search, and line-level provenance (design spec 5,
// 8.2 and 8.3), against the real server's search, read and links.

import { answered, StdioAgent } from './support/exograph.ts';
import { expect, open, test } from './support/test.ts';
import { AI_LINES, DEFECT, HANDBOOK } from './support/vaults.ts';

test.describe('Cmd+K, Search and the Inspector', () => {
  test('the first and last of seven open tabs both answer a search', async ({
    page,
    context,
    world,
  }) => {
    // One browser and origin share the HTTP/1.1 connection pool. Keep all the
    // tabs open, including their live traces, until both searches have answered.
    await open(page, world.alice, '/search');
    const tabs = [page];
    let last = page;
    for (let i = 1; i < 7; i++) {
      last = await context.newPage();
      await open(last, world.alice, '/search');
      tabs.push(last);
    }
    for (const tab of [page, last]) {
      await tab.bringToFront();
      const main = tab.getByRole('main');
      await main.getByLabel('Search notes, code and history').fill('Thursday afternoons');
      await expect(main.getByText(HANDBOOK.line).first()).toBeVisible();
    }

    // The extra tabs must still receive new calls, even when all stay visible
    // (as in headless Chromium and side-by-side windows).
    const agent = await StdioAgent.start(world.root, 'agent:alice-assistant', 'person:alice');
    try {
      const marker = `seventabs${Date.now()}`;
      expect(answered(await agent.call('search', { query: marker, scope: ['notes'] }))).toBe(true);
      await Promise.all(
        tabs.map((tab) => expect(tab.locator('[data-trace-drawer]')).toContainText(marker)),
      );
    } finally {
      await agent.stop();
    }
  });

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
    // A hit names the note by title or path, and its vault.
    const hit = commands.getByRole('option', { name: /Deploy policy|deploy-policy/ });
    await expect(hit).toContainText('org');
    // Arrow to the hit and run it.
    for (let i = 0; i < 10 && (await hit.getAttribute('aria-selected')) !== 'true'; i++) {
      await page.keyboard.press('ArrowDown');
    }
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/inspect\?vault=org&note=handbook%2Fdeploy-policy\.md/);
    await expect(page.getByRole('heading', { level: 1, name: 'Inspector' })).toBeVisible();
    await expect(page.getByRole('listbox').first()).toContainText(HANDBOOK.line);
  });

  test('Search lists hits with provenance, filters by prov:inferred, and Enter opens the hit', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/search?q=Kestrelquill');
    const main = page.getByRole('main');
    await expect(
      main.getByRole('link', { name: /Vendor shortlist|vendor-shortlist/ }).first(),
    ).toBeVisible();
    // alice's own #stated line is a hit too, until the filter takes it out.
    const stated = main.getByRole('link', { name: /The kestrelquill contract renews in March/ });
    await expect(stated.first()).toBeVisible();
    await page.goto(world.alice.link('/search?q=Kestrelquill&prov=inferred'));
    await expect(main.getByText('inferred').first()).toBeVisible();
    await expect(main.getByText(/Filtered in this view from \d+ hits/)).toBeVisible();
    await expect(stated).toHaveCount(0);
    await main
      .getByRole('link', { name: /Vendor shortlist|vendor-shortlist/ })
      .first()
      .focus();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/\/inspect\?vault=person%2Falice&note=vendor-shortlist\.md/);
    await expect(page.getByRole('listbox').first()).toContainText(AI_LINES.vendor);
  });

  test('Search facets narrow the server’s hits: by agent, by kind, by vault, to defects', async ({
    page,
    world,
  }) => {
    const main = page.getByRole('main');
    const ai = main.getByText(AI_LINES.vendor);
    const stated = main.getByText('The kestrelquill contract renews in March');
    // With no facet, both lines: the agent's, and alice's own (written in the file, so
    // its author is not known).
    await open(page, world.alice, '/search?q=Kestrelquill');
    await expect(ai.first()).toBeVisible();
    await expect(stated.first()).toBeVisible();
    // The agent's line alone, by its name and by its kind.
    for (const facet of ['agent=alice-assistant', 'kind=ai']) {
      await page.goto(world.alice.link(`/search?q=Kestrelquill&${facet}`));
      await expect(ai.first()).toBeVisible();
      await expect(stated).toHaveCount(0);
    }
    // Neither line is in org.
    await page.goto(world.alice.link('/search?q=Kestrelquill&vault=org'));
    await expect(main.getByText('No hits for Kestrelquill.')).toBeVisible();
    // Typed in the field, a facet goes to the address and narrows the same way.
    await page.goto(world.alice.link('/search'));
    const field = main.getByLabel('Search notes, code and history');
    await field.fill('Kestrelquill by:agent:alice-assistant');
    await expect(page).toHaveURL(/agent=alice-assistant/);
    await expect(ai.first()).toBeVisible();
    await expect(stated).toHaveCount(0);
    // Defects: the root's one defect (a line with no provenance tag) stays, and a hit
    // with none goes.
    await page.goto(world.alice.link('/search?q=staging+cluster&defect=1'));
    await expect(main.getByText(DEFECT.line).first()).toBeVisible();
    await page.goto(world.alice.link('/search?q=Thursday+afternoons'));
    await expect(main.getByText(HANDBOOK.line).first()).toBeVisible();
    await page.goto(world.alice.link('/search?q=Thursday+afternoons&defect=1'));
    await expect(main.getByText(/Filtered in this view from \d+ hits/)).toBeVisible();
    await expect(main.getByText(HANDBOOK.line)).toHaveCount(0);
  });

  test('the Inspector shows the lineage of an AI line: who, for whom, on what evidence, when', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/inspect?vault=person%2Falice&note=vendor-shortlist.md');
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
