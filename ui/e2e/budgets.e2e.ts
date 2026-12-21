// The performance budgets of design spec section 12 that other journeys do not measure:
// palette open, search paint, scrubber step and local interactions. Each is timed in
// the page, against the real server, on the production build. First load, the
// JavaScript sizes and pan and zoom are in shell.e2e.ts and atlas.e2e.ts, the live
// event in live.e2e.ts.

import type { Page } from '@playwright/test';

import { expect, open, test } from './support/test.ts';
import { HANDBOOK } from './support/vaults.ts';

const PALETTE_MS = 50;
const SEARCH_PAINT_MS = 200;
const SCRUBBER_STEP_MS = 300;
const INTERACTION_MS = 100;

interface Probe {
  /** Chord to the palette's input focused and painted, per opening. */
  palette: number[];
  /** Event Timing entries of 16 ms or more: input to the next paint. */
  events: Array<{ name: string; duration: number; start: number }>;
  /** Times a frame was painted after the results list first held `expect`. */
  results: number[];
  expect: string | undefined;
}

declare global {
  interface Window {
    __budget: Probe;
    __exographAtlasPerf?: { frames: number[]; crisp: number[]; ends: number[] };
  }
}

/** After the next paint: a frame's callback runs before it, a task after it. */
function installProbe(page: Page) {
  return page.addInitScript(() => {
    const probe: Probe = { palette: [], events: [], results: [], expect: undefined };
    window.__budget = probe;
    performance.setResourceTimingBufferSize(100_000);
    const afterPaint = (then: (at: number) => void) => {
      requestAnimationFrame(() => {
        setTimeout(() => {
          then(performance.now());
        }, 0);
      });
    };
    let chord: number | undefined;
    window.addEventListener(
      'keydown',
      (event) => {
        if ((event.ctrlKey || event.metaKey) && event.key === 'k') chord = event.timeStamp;
      },
      true,
    );
    document.addEventListener(
      'focusin',
      (event) => {
        const target = event.target;
        if (chord === undefined || !(target instanceof HTMLElement)) return;
        if (target.getAttribute('role') !== 'combobox' || !target.closest('[role="dialog"]')) {
          return;
        }
        const from = chord;
        chord = undefined;
        afterPaint((at) => probe.palette.push(at - from));
      },
      true,
    );
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries() as PerformanceEventTiming[]) {
        if (entry.interactionId) {
          probe.events.push({
            name: entry.name,
            duration: entry.duration,
            start: entry.startTime,
          });
        }
      }
    }).observe({ type: 'event', durationThreshold: 16, buffered: true } as PerformanceObserverInit);
    new MutationObserver(() => {
      const wanted = probe.expect;
      if (wanted === undefined) return;
      const list = document.querySelector('ul[aria-label="Search results"]');
      if (!list?.textContent.includes(wanted)) return;
      probe.expect = undefined;
      afterPaint((at) => probe.results.push(at));
    }).observe(document, { subtree: true, childList: true, characterData: true });
  });
}

const median = (values: number[]) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.floor(sorted.length / 2)] ?? Number.NaN;
};
const fmt = (values: number[]) => values.map((v) => v.toFixed(1)).join(', ');

test.describe('performance budgets (spec 12)', () => {
  test('palette open: the chord to the focused input within 50 ms', async ({ page, world }) => {
    await installProbe(page);
    await open(page, world.alice, '/atlas');
    const input = page.getByRole('combobox', { name: 'Search commands, views and notes' });
    for (let i = 0; i < 6; i++) {
      await page.keyboard.press('ControlOrMeta+k');
      await expect(input).toBeFocused();
      await page.waitForFunction((n) => window.__budget.palette.length > n, i);
      await page.keyboard.press('Escape');
      await expect(input).toHaveCount(0);
    }
    // The first opening loads nothing more, but warms the page's code.
    const times = (await page.evaluate(() => window.__budget.palette)).slice(1);
    test.info().annotations.push({ type: 'timing', description: `palette open ${fmt(times)} ms` });
    expect(times).toHaveLength(5);
    expect(median(times)).toBeLessThan(PALETTE_MS);
  });

  test('search: results painted within 200 ms of the answer', async ({ page, world }) => {
    await installProbe(page);
    await open(page, world.alice, '/search');
    const field = page.getByLabel('Search notes, code and history');
    const queries: Array<[string, string]> = [
      ['Kestrelquill', 'cheapest of the three vendors'],
      ['Thursday afternoons', HANDBOOK.line],
      ['staging cluster', 'restarts nightly'],
      ['approving review', 'needs one approving review'],
      ['rollbacks', 'within an hour of a deploy'],
    ];
    const gaps: number[] = [];
    for (const [query, shown] of queries) {
      const since = await page.evaluate((text) => {
        window.__budget.expect = text;
        return performance.now();
      }, shown);
      await field.fill(query);
      await page.waitForFunction((n) => window.__budget.results.length > n, gaps.length);
      const gap = await page.evaluate((from) => {
        const painted = window.__budget.results[window.__budget.results.length - 1] ?? 0;
        // The answer the painted results came from: the last search to arrive before.
        const answers = (performance.getEntriesByType('resource') as PerformanceResourceTiming[])
          .filter(
            (e) =>
              e.name.includes('/api/search') && e.startTime >= from && e.responseEnd <= painted,
          )
          .map((e) => e.responseEnd);
        return answers.length > 0 ? painted - Math.max(...answers) : null;
      }, since);
      expect(gap, `an answer to "${query}" before its results were painted`).not.toBeNull();
      gaps.push(gap ?? Number.NaN);
    }
    test.info().annotations.push({ type: 'timing', description: `search paint ${fmt(gaps)} ms` });
    expect(Math.max(...gaps)).toBeLessThan(SEARCH_PAINT_MS);
  });

  test('scrubber: the atlas redrawn within 300 ms of the as_of answers', async ({
    page,
    world,
  }) => {
    await installProbe(page);
    // The atlas's frame probe (perf=1) records when each frame finished.
    await open(page, world.alice, '/atlas?perf=1');
    await expect(page.getByRole('treeitem', { name: /^team\/platform/ })).toBeVisible();
    const slider = page.getByRole('slider', { name: 'View the brain as of' });
    await expect(slider).toBeEnabled();
    await slider.focus();
    const steps: number[] = [];
    // Each step a date not seen before, so its answers come from the server.
    for (const key of ['Home', 'ArrowRight', 'ArrowRight', 'ArrowRight', 'End']) {
      const before = await slider.getAttribute('aria-valuetext');
      const since = await page.evaluate(() => performance.now());
      await page.keyboard.press(key);
      await expect(slider).not.toHaveAttribute('aria-valuetext', before ?? '');
      // Let the step's answers arrive and the atlas draw them.
      await page.waitForTimeout(1500);
      const step = await page.evaluate((from) => {
        const answers = (performance.getEntriesByType('resource') as PerformanceResourceTiming[])
          .filter((e) => e.name.includes('/api/graph') && e.startTime >= from)
          .map((e) => e.responseEnd);
        if (answers.length === 0) return null;
        const last = Math.max(...answers);
        const ends = window.__exographAtlasPerf?.ends ?? [];
        const drawn = ends.find((end) => end >= last);
        return drawn === undefined ? null : drawn - last;
      }, since);
      if (step !== null) steps.push(step);
    }
    test.info().annotations.push({ type: 'timing', description: `scrubber step ${fmt(steps)} ms` });
    // Now (End) reads the current graph again, so every step asked the server.
    expect(steps).toHaveLength(5);
    expect(Math.max(...steps)).toBeLessThan(SCRUBBER_STEP_MS);
  });

  test('local interactions: select, facet toggle and drawer reach the next paint within 100 ms', async ({
    page,
    world,
  }) => {
    await installProbe(page);
    // Select: j and k over the lines of a note.
    await open(page, world.alice, `/inspect?vault=org&note=${encodeURIComponent(HANDBOOK.path)}`);
    const lines = page.getByRole('listbox').first();
    await expect(lines).toContainText(HANDBOOK.line);
    await lines.focus();
    for (const key of ['j', 'j', 'k', 'j']) {
      await page.keyboard.press(key);
      await expect(lines.getByRole('option', { selected: true })).toHaveCount(1);
    }
    // Facet toggle: a provenance chip on Search, on and off.
    await page.goto(world.alice.link('/search?q=Kestrelquill'));
    const chip = page.getByRole('button', { name: 'inferred', exact: true });
    for (const pressed of ['true', 'false', 'true']) {
      await chip.click();
      await expect(chip).toHaveAttribute('aria-pressed', pressed);
    }
    // Drawer: t opens and closes the live trace drawer, from the atlas tree (spec 6).
    await page.goto(world.alice.link('/atlas'));
    const vault = page.getByRole('treeitem', { name: /^org/ });
    await expect(vault).toBeVisible();
    await vault.focus();
    for (let i = 0; i < 2; i++) {
      await page.keyboard.press('t');
      await expect(page.locator('[data-trace-panel]')).toBeVisible();
      await page.keyboard.press('t');
      await expect(page.locator('[data-trace-panel]')).toHaveCount(0);
    }
    await page.waitForTimeout(300);
    const events = await page.evaluate(() => window.__budget.events);
    const worst = Math.max(16, ...events.map((e) => e.duration));
    test.info().annotations.push({
      type: 'timing',
      description: `interactions: worst input-to-paint ${worst.toFixed(0)} ms over ${events.length} entries of 16 ms or more`,
    });
    expect(events.filter((e) => e.duration >= INTERACTION_MS)).toEqual([]);
  });
});
