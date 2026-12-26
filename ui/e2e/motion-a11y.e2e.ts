// Reduced motion (design spec 10) and an axe-core WCAG 2.2 AA check of every view and
// overlay, in light and dark (design spec 3.6, 11).

import type { Locator, Page } from '@playwright/test';

import {
  type World,
  accessibilityFaults,
  expect,
  expectAccessible,
  newContext,
  open,
  settled,
  test,
} from './support/test.ts';
import { HANDBOOK } from './support/vaults.ts';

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

  /** The keyboard map as it opens, fading in ten times as slowly. */
  async function openSlowly(page: Page, world: World) {
    // Not with DevTools' Animation.setPlaybackRate: a transition that starts as the rate
    // changes is then given a start many seconds ahead.
    await page.addInitScript(() => {
      window.addEventListener('animationstart', (event) => {
        for (const one of (event.target as Element).getAnimations()) one.updatePlaybackRate(0.1);
      });
    });
    await open(page, world.alice, '/status');
    await page.getByRole('heading', { level: 1 }).focus();
    await page.keyboard.press('?');
    const map = page.getByRole('dialog', { name: 'Keyboard map' });
    await expect(map).toBeVisible();
    return map;
  }
  const opacity = (map: Locator) => map.evaluate((e) => Number(getComputedStyle(e).opacity));

  test('an overlay that fades in slowly is scanned once it is there', async ({ page, world }) => {
    const map = await openSlowly(page, world);
    expect(await opacity(map), 'still fading in').toBeLessThan(1);
    expect(await accessibilityFaults(page, 'the keyboard map, slowed')).toEqual([]);
    expect(await opacity(map)).toBe(1);
  });

  test('a contrast fault in an overlay that fades in slowly is found, and it alone', async ({
    page,
    world,
  }) => {
    const map = await openSlowly(page, world);
    await map.evaluate((e) => {
      const planted = document.createElement('p');
      planted.id = 'planted';
      planted.textContent = 'Words that are too faint to read';
      // About 2:1 on the light surface.
      planted.style.color = '#b0b0b0';
      e.append(planted);
    });
    expect(await opacity(map), 'still fading in').toBeLessThan(1);
    expect(await accessibilityFaults(page, 'the keyboard map with a fault')).toEqual([
      expect.stringMatching(/^color-contrast .*\n +#planted$/),
    ]);
  });

  test('a scan waits for what ends, and not for an endless animation', async ({ page, world }) => {
    await open(page, world.alice, '/status');
    const heading = page.getByRole('heading', { level: 1 });
    await heading.evaluate((e) => {
      e.animate({ opacity: [1, 0.9] }, { duration: 60_000, iterations: Infinity });
    });
    await settled(page, 'an endless animation', 1000);
    await heading.evaluate((e) => {
      e.style.transition = 'color 60s';
      // The style it changes from has to be computed once.
      getComputedStyle(e).getPropertyValue('color');
      e.style.color = 'gray';
    });
    await expect(settled(page, 'a long fade', 300)).rejects.toThrow(
      /still moving after 300 ms, before axe on a long fade[^]*transition of color \(running\) on <h1/,
    );
  });

  test('the connections of a note, which a script fades in, are scanned at rest', async ({
    page,
    world,
  }) => {
    // Holds the page's frames back, so that the fade stands still for as long as it takes.
    await page.addInitScript(() => {
      const next = window.requestAnimationFrame.bind(window);
      let held: FrameRequestCallback[] | null = null;
      window.requestAnimationFrame = (frame) => (held ? held.push(frame) : next(frame));
      window.addEventListener('test:hold', () => {
        held = [];
      });
      window.addEventListener('test:release', () => {
        held?.forEach(next);
        held = null;
      });
    });
    const tell = (name: string) =>
      page.evaluate((n) => window.dispatchEvent(new Event(n)), `test:${name}`);
    await open(page, world.alice, `/atlas?vault=${HANDBOOK.vault}&note=${HANDBOOK.path}`);
    const button = page.getByRole('button', { name: 'Subgraph', exact: true });
    await expect(button).toBeVisible();
    const graph = page.getByRole('region', { name: 'Selected note connections' });
    await tell('hold');
    await button.press('Enter');
    await expect(graph).toBeAttached();
    await expect(settled(page, 'connections', 1000)).rejects.toThrow(
      /--labels at 0 on <section class=\\?"local-graph/,
    );
    await tell('release');
    expect(await accessibilityFaults(page, 'the connections of a note')).toEqual([]);
    // They fade out the same way.
    await tell('hold');
    await graph.getByRole('button', { name: '← Atlas' }).press('Enter');
    await expect(graph).toHaveAttribute('data-closing', 'true');
    // Its first frame reads as full sight when it is drawn within the clock's own step.
    await graph.evaluate((e) => {
      e.style.setProperty('--labels', '1');
    });
    await expect(settled(page, 'connections that close', 1000)).rejects.toThrow(
      /--labels at 1 on <section class=\\?"local-graph/,
    );
    await tell('release');
    await settled(page, 'the map again');
    await expect(graph).toBeHidden();
  });
});
