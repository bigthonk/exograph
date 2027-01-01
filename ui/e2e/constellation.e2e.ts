import { chromium } from '@playwright/test';
import { expect, test, newContext, open, expectAccessible } from './support/test.ts';
import { HANDBOOK } from './support/vaults.ts';

test('Constellation follows the loaded graph and keeps the selected note across skins', async ({
  page,
  world,
}) => {
  await open(page, world.alice);
  const skin = page.getByLabel('Atlas skin');
  await expect(skin).toHaveValue('constellation');
  const search = page.getByRole('searchbox', { name: 'Search loaded memory' });
  await expectAccessible(page, 'Constellation');
  await search.fill(HANDBOOK.path);
  const result = page.getByRole('button', { name: /Deploy policy/ });
  await expect(result.first()).toBeVisible();
  await search.press('Enter');
  await expect(page.getByRole('heading', { name: HANDBOOK.title })).toBeVisible();
  await expect(page.getByRole('button', { name: /Open in Inspector/ })).toBeVisible();
  await page.reload();
  await expect(skin).toHaveValue('constellation');
  await expect(page.getByRole('heading', { name: HANDBOOK.title })).toBeVisible();
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(page.getByRole('button', { name: 'Replay', exact: true })).toHaveCount(0);
  await skin.selectOption('classic');
  await expect(page.getByRole('tree', { name: 'Vaults you can read' })).toBeVisible();
  await page.reload();
  await expect(skin).toHaveValue('classic');
  await skin.selectOption('constellation');
  await expect(page.getByRole('heading', { name: HANDBOOK.title })).toBeVisible();
  expect(new URL(page.url()).searchParams.get('note')).toBe(HANDBOOK.path);
});
test('Constellation scales text and keeps the graph controls visible at a large browser font', async ({
  world,
}) => {
  const browser = await chromium.launch({ args: ['--blink-settings=defaultFontSize=24'] });
  try {
    const context = await newContext(browser, { viewport: { width: 1280, height: 800 } });
    const page = await context.newPage();
    await open(page, world.alice);
    await expect(page.getByLabel('Atlas skin')).toHaveValue('constellation');
    const description = page.locator('.sky-detail p').first();
    await expect(description).toBeVisible();
    await expect(description).toHaveCSS('font-size', '22.5px');
    for (const width of [1280, 390, 320]) {
      await page.setViewportSize({ width, height: 844 });
      await expect(page.getByRole('button', { name: 'Fit', exact: true })).toBeVisible();
      expect(
        await page.locator('.sky-map').evaluate((el) => {
          const box = el.getBoundingClientRect();
          return (
            [...el.querySelectorAll('button')].every((b) => {
              const rect = b.getBoundingClientRect();
              return rect.left >= box.left - 1 && rect.right <= box.right + 1;
            }) && document.documentElement.scrollWidth <= window.innerWidth
          );
        }),
      ).toBe(true);
    }
  } finally {
    await browser.close();
  }
});
