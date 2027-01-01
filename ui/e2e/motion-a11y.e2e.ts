// Reduced motion (design spec 10) and an axe-core WCAG 2.2 AA check of every view and
// overlay, in light and dark (design spec 3.6, 11).

import { chromium, type Locator, type Page } from '@playwright/test';

import {
  type World,
  accessibilityFaults,
  expect,
  expectAccessible,
  newContext,
  open,
  settled,
  test,
} from './support/classic.ts';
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

/** Median computed font-size (in px) of visible text nodes on the page. */
function medianVisibleFontSize(page: Page): Promise<number> {
  return page.evaluate(() => {
    const sizes: number[] = [];
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent?.trim()) continue;
      const el = node.parentElement;
      if (!el) continue;
      const style = getComputedStyle(el);
      if (style.display === 'none' || style.visibility === 'hidden') continue;
      const rect = el.getBoundingClientRect();
      if (rect.width <= 1 || rect.height <= 1) continue;
      const px = Number.parseFloat(style.fontSize);
      if (Number.isFinite(px) && px > 0) sizes.push(px);
    }
    sizes.sort((a, b) => a - b);
    const mid = Math.floor(sizes.length / 2);
    return sizes.length % 2 === 1
      ? (sizes[mid] ?? 0)
      : ((sizes[mid - 1] ?? 0) + (sizes[mid] ?? 0)) / 2;
  });
}

test.describe('browser font size setting (issue 1552)', () => {
  /** Document, #main, nested non-exempt scroll containers, and controls stay unclipped. */
  async function expectNoHorizontalOverflow(target: Page, label: string) {
    const sizes = await target.evaluate(() => {
      const main = document.getElementById('main');
      const nestedSpill: string[] = [];
      const clippedControls: string[] = [];
      if (main) {
        for (const el of main.querySelectorAll('*')) {
          const s = getComputedStyle(el);
          if (s.display === 'none' || s.visibility === 'hidden') continue;
          const rect = el.getBoundingClientRect();
          if (rect.width <= 1 || rect.height <= 1) continue;
          // Nested horizontal scrollers outside direct code/table scroll wrappers.
          if (
            (s.overflowX === 'auto' || s.overflowX === 'scroll') &&
            !el.matches('pre, code, table, [role="table"]') &&
            !el.querySelector(':scope > table, :scope > pre, :scope > [role="table"]') &&
            el.scrollWidth > el.clientWidth + 1
          ) {
            nestedSpill.push(
              `${el.tagName.toLowerCase()}(${String(el.scrollWidth)}>${String(el.clientWidth)})`,
            );
          }
          // Non-truncating controls should not clip vertically or horizontally when text grows.
          if (
            el.matches('button, input, select') &&
            !el.classList.contains('truncate') &&
            s.textOverflow !== 'ellipsis' &&
            (el.scrollHeight > el.clientHeight + 2 ||
              (!el.matches('input') && el.scrollWidth > el.clientWidth + 2))
          ) {
            clippedControls.push(
              `${el.tagName.toLowerCase()}(${String(el.scrollWidth)}x${String(el.scrollHeight)}>${String(el.clientWidth)}x${String(el.clientHeight)})`,
            );
          }
        }
      }
      return {
        hasMain: main !== null,
        docScroll: document.documentElement.scrollWidth,
        docClient: window.innerWidth,
        mainScroll: main?.scrollWidth ?? 0,
        mainClient: main?.clientWidth ?? 0,
        nestedSpill,
        clippedControls,
      };
    });
    for (const dimension of [...sizes.nestedSpill, ...sizes.clippedControls]) {
      test.info().annotations.push({ type: 'font-overflow', description: dimension });
    }
    expect(sizes.hasMain, `${label} has #main`).toBe(true);
    expect(sizes.docScroll, `${label} document scrollWidth`).toBeLessThanOrEqual(sizes.docClient);
    expect(sizes.mainScroll, `${label} #main scrollWidth`).toBeLessThanOrEqual(sizes.mainClient);
    expect(sizes.nestedSpill, `${label} nested horizontal scrollers`).toEqual([]);
    expect(sizes.clippedControls, `${label} clipped controls`).toEqual([]);
  }

  function medianOverlayFontSize(dialog: Locator): Promise<number> {
    return dialog.evaluate((el) => {
      const textSizes: number[] = [];
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      for (let node = walker.nextNode(); node; node = walker.nextNode()) {
        if (!node.textContent?.trim() || !node.parentElement) continue;
        const rect = node.parentElement.getBoundingClientRect();
        if (rect.width <= 1 || rect.height <= 1) continue;
        textSizes.push(Number.parseFloat(getComputedStyle(node.parentElement).fontSize));
      }
      textSizes.sort((a, b) => a - b);
      const mid = Math.floor(textSizes.length / 2);
      return textSizes.length % 2 === 1
        ? (textSizes[mid] ?? 0)
        : ((textSizes[mid - 1] ?? 0) + (textSizes[mid] ?? 0)) / 2;
    });
  }

  /** Dialog fits inside all four viewport edges, scales vs baseline, and has no sideways scrollers. */
  async function expectOverlayScalesAndFits(
    dialog: Locator,
    label: string,
    basePx: number,
    minFactor: number,
  ) {
    const check = await dialog.evaluate((el) => {
      const box = el.getBoundingClientRect();
      const scrollers = [el, ...el.querySelectorAll('*')].filter((node) => {
        const s = getComputedStyle(node);
        return s.overflowX === 'auto' || s.overflowX === 'scroll' || s.overflowY === 'auto';
      });
      const spilling = scrollers
        .filter((node) => node.scrollWidth > node.clientWidth + 1)
        .map(
          (node) =>
            `${node.tagName.toLowerCase()}(${String(node.scrollWidth)}>${String(node.clientWidth)})`,
        );
      return {
        fitsViewport:
          box.left >= -1 &&
          box.right <= window.innerWidth + 1 &&
          box.top >= -1 &&
          box.bottom <= window.innerHeight + 1,
        spilling,
      };
    });
    const median = await medianOverlayFontSize(dialog);
    expect(check.fitsViewport, `${label} fits viewport`).toBe(true);
    expect(check.spilling, `${label} internal scrollers`).toEqual([]);
    expect(median, `${label} median font size (base ${String(basePx)}px)`).toBeGreaterThanOrEqual(
      basePx * minFactor,
    );
  }

  test('text grows proportionally at defaultFontSize=24 without clipping or sideways scroll', async ({
    page,
    world,
  }) => {
    // This journey scans eight pages and both overlays across three browser
    // font settings, including two full axe passes on the shared CI runners.
    test.slow();
    const views = [
      ['/briefing', 'Briefing'],
      ['/search?q=kestrel', 'Search'],
      [`/inspect?vault=${HANDBOOK.vault}&note=${HANDBOOK.path}`, 'Inspector'],
      ['/setup', 'Setup'],
      ['/atlas', 'Atlas'],
      ['/status', 'Status'],
      ['/review', 'Review'],
      ['/activity', 'Activity'],
    ] as const;

    const openReady = async (target: Page, path: string, heading: string) => {
      await open(target, world.alice, path);
      const width = target.viewportSize()?.width;
      const size = await target.evaluate(() => getComputedStyle(document.documentElement).fontSize);
      test.info().annotations.push({
        type: 'font-check',
        description: `${size} ${String(width)}px ${heading}`,
      });
      await expect(target.getByRole('heading', { level: 1, name: heading })).toBeVisible();
      if (path.startsWith('/inspect?')) {
        await expect(target.getByText('Deploy policy')).toBeVisible();
      } else if (path.startsWith('/search?')) {
        await expect(target.getByRole('main').getByRole('link').first()).toBeVisible();
      } else if (path === '/review') {
        // Compare inbox text at both sizes. The loading skeleton has a different median.
        await expect(target.getByRole('list', { name: 'Review inbox' })).toBeVisible();
      }
      await expect(target.getByRole('status').filter({ hasText: /^Loading/ })).toHaveCount(0);
      await target.evaluate(async () => {
        await document.fonts.ready;
      });
    };

    const viewports = [
      { width: 1280, height: 800 },
      { width: 390, height: 844 },
    ] as const;

    // Baseline at the default 16px browser font size for every view and both overlays at both widths.
    const baseline = new Map<string, number>();
    const overlayBaseline = new Map<string, number>();
    for (const vp of viewports) {
      await page.setViewportSize(vp);
      for (const [path, heading] of views) {
        await openReady(page, path, heading);
        baseline.set(`${String(vp.width)}:${path}`, await medianVisibleFontSize(page));
      }
      await openReady(page, '/atlas', 'Atlas');
      await page.keyboard.press('ControlOrMeta+k');
      const palette = page.getByRole('dialog', { name: 'Command palette' });
      await expect(palette).toBeVisible();
      overlayBaseline.set(`${String(vp.width)}:palette`, await medianOverlayFontSize(palette));
      await page.keyboard.press('Escape');

      await page.getByRole('heading', { level: 1 }).focus();
      await page.keyboard.press('?');
      const map = page.getByRole('dialog', { name: 'Keyboard map' });
      await expect(map).toBeVisible();
      overlayBaseline.set(`${String(vp.width)}:map`, await medianOverlayFontSize(map));
      await page.keyboard.press('Escape');
    }

    // Live stylesheet root font-size change updates a mounted Atlas canvas without touching html[style].
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.addInitScript(() => {
      const drawn: string[] = [];
      (window as unknown as { __drawnCanvasFonts?: string[] }).__drawnCanvasFonts = drawn;
      const descriptor = Object.getOwnPropertyDescriptor(
        CanvasRenderingContext2D.prototype,
        'fillText',
      );
      const orig = descriptor?.value as
        ((text: string, x: number, y: number, maxWidth?: number) => void) | undefined;
      if (!orig) return;
      CanvasRenderingContext2D.prototype.fillText = function (
        this: CanvasRenderingContext2D,
        ...args: Parameters<CanvasRenderingContext2D['fillText']>
      ) {
        drawn.push(this.font);
        Reflect.apply(orig, this, args);
      };
    });
    await page.goto('about:blank');
    await openReady(page, '/atlas', 'Atlas');
    await expect
      .poll(() =>
        page.evaluate(() =>
          ((window as unknown as { __drawnCanvasFonts?: string[] }).__drawnCanvasFonts ?? []).some(
            (f) => /\b15px\b/.test(f),
          ),
        ),
      )
      .toBe(true);
    const styleBefore = await page.evaluate(() => document.documentElement.getAttribute('style'));
    await page.evaluate(() => {
      const list = (window as unknown as { __drawnCanvasFonts?: string[] }).__drawnCanvasFonts;
      if (list) list.length = 0;
      const sheet = document.styleSheets[0];
      sheet?.insertRule(':root { font-size: 24px; }', sheet.cssRules.length);
    });
    expect(
      await page.evaluate(() => ({
        attr: document.documentElement.getAttribute('style'),
        fontSize: document.documentElement.style.fontSize,
      })),
    ).toEqual({ attr: styleBefore, fontSize: '' });
    await expect
      .poll(() =>
        page.evaluate(() =>
          ((window as unknown as { __drawnCanvasFonts?: string[] }).__drawnCanvasFonts ?? []).some(
            (f) => /\b22\.5px\b/.test(f),
          ),
        ),
      )
      .toBe(true);

    // Real Chromium started with both "Large" (20px) and "Very large" (24px) browser defaults.
    for (const [fontSize, minFactor] of [
      [20, 1.15],
      [24, 1.4],
    ] as const) {
      const scaledBrowser = await chromium.launch({
        args: [`--blink-settings=defaultFontSize=${String(fontSize)}`],
      });
      try {
        const context = await newContext(scaledBrowser, { viewport: { width: 1280, height: 800 } });
        const scaledPage = await context.newPage();

        for (const vp of viewports) {
          await scaledPage.setViewportSize(vp);
          for (const [path, heading] of views) {
            await openReady(scaledPage, path, heading);
            const rootPx = await scaledPage.evaluate(() =>
              Number.parseFloat(getComputedStyle(document.documentElement).fontSize),
            );
            expect(rootPx, `${path} at ${String(vp.width)}px root font size`).toBe(fontSize);
            const median = await medianVisibleFontSize(scaledPage);
            const base = baseline.get(`${String(vp.width)}:${path}`) ?? 13;
            expect(
              median,
              `${path} at ${String(vp.width)}px median font size at ${String(fontSize)}px (base ${String(base)}px)`,
            ).toBeGreaterThanOrEqual(base * minFactor);
            await expectNoHorizontalOverflow(
              scaledPage,
              `${path} at ${String(vp.width)}x${String(vp.height)} (${String(fontSize)}px)`,
            );
            // Header grows to fit its text instead of clipping at 56px.
            const headerFits = await scaledPage.getByRole('banner').evaluate((el) => {
              const box = el.getBoundingClientRect();
              return (
                el.scrollHeight <= el.clientHeight + 1 &&
                el.scrollWidth <= el.clientWidth + 1 &&
                [...el.querySelectorAll('p, button')].every((child) => {
                  const r = child.getBoundingClientRect();
                  return r.width === 0 || (r.top >= box.top - 1 && r.bottom <= box.bottom + 1);
                })
              );
            });
            expect(
              headerFits,
              `${path} header fits its text at ${String(fontSize)}px (${String(vp.width)}px)`,
            ).toBe(true);
          }

          // Overlays (command palette and keyboard map) scale vs baseline, fit all 4 edges, and pass axe.
          await openReady(scaledPage, '/atlas', 'Atlas');
          await scaledPage.keyboard.press('ControlOrMeta+k');
          const palette = scaledPage.getByRole('dialog', { name: 'Command palette' });
          await expect(palette).toBeVisible();
          await expectOverlayScalesAndFits(
            palette,
            `command palette at ${String(vp.width)}px (${String(fontSize)}px)`,
            overlayBaseline.get(`${String(vp.width)}:palette`) ?? 13,
            minFactor,
          );
          await expectAccessible(
            scaledPage,
            `command palette at ${String(fontSize)}px (${String(vp.width)}px)`,
          );
          await scaledPage.keyboard.press('Escape');

          await scaledPage.getByRole('heading', { level: 1 }).focus();
          await scaledPage.keyboard.press('?');
          const map = scaledPage.getByRole('dialog', { name: 'Keyboard map' });
          await expect(map).toBeVisible();
          await expectOverlayScalesAndFits(
            map,
            `keyboard map at ${String(vp.width)}px (${String(fontSize)}px)`,
            overlayBaseline.get(`${String(vp.width)}:map`) ?? 13,
            minFactor,
          );
          await expectAccessible(
            scaledPage,
            `keyboard map at ${String(fontSize)}px (${String(vp.width)}px)`,
          );
          await scaledPage.keyboard.press('Escape');
        }

        // Key views pass axe-core at 390x844 at both 20px and 24px default font size.
        await scaledPage.setViewportSize({ width: 390, height: 844 });
        for (const [path, heading] of [
          ['/briefing', 'Briefing'],
          ['/search?q=kestrel', 'Search'],
          [`/inspect?vault=${HANDBOOK.vault}&note=${HANDBOOK.path}`, 'Inspector'],
          ['/setup', 'Setup'],
        ] as const) {
          await openReady(scaledPage, path, heading);
          await expectAccessible(
            scaledPage,
            `${path} at ${String(fontSize)}px default font (390x844)`,
          );
        }

        if (fontSize === 24) {
          // A long actor name in the header stays contained and keeps every header button inside 390px.
          await scaledPage.setViewportSize({ width: 390, height: 844 });
          await openReady(scaledPage, '/status', 'Status');
          const longActorCheck = await scaledPage.getByRole('banner').evaluate((el) => {
            const name = el.querySelector('p[title]');
            if (!name) return { found: false, fits: false };
            name.textContent = 'w'.repeat(16);
            const buttonsFit = [...el.querySelectorAll('button')].every((btn) => {
              const r = btn.getBoundingClientRect();
              return (
                r.width === 0 ||
                (r.left >= -1 &&
                  r.right <= window.innerWidth + 1 &&
                  r.top >= -1 &&
                  r.bottom <= window.innerHeight + 1)
              );
            });
            return {
              found: true,
              fits:
                buttonsFit &&
                el.scrollWidth <= window.innerWidth &&
                document.documentElement.scrollWidth <= window.innerWidth,
            };
          });
          expect(longActorCheck, 'long actor name fits in 390px header at 24px root').toEqual({
            found: true,
            fits: true,
          });

          // Atlas subgraph CSS scales too (18px at 24px root instead of fixed 12px).
          await scaledPage.setViewportSize({ width: 1280, height: 800 });
          await open(
            scaledPage,
            world.alice,
            `/atlas?vault=${HANDBOOK.vault}&note=${HANDBOOK.path}`,
          );
          await scaledPage.getByRole('button', { name: 'Subgraph', exact: true }).click();
          const graph = scaledPage.getByRole('region', { name: 'Selected note connections' });
          await expect(graph).toBeVisible();
          const subgraphPx = await graph
            .locator('header button')
            .first()
            .evaluate((el) => Number.parseFloat(getComputedStyle(el).fontSize));
          expect(subgraphPx).toBeCloseTo(18, 1);
        }
        await context.close();
      } finally {
        await scaledBrowser.close();
      }
    }
  });
});
