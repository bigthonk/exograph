// One person's way through the app (issue 387): from a search to a line, its place on the
// map and back, without losing what they were looking at. By pointer with the browser's
// Back, by keyboard alone, and on a narrow display.

import type { Page } from '@playwright/test';

import { expect, open, test } from './support/test.ts';
import { HANDBOOK } from './support/vaults.ts';

const NOTE = `vault=${HANDBOOK.vault}&note=${encodeURIComponent(HANDBOOK.path)}`;

/** The handbook note is the one selected on the Atlas: its row in the tree. */
function onTheMap(page: Page) {
  return page
    .getByRole('tree', { name: 'Vaults you can read' })
    .getByRole('treeitem', { name: new RegExp(`^${HANDBOOK.title}`), selected: true });
}

function heading(page: Page, name: string) {
  return page.getByRole('heading', { level: 1, name });
}

/** The page's path and query, without the origin. */
function address(page: Page) {
  const { pathname, search } = new URL(page.url());
  return pathname + search;
}

test.describe('one note across the views', () => {
  test('the sidebar keeps the note, and Back returns through every step', async ({
    page,
    world,
  }) => {
    const views = page.getByRole('navigation', { name: 'Views' });
    const line = page.getByRole('option', { name: new RegExp(HANDBOOK.line) });
    await open(page, world.alice, '/search?q=Thursday');
    await page
      .getByRole('main')
      .getByRole('link', { name: new RegExp(HANDBOOK.line) })
      .first()
      .click();
    await expect(line).toBeVisible();
    const inspected = address(page);
    expect(inspected).toContain(`/inspect?${NOTE}`);

    await views.getByRole('link', { name: 'Atlas' }).click();
    await expect(onTheMap(page)).toBeVisible();
    const mapped = address(page);
    expect(mapped).toBe(inspected.replace('/inspect', '/atlas'));
    // Status has no selection of its own, and does not lose it either.
    await views.getByRole('link', { name: 'Status' }).click();
    await expect(heading(page, 'Status')).toBeVisible();
    expect(address(page)).toBe('/status');
    await views.getByRole('link', { name: 'Inspector' }).click();
    await expect(line).toBeVisible();
    expect(address(page)).toBe(inspected);

    await page.goBack();
    await expect(heading(page, 'Status')).toBeFocused();
    await page.goBack();
    await expect(onTheMap(page)).toBeVisible();
    expect(address(page)).toBe(mapped);
    await page.goBack();
    await expect(line).toBeVisible();
    expect(address(page)).toBe(inspected);
    await page.goBack();
    await expect(page.getByRole('textbox', { name: 'Search notes, code and history' })).toHaveValue(
      'Thursday',
    );
    await page.goForward();
    await expect(line).toBeVisible();
  });

  test('by keyboard alone, from the first page to a line, its evidence and its place on the map', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/');
    await expect(heading(page, 'Atlas')).toBeVisible();
    await page.keyboard.press('/');
    const palette = page.getByRole('combobox', { name: 'Search commands, views and notes' });
    await expect(palette).toBeFocused();
    await page.keyboard.type('Thursday afternoons');
    const hit = page
      .getByRole('listbox', { name: 'Commands' })
      .getByRole('option', { name: new RegExp(HANDBOOK.line) });
    await expect(hit).toBeVisible();
    for (let i = 0; i < 10 && (await hit.getAttribute('aria-selected')) !== 'true'; i++) {
      await page.keyboard.press('ArrowDown');
    }
    await page.keyboard.press('Enter');
    await expect(heading(page, 'Inspector')).toBeFocused();
    await expect(page).toHaveURL(new RegExp(`/inspect\\?${NOTE.replace(/[.]/g, '\\.')}`));
    await expect(page.getByRole('option', { name: new RegExp(HANDBOOK.line) })).toBeVisible();

    await page.keyboard.press('g');
    await page.keyboard.press('a');
    await expect(onTheMap(page)).toBeVisible();
    // The palette's own "Inspector" keeps the note too.
    await page.keyboard.press('ControlOrMeta+k');
    await expect(palette).toBeFocused();
    await page.keyboard.type('inspector');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('option', { name: new RegExp(HANDBOOK.line) })).toBeVisible();
    // The browser's own Back key belongs to its window, which a headless one has not.
    await page.goBack();
    await expect(onTheMap(page)).toBeVisible();
  });
});

test.describe('on a narrow display', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('every view is in reach, its tab in sight, and nothing spills sideways', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, `/inspect?${NOTE}`);
    const tabs = page.getByRole('navigation', { name: 'Views' });
    await expect(tabs).toHaveCount(1);
    // By key, so the bar is not scrolled by the press itself.
    for (const [key, title] of [
      ['t', 'Status'],
      ['a', 'Atlas'],
      ['r', 'Review'],
      ['s', 'Search'],
      ['y', 'Activity'],
      ['i', 'Inspector'],
    ] as const) {
      await page.locator('#main').focus();
      await page.keyboard.press('g');
      await page.keyboard.press(key);
      await expect(heading(page, title)).toBeVisible();
      const tab = tabs.getByRole('link', { name: title });
      await expect(tab).toHaveAttribute('aria-current', 'page');
      await expect(tab, `the ${title} tab is in sight`).toBeInViewport({ ratio: 0.95 });
      const spill = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(spill, `${title} is no wider than the screen`).toBeLessThanOrEqual(0);
    }
    await expect(page).toHaveURL(new RegExp(`/inspect\\?${NOTE.replace(/[.]/g, '\\.')}`));
    // And by the tab itself, then Back. The tree is folded away here: the note's panel
    // says which one is selected.
    await tabs.getByRole('link', { name: 'Atlas' }).click();
    await expect(page.getByRole('heading', { level: 2, name: HANDBOOK.title })).toBeVisible();
    await page.goBack();
    await expect(page.getByRole('option', { name: new RegExp(HANDBOOK.line) })).toBeVisible();
  });
});
