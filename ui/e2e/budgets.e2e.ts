// The performance budgets of design spec section 12 that other journeys do not measure:
// palette open, search paint, scrubber step and local interactions. Each is timed in
// the page, against the real server, on the production build. First load, the
// JavaScript sizes and pan and zoom are in shell.e2e.ts and atlas.e2e.ts, the live
// event in live.e2e.ts.
//
// The tests share the page's main thread, so their heavy work stays out of the time
// between an input and its paint: there is no trace, and the palette and the local
// interactions look up no locator until the probe has seen the paint. Waiting for that
// reads one array of the probe's a frame.

import type { Page } from '@playwright/test';

import { expect, open, test } from './support/classic.ts';
import { ATLAS_NOTES, HANDBOOK } from './support/vaults.ts';

const PALETTE_MS = 50;
const SEARCH_PAINT_MS = 200;
const SCRUBBER_STEP_MS = 300;
const INTERACTION_MS = 100;

interface Probe {
  /** Chord to the palette's input focused and painted, per opening. */
  palette: number[];
  /** Event Timing entries of 16 ms or more: input to the next paint. */
  events: Array<{ name: string; duration: number; start: number }>;
  /** Every key press and click, from its event time to after the next paint. */
  inputs: Array<{ name: string; ms: number }>;
  /** Times a frame was painted after the results list first held `expect`. */
  results: number[];
  expect: string | undefined;
}

declare global {
  interface Window {
    __budget: Probe;
    __exographAtlasPerf?: {
      frames: number[];
      crisp: number[];
      ends: number[];
      updates: number[];
      drawn: number[];
    };
  }
}

/** After the next paint: a frame's callback runs before it, a task after it. */
function installProbe(page: Page) {
  return page.addInitScript(() => {
    const probe: Probe = { palette: [], events: [], inputs: [], results: [], expect: undefined };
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
    // Every input, timed on its own: a positive measure, whatever Event Timing reports.
    for (const type of ['keydown', 'click'] as const) {
      window.addEventListener(
        type,
        (event) => {
          const from = event.timeStamp;
          const name = event instanceof KeyboardEvent ? `keydown ${event.key}` : 'click';
          afterPaint((at) => probe.inputs.push({ name, ms: at - from }));
        },
        true,
      );
    }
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

/**
 * Has Playwright put its script for these waits into the document. It does so at the first
 * wait after a navigation, and compiling it takes tens of milliseconds of the page's main
 * thread: before the first input, not between that and its paint.
 */
async function readyToWait(page: Page) {
  await page.waitForFunction(() => true);
}

/** Waits until the probe has timed `count` inputs of this name, to after their paint. */
async function painted(page: Page, name: string, count: number) {
  await page.waitForFunction(
    ([wanted, n]) => window.__budget.inputs.filter((i) => i.name === wanted).length >= n,
    [name, count] as const,
  );
}

/** Takes the inputs and Event Timing entries recorded so far, and starts afresh. */
async function takeInputs(page: Page) {
  await readyToWait(page);
  // Let the last input's paint land.
  await page.waitForTimeout(200);
  return page.evaluate(() => {
    const taken = { inputs: window.__budget.inputs, events: window.__budget.events };
    window.__budget.inputs = [];
    window.__budget.events = [];
    return taken;
  });
}
const fmt = (values: number[]) => values.map((v) => v.toFixed(1)).join(', ');

// Playwright's trace snapshots the DOM on every action, on the page's main thread; that
// would be measured as the page's own work.
test.use({ trace: 'off' });

test.describe('performance budgets (spec 12)', () => {
  test('palette open: the chord to the focused input within 50 ms', async ({ page, world }) => {
    await installProbe(page);
    await open(page, world.alice, '/atlas');
    const input = page.getByRole('combobox', { name: 'Search commands, views and notes' });
    await readyToWait(page);
    for (let i = 0; i < 6; i++) {
      await page.keyboard.press('ControlOrMeta+k');
      await page.waitForFunction((n) => window.__budget.palette.length > n, i);
      await expect(input).toBeFocused();
      await page.keyboard.press('Escape');
      await expect(input).toHaveCount(0);
    }
    // Every opening, the first (cold) one too, within the budget.
    const times = await page.evaluate(() => window.__budget.palette);
    test.info().annotations.push({ type: 'timing', description: `palette open ${fmt(times)} ms` });
    expect(times).toHaveLength(6);
    expect(Math.max(...times)).toBeLessThan(PALETTE_MS);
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
    // Spec 12 times the step at 1,000 notes: load the 1,200 of team/platform first, so
    // each step re-fetches and redraws them at the new date.
    const vault = page.getByRole('treeitem', { name: /^team\/platform, 1,?200 notes/ });
    await vault.click();
    await page.keyboard.press('ArrowRight');
    await expect(
      page.getByText(new RegExp(`${ATLAS_NOTES.toLocaleString('en-US')} of [\\d,]+ notes loaded`)),
    ).toBeVisible({ timeout: 30_000 });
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
      // Wait until the step's answers have all arrived: no new one for 600 ms.
      await page.waitForFunction(
        (from) => {
          const graph = (
            performance.getEntriesByType('resource') as PerformanceResourceTiming[]
          ).filter((e) => e.name.includes('/api/graph') && e.startTime >= from);
          const last = Math.max(0, ...graph.map((e) => e.responseEnd));
          return graph.length > 0 && performance.now() - last > 600;
        },
        since,
        { polling: 100 },
      );
      const step = await page.evaluate((from) => {
        const graph = (
          performance.getEntriesByType('resource') as PerformanceResourceTiming[]
        ).filter((e) => e.name.includes('/api/graph') && e.startTime >= from);
        // The big vault's notes must be among the step's answers, or this times only the
        // overview's counts.
        if (!graph.some((e) => decodeURIComponent(e.name).includes('vault=team/platform')))
          return null;
        const last = Math.max(...graph.map((e) => e.responseEnd));
        const perf = window.__exographAtlasPerf;
        if (!perf) return null;
        // Something came of the last answer: an update after it.
        if (!perf.updates.some((at) => at >= last)) return null;
        // After the quiet wait every update is the step's, in whichever order the answers
        // were handled: the first frame that drew all of them is the redrawn atlas.
        const all = perf.updates.length;
        const frame = perf.drawn.findIndex((n) => n >= all);
        const end = perf.ends[frame];
        return end === undefined ? null : end - last;
      }, since);
      expect(
        step,
        `${key}: team/platform re-fetched, and a frame drew every update of the step`,
      ).not.toBeNull();
      steps.push(step ?? Number.NaN);
    }
    test.info().annotations.push({ type: 'timing', description: `scrubber step ${fmt(steps)} ms` });
    expect(steps).toHaveLength(5);
    expect(Math.max(...steps)).toBeLessThan(SCRUBBER_STEP_MS);
  });

  test('local interactions: select, facet toggle and drawer reach the next paint within 100 ms', async ({
    page,
    world,
  }) => {
    await installProbe(page);
    const supported = await page.evaluate(() => PerformanceObserver.supportedEntryTypes);
    expect(supported, 'Event Timing in this browser').toContain('event');
    const report: string[] = [];
    // Each kind of interaction is checked before the page moves on, as a new document
    // starts the probe afresh.
    const check = async (what: string, name: RegExp, count: number) => {
      const { inputs, events } = await takeInputs(page);
      const own = inputs.filter((i) => name.test(i.name));
      expect(own.length, `${what}: every input timed`).toBe(count);
      const worst = Math.max(...own.map((i) => i.ms), ...events.map((e) => e.duration));
      report.push(`${what} worst ${worst.toFixed(0)} ms`);
      expect(
        own.filter((i) => i.ms >= INTERACTION_MS),
        what,
      ).toEqual([]);
      expect(
        events.filter((e) => e.duration >= INTERACTION_MS),
        `${what}, Event Timing`,
      ).toEqual([]);
    };
    // Select: j and k over the lines of a note.
    await open(page, world.alice, `/inspect?vault=org&note=${encodeURIComponent(HANDBOOK.path)}`);
    const lines = page.getByRole('listbox').first();
    await expect(lines).toContainText(HANDBOOK.line);
    await lines.focus();
    await takeInputs(page);
    for (const [key, nth, row] of [
      ['j', 1, 0],
      ['j', 2, 1],
      ['k', 1, 0],
      ['j', 3, 1],
    ] as const) {
      await page.keyboard.press(key);
      await painted(page, `keydown ${key}`, nth);
      await expect(lines.getByRole('option', { selected: true })).toHaveCount(1);
      await expect(lines.getByRole('option').nth(row)).toHaveAttribute('aria-selected', 'true');
    }
    await check('select (j, k)', /^keydown [jk]$/, 4);
    // The panel beside the note follows the line the keys stopped at.
    await expect(page.getByRole('complementary', { name: 'Why this line' })).toContainText(
      'A deploy needs one approving review',
    );
    // Facet toggle: a provenance chip on Search, on and off.
    await page.goto(world.alice.link('/search?q=Kestrelquill'));
    const chip = page.getByRole('button', { name: 'inferred', exact: true });
    await expect(chip).toBeVisible();
    await takeInputs(page);
    for (const [i, pressed] of ['true', 'false', 'true'].entries()) {
      await chip.click();
      await painted(page, 'click', i + 1);
      await expect(chip).toHaveAttribute('aria-pressed', pressed);
    }
    await check('facet toggle', /^click$/, 3);
    // Drawer: t opens and closes the live trace drawer, from the atlas tree (spec 6).
    await page.goto(world.alice.link('/atlas'));
    const vault = page.getByRole('treeitem', { name: /^org/ });
    await expect(vault).toBeVisible();
    await vault.focus();
    await takeInputs(page);
    for (let i = 0; i < 2; i++) {
      await page.keyboard.press('t');
      await painted(page, 'keydown t', 2 * i + 1);
      await expect(page.locator('[data-trace-panel]')).toBeVisible();
      await page.keyboard.press('t');
      await painted(page, 'keydown t', 2 * i + 2);
      await expect(page.locator('[data-trace-panel]')).toHaveCount(0);
    }
    await check('drawer (t)', /^keydown t$/, 4);
    test.info().annotations.push({ type: 'timing', description: report.join('; ') });
  });
});
