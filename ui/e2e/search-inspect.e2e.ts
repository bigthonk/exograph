// Cmd+K to the Inspector, faceted Search, and line-level provenance (design spec 5,
// 8.2 and 8.3), against the real server's search, read and links.

import type { Locator } from '@playwright/test';

import {
  StdioAgent,
  answered,
  removeRoot,
  run,
  startUi,
  tempRoot,
  type UiServer,
} from './support/exograph.ts';
import { expect, expectAccessible, newContext, open, test } from './support/test.ts';
import { AI_LINES, DEFECT, HANDBOOK } from './support/vaults.ts';

/** Whether the last `word` of a row is in sight: drawn, with nothing that cuts it off or lies over it. */
const wordInSight = (row: Locator, word: string) =>
  row.evaluate((node, wanted) => {
    const texts = document.createTreeWalker(node, NodeFilter.SHOW_TEXT);
    while (texts.nextNode()) {
      const text = texts.currentNode;
      const start = text.textContent?.lastIndexOf(wanted) ?? -1;
      if (start < 0) continue;
      const drawn = { opacityProperty: true, visibilityProperty: true };
      if (!text.parentElement?.checkVisibility(drawn)) return false;
      const range = document.createRange();
      range.setStart(text, start);
      range.setEnd(text, start + wanted.length);
      const { left, right, top, bottom } = range.getBoundingClientRect();
      return [left + 1, (left + right) / 2, right - 1].every((x) => {
        const at = document.elementFromPoint(x, (top + bottom) / 2);
        return at !== null && at === text.parentElement;
      });
    }
    return false;
  }, word);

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
    // A sixth stream would take the last connection. The other two tabs
    // should say that they check for calls instead.
    await expect
      .poll(async () => {
        const states = await Promise.all(
          tabs.map((tab) => tab.locator('[data-trace-drawer]').textContent()),
        );
        return states.filter((text) => text?.includes('Checking every second')).length;
      })
      .toBe(2);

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

  test('Cmd+K shows on phones and wide windows the words that tell the lines of a note apart', async ({
    page,
    playwright,
  }) => {
    const root = tempRoot('palette-words');
    let ui: UiServer | undefined;
    let agent: StdioAgent | undefined;
    try {
      run(['init', '--root', root, '--name', 'alice', '--no-clients']);
      agent = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
      const at = { vault: 'person/alice', note: 'orchid.md' };
      const stated = { provenance: 'stated', unsourced: 'Alice said so' };
      const write = async (args: object) => {
        const message = await (agent as StdioAgent).call('note_append', { ...at, ...args });
        expect(answered(message), JSON.stringify(message)).toBe(true);
        return (
          message as {
            result: { structuredContent: { checksum: string; written: { line_id: string }[] } };
          }
        ).result.structuredContent;
      };
      const facts = Array.from({ length: 3 }, (_, i) => ({
        ...stated,
        category: 'fact',
        text: `Orchid fact number ${String(i + 1)} about the greenhouse rota.`,
      }));
      // A long line and its correction, which differ in their last word.
      const long =
        'Orchid opening times for the coming season, as the rota committee agreed at its meeting in the autumn and the gardeners confirmed in writing a week later, begin on';
      const first = await write({
        title: 'Orchid',
        observations: [
          { ...stated, category: 'decision', text: 'Orchid opens on Monday.' },
          { ...stated, category: 'decision', text: `${long} Wednesday.` },
          ...facts,
        ],
      });
      await write({
        expected_checksum: first.checksum,
        observations: ['Orchid opens on Tuesday.', `${long} Thursday.`].map((text, i) => ({
          ...stated,
          category: 'supersedes',
          text: `${text} Replaces [[Orchid#^${first.written[i]?.line_id ?? ''}]]`,
        })),
      });
      ui = await startUi(root, 'person:alice');
      for (const [width, height] of [
        [390, 844],
        [360, 640],
        [768, 1024],
        [1440, 900],
      ] as const) {
        await test.step(`${String(width)}x${String(height)}`, async () => {
          await page.setViewportSize({ width, height });
          if (ui) await open(page, ui, '/atlas');
          await page.keyboard.press('ControlOrMeta+k');
          await page
            .getByRole('combobox', { name: 'Search commands, views and notes' })
            .fill('Orchid');
          const rows = page.getByRole('listbox', { name: 'Commands' }).getByRole('option');
          for (const word of [
            'Monday',
            'Tuesday',
            'number 1',
            'number 2',
            'number 3',
            'Wednesday',
            'Thursday',
          ]) {
            const row = rows.filter({ hasText: word });
            // The search is answered again while the index takes the last write in.
            await expect(row).toHaveCount(1);
            await row.scrollIntoViewIfNeeded();
            for (const shown of [word, 'person/alice', 'AI', 'stated'])
              expect(await wordInSight(row, shown), `${word}: ${shown}`).toBe(true);
            const top = async (words: string) =>
              (await row.getByText(words).last().boundingBox())?.y ?? NaN;
            expect(await top(word), word).toBeLessThan(await top('person/alice'));
          }
          for (const word of ['Monday', 'Wednesday']) {
            const replaced = rows.filter({ hasText: word });
            await replaced.scrollIntoViewIfNeeded();
            expect(await wordInSight(replaced, 'superseded'), word).toBe(true);
          }
          await expect(rows.filter({ hasText: 'superseded' })).toHaveCount(2);
          // Moving to a row changes the height of none, so the list stays under the pointer.
          const heights = () => rows.evaluateAll((all) => all.map((row) => row.clientHeight));
          const before = await heights();
          for (let i = 1; i < before.length; i++) {
            await page.keyboard.press('ArrowDown');
            await expect(rows.nth(i)).toHaveAttribute('aria-selected', 'true');
            expect(await heights()).toEqual(before);
          }
          await expectAccessible(page, `the palette with note hits at ${String(width)}`);
        });
      }

      // Two lines longer than the list is high, which differ in their last word: by keyboard.
      await page.setViewportSize({ width: 360, height: 640 });
      const hall = 'Lupin beds are watered by hand in the morning. '.repeat(30);
      await write({
        note: 'lupin.md',
        title: 'Garden',
        observations: ['east', 'west'].map((side) => ({
          ...stated,
          category: 'fact',
          text: `${hall}Begin in the ${side}.`,
        })),
      });
      const rows = page.getByRole('listbox', { name: 'Commands' }).getByRole('option');
      await expect(async () => {
        await open(page, ui as UiServer, '/atlas');
        await page.keyboard.press('ControlOrMeta+k');
        await page.keyboard.type('watered by hand');
        await expect(rows.filter({ hasText: 'Begin in the' })).toHaveCount(2, { timeout: 3_000 });
      }).toPass({ timeout: 30_000 });
      for (const side of ['east', 'west']) {
        const row = rows.filter({ hasText: `Begin in the ${side}` });
        for (let i = 0; i < 10 && (await row.getAttribute('aria-selected')) !== 'true'; i++)
          await page.keyboard.press('ArrowDown');
        await expect(row).toHaveAttribute('aria-selected', 'true');
        for (let i = 0; i < 10 && !(await wordInSight(row, side)); i++)
          await page.keyboard.press('PageDown');
        expect(await wordInSight(row, side), side).toBe(true);
        await expect(row).toHaveAttribute('aria-selected', 'true');
      }

      // Enlarged text, in words that each take a line: they differ on the fourth.
      const wide = ['WWWWWWWWWWWW', 'MWWWWWWWWWWW'];
      await write({
        note: 'wide.md',
        title: 'Signs',
        observations: wide.map((last) => ({
          ...stated,
          category: 'fact',
          text: `WW WWWWWWWWWWWW WW ${last}`,
        })),
      });
      const enlarged = await playwright.chromium.launch({
        args: ['--blink-settings=minimumFontSize=18'],
      });
      try {
        const context = await newContext(enlarged, { viewport: { width: 360, height: 640 } });
        const large = await context.newPage();
        const signs = large
          .getByRole('listbox', { name: 'Commands' })
          .getByRole('option')
          .filter({ hasText: 'WW WWWWWWWWWWWW WW' });
        await expect(async () => {
          await open(large, ui as UiServer, '/atlas');
          await large.keyboard.press('ControlOrMeta+k');
          await large.keyboard.type('WWWWWWWWWWWW');
          await expect(signs).toHaveCount(2, { timeout: 3_000 });
        }).toPass({ timeout: 30_000 });
        for (const last of wide) {
          const row = signs.filter(
            last.startsWith('M') ? { hasText: last } : { hasNotText: 'MWWW' },
          );
          await row.scrollIntoViewIfNeeded();
          expect(await wordInSight(row, last), last).toBe(true);
        }
      } finally {
        await enlarged.close();
      }
    } finally {
      await agent?.stop();
      await ui?.stop();
      removeRoot(root);
    }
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
