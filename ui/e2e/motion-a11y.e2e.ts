// Reduced motion (design spec 10) and an axe-core WCAG 2.2 AA check of every view and
// overlay, in light and dark (design spec 3.6, 11).

import type { Page } from '@playwright/test';

import { expect, expectAccessible, newContext, open, test } from './support/test.ts';

const DURATIONS = ['--duration-fast', '--duration-base', '--duration-slow', '--duration-live'];

/** The motion tokens in milliseconds, as the page resolves them. */
function durations(page: Page) {
  return page.evaluate(
    (names) =>
      names.map((n) => {
        const v = getComputedStyle(document.documentElement).getPropertyValue(n).trim();
        return v.endsWith('ms') ? Number.parseFloat(v) : Number.parseFloat(v) * 1000;
      }),
    DURATIONS,
  );
}

/** Every transition and animation running on the page, as [selector-ish, duration]. */
function moving(page: Page) {
  return page.evaluate(() => {
    const out: string[] = [];
    for (const el of document.querySelectorAll('*')) {
      const s = getComputedStyle(el);
      const t = s.transitionDuration.split(',').some((d) => Number.parseFloat(d) > 0);
      const a =
        s.animationName !== 'none' &&
        s.animationDuration.split(',').some((d) => Number.parseFloat(d) > 0);
      if (t || a) out.push(`${el.tagName.toLowerCase()}.${el.className.slice(0, 40)}`);
    }
    return out;
  });
}

test.describe('reduced motion', () => {
  test('the system setting sets every duration to 0 and nothing on any view moves', async ({
    browser,
    world,
  }) => {
    const context = await newContext(browser, { reducedMotion: 'reduce' });
    const page = await context.newPage();
    for (const path of [
      '/atlas',
      '/briefing',
      '/search',
      '/inspect',
      '/activity',
      '/review',
      '/status',
    ]) {
      await open(page, world.alice, path);
      await page.waitForTimeout(400);
      expect(await durations(page)).toEqual([0, 0, 0, 0]);
      expect(await moving(page), `moving on ${path}`).toEqual([]);
    }
    // The palette appears without a transition.
    await page.keyboard.press('ControlOrMeta+k');
    await expect(page.getByRole('dialog', { name: 'Command palette' })).toBeVisible();
    expect(await moving(page)).toEqual([]);
    await context.close();
  });

  test('the Motion switch reduces motion when the system does not, and is remembered', async ({
    page,
    world,
  }) => {
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await open(page, world.alice, '/status');
    expect(await durations(page)).toEqual([120, 200, 320, 480]);
    await page.getByRole('heading', { level: 1 }).focus();
    await page.keyboard.press('?');
    const map = page.getByRole('dialog', { name: 'Keyboard map' });
    await map.getByRole('combobox', { name: 'Motion' }).selectOption('reduce');
    await page.keyboard.press('Escape');
    await expect(page.locator('html')).toHaveAttribute('data-motion', 'reduce');
    expect(await durations(page)).toEqual([0, 0, 0, 0]);
    await expect
      .poll(() => page.evaluate(() => localStorage.getItem('exograph.motion')))
      .toBe('reduce');
    await page.reload();
    await expect(page.locator('html')).toHaveAttribute('data-motion', 'reduce');
    await page.evaluate(() => {
      localStorage.removeItem('exograph.motion');
    });
  });
});

test.describe('axe-core, WCAG 2.2 AA', () => {
  for (const theme of ['light', 'dark'] as const) {
    test(`every view and overlay passes in the ${theme} theme`, async ({ browser, world }) => {
      const context = await newContext(browser, {
        colorScheme: theme,
        viewport: { width: 1440, height: 900 },
      });
      const page = await context.newPage();
      for (const [path, heading] of [
        ['/atlas', 'Atlas'],
        ['/briefing', 'Briefing'],
        ['/search', 'Search'],
        ['/inspect', 'Inspector'],
        ['/activity', 'Activity'],
        ['/review', 'Review'],
        ['/status', 'Status'],
      ] as const) {
        await open(page, world.alice, path);
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
        await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
        await page.waitForTimeout(800);
        await expectAccessible(page, `${path} (${theme})`);
      }
      // Overlays: the palette with a query, the keyboard map, the trace drawer, a composer.
      await open(page, world.alice, '/atlas');
      await page.keyboard.press('ControlOrMeta+k');
      await page.getByRole('combobox', { name: 'Search commands, views and notes' }).fill('re');
      await expectAccessible(page, `the palette (${theme})`);
      await page.keyboard.press('Escape');
      await page.getByRole('heading', { level: 1 }).focus();
      await page.keyboard.press('?');
      await expect(page.getByRole('dialog', { name: 'Keyboard map' })).toBeVisible();
      await expectAccessible(page, `the keyboard map (${theme})`);
      await page.keyboard.press('Escape');
      await page.locator('[data-trace-drawer] button').first().click();
      await expect(page.locator('[data-trace-drawer="open"]')).toBeVisible();
      await expectAccessible(page, `the trace drawer (${theme})`);
      await open(page, world.alice, '/review');
      await page
        .getByRole('button', { name: /^(Endorse|Supersede|Correct)$/ })
        .first()
        .click();
      await expect(page.getByRole('dialog')).toBeVisible();
      await page.waitForTimeout(400);
      await expectAccessible(page, `a composer (${theme})`);
      await page.keyboard.press('Escape');
      // Sign-in, in a tab without the token.
      const fresh = await context.newPage();
      await fresh.goto(`${world.alice.origin}/atlas`);
      await expect(fresh.getByRole('textbox')).toBeVisible();
      await expectAccessible(fresh, `sign-in (${theme})`);
      await context.close();
    });
  }
});
