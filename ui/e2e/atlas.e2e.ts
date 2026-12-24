// The Brain Atlas at 1,000+ notes (design spec 8.1 and 12): the 1,200 notes of
// team/platform drawn by the real server's /api/graph, panned and zoomed by pointer and
// keyboard within the frame budget, and the as_of scrubber.

import type { Locator, Page } from '@playwright/test';

import { ATLAS_NOTES, DEFECT, HANDBOOK, platformTitle } from './support/vaults.ts';
import { expect, test } from './support/test.ts';

/** The p95 frame cost the spec sets for pan and zoom at 1,000 notes (60 frames a second). */
const FRAME_P95_MS = Number(process.env['E2E_FRAME_P95_MS'] ?? 16.7);

interface PerfWindow {
  __exographAtlasPerf?: { frames: number[]; crisp: number[] };
  /** Input events the page received during the walk. */
  __e2eEvents?: number;
  /** Durations of long animation frames (over 50 ms) seen during the walk. */
  __e2eLong?: () => number[];
}

function p95(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.floor(0.95 * sorted.length))] ?? 0;
}

interface PictureWindow {
  __e2ePicture?: Uint8ClampedArray;
}

/** Keeps the atlas canvas's current pixels, to compare later views with. */
async function keepPicture(page: Page) {
  await page.getByTestId('atlas-canvas').evaluate((el) => {
    const canvas = el instanceof HTMLCanvasElement ? el : el.querySelector('canvas');
    if (!canvas) throw new Error('no atlas canvas');
    const pixels = canvas.getContext('2d')?.getImageData(0, 0, canvas.width, canvas.height);
    (window as PictureWindow).__e2ePicture = pixels?.data;
  });
}

/** The fraction of the atlas canvas's pixels that differ from the ones kept. */
async function changedSincePicture(page: Page): Promise<number> {
  return page.getByTestId('atlas-canvas').evaluate((el) => {
    const canvas = el instanceof HTMLCanvasElement ? el : el.querySelector('canvas');
    const kept = (window as PictureWindow).__e2ePicture;
    if (!canvas || !kept) throw new Error('no picture kept');
    const now = canvas.getContext('2d')?.getImageData(0, 0, canvas.width, canvas.height).data;
    if (!now || now.length !== kept.length) return 1;
    let changed = 0;
    for (let i = 0; i < now.length; i += 4) {
      if (
        now[i] !== kept[i] ||
        now[i + 1] !== kept[i + 1] ||
        now[i + 2] !== kept[i + 2] ||
        now[i + 3] !== kept[i + 3]
      ) {
        changed++;
      }
    }
    return changed / (now.length / 4);
  });
}

/** A screenshot of `canvas` once two in a row are the same: the view is at rest. */
async function settled(canvas: Locator): Promise<Buffer> {
  let last = await canvas.screenshot();
  for (let i = 0; i < 40; i++) {
    await canvas.page().waitForTimeout(100);
    const next = await canvas.screenshot();
    if (next.equals(last)) return next;
    last = next;
  }
  throw new Error('the atlas view did not come to rest');
}

/** The zoom the atlas toolbar shows. */
async function zoomPercent(page: Page): Promise<number> {
  const text = await page
    .getByRole('group', { name: 'Atlas controls' })
    .getByText(/^\d+%$/)
    .first()
    .textContent();
  return Number.parseInt(text ?? '0', 10);
}

/** Opens the atlas with its frame probe on, and loads the 1,200 notes of team/platform. */
async function openBigVault(page: Page, link: string) {
  await page.goto(link);
  const tree = page.getByRole('tree', { name: 'Vaults you can read' });
  const vault = tree.getByRole('treeitem', { name: /^team\/platform, 1,?200 notes/ });
  await vault.click();
  await page.keyboard.press('ArrowRight');
  await expect(
    page.getByText(new RegExp(`${ATLAS_NOTES.toLocaleString('en-US')} of [\\d,]+ notes loaded`)),
  ).toBeVisible({ timeout: 30_000 });
  return { tree, vault };
}

// Playwright's trace snapshots the DOM on every action, on the page's main thread; that
// would be measured as the atlas's own work.
test.use({ trace: 'off' });

test.describe('the atlas at 1,200 notes', () => {
  test('lists every readable vault with its count, and loads the big vault in full', async ({
    page,
    world,
  }) => {
    await page.goto(world.alice.link('/atlas'));
    const tree = page.getByRole('tree', { name: 'Vaults you can read' });
    await expect(tree.getByRole('treeitem', { level: 1 })).toHaveText([
      /agent\/alice-assistant/,
      /org/,
      /person\/alice/,
      /team\/platform/,
    ]);
    await openBigVault(page, world.alice.link('/atlas'));
  });

  test(`pans and zooms with a p95 frame of at most ${FRAME_P95_MS}ms`, async ({ page, world }) => {
    await openBigVault(page, world.alice.link('/atlas?perf=1'));
    const canvas = page.getByTestId('atlas-canvas');
    const box = await canvas.boundingBox();
    if (!box) throw new Error('no canvas');
    const centre = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
    await page.evaluate(() => {
      const w = window as PerfWindow;
      const perf = w.__exographAtlasPerf;
      if (!perf) throw new Error('the atlas frame probe is off');
      perf.frames.length = 0;
      perf.crisp.length = 0;
      w.__e2eEvents = 0;
      let firstInput = Infinity;
      for (const type of ['wheel', 'pointermove', 'pointerdown', 'pointerup', 'keydown']) {
        window.addEventListener(
          type,
          (event) => {
            if (!w.__e2eEvents) firstInput = event.timeStamp;
            w.__e2eEvents = (w.__e2eEvents ?? 0) + 1;
          },
          { capture: true, passive: true },
        );
      }
      if (!PerformanceObserver.supportedEntryTypes.includes('long-animation-frame')) {
        throw new Error('this browser does not report long animation frames');
      }
      // The frame under way now is the load's: it can hold the end of the big listing.
      const from = performance.now();
      // Profiling and locating Fit can take a whole frame before the first input.
      // Decide at the end: a frame delaying a queued input may be reported before
      // the listener runs. Count it if it overlaps the event's original timestamp.
      const candidates: { startTime: number; duration: number }[] = [];
      w.__e2eLong = () =>
        candidates
          .filter(({ startTime, duration }) => startTime + duration >= firstInput)
          .map(({ duration }) => duration);
      new PerformanceObserver((list) => {
        for (const { startTime, duration } of list.getEntries()) {
          if (startTime >= from) candidates.push({ startTime, duration });
        }
      }).observe({ type: 'long-animation-frame' });
    });
    // The draw is not all of a frame: profile the page's JavaScript (handlers, React, the
    // draw, GC) over the whole walk. The browser's own rendering is timed beside it.
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Performance.enable');
    const busy = async () =>
      (await cdp.send('Performance.getMetrics')).metrics.find((m) => m.name === 'TaskDuration')
        ?.value ?? 0;
    await cdp.send('Profiler.enable');
    await cdp.send('Profiler.start');
    const busyBefore = await busy();
    const levels: Record<string, number> = {};
    // Fit view, then zoom in step by step through each level of detail, panning at each.
    await page.getByRole('button', { name: 'Fit the atlas' }).click();
    for (let step = 0; step < 12; step++) {
      await page.mouse.move(centre.x, centre.y);
      for (let i = 0; i < 6; i++) {
        await page.mouse.wheel(0, -80);
        await page.waitForTimeout(16);
      }
      await page.mouse.down();
      for (let i = 1; i <= 20; i++) {
        await page.mouse.move(centre.x + i * 8, centre.y + i * 4);
        await page.waitForTimeout(16);
      }
      await page.mouse.up();
      await page.keyboard.press('Shift+ArrowLeft');
      levels[String(step)] = await zoomPercent(page);
    }
    // Back out with the keyboard: zoom out and fit.
    await page.getByRole('button', { name: 'Zoom out' }).focus();
    for (let i = 0; i < 6; i++) await page.keyboard.press('Enter');
    await page.getByRole('button', { name: 'Fit the atlas' }).press('Enter');
    await page.waitForTimeout(300);
    const mainThreadMs = ((await busy()) - busyBefore) * 1000;
    const { profile } = await cdp.send('Profiler.stop');
    const notScript = new Set(['(program)', '(idle)', '(root)']);
    const nodes = new Map(profile.nodes.map((node) => [node.id, node]));
    const deltas = profile.timeDeltas ?? [];
    let scriptMs = 0;
    const samples = profile.samples ?? [];
    for (const [i, id] of samples.entries()) {
      const name = nodes.get(id)?.callFrame.functionName ?? '(root)';
      if (!notScript.has(name)) scriptMs += (deltas[i] ?? 0) / 1000;
    }
    await cdp.detach();
    const { frames, crisp, events, long } = await page.evaluate(() => {
      const w = window as PerfWindow;
      const perf = w.__exographAtlasPerf;
      return {
        frames: perf?.frames ?? [],
        crisp: perf?.crisp ?? [],
        events: w.__e2eEvents ?? 0,
        long: w.__e2eLong?.() ?? [],
      };
    });
    const perEvent = scriptMs / Math.max(events, 1);
    const zooms = Object.values(levels);
    test.info().annotations.push({
      type: 'frames',
      description: `${frames.length} draws, p95 ${p95(frames).toFixed(2)} ms, max ${Math.max(...frames).toFixed(2)} ms; crisp p95 ${p95(crisp).toFixed(2)} ms; zoom ${Math.min(...zooms)}%..${Math.max(...zooms)}%`,
    });
    test.info().annotations.push({
      type: 'main thread',
      description: `${events} input events: JavaScript ${scriptMs.toFixed(0)} ms (${perEvent.toFixed(2)} ms an event); all main-thread tasks ${mainThreadMs.toFixed(0)} ms, the rest being the browser's own rendering (software, headless); ${long.length} long animation frames${long.length ? ` (max ${Math.max(...long).toFixed(0)} ms)` : ''}`,
    });
    // Give the public reporter a name and numbers, never an assertion message or stack.
    const checks = {
      // From the fit view to the closest zoom, past the line-mark level (above 120%).
      minZoom() {
        expect(Math.min(...zooms), 'the walk starts near the fit view').toBeLessThan(100);
      },
      maxZoom() {
        expect(Math.max(...zooms), 'the walk reaches the closest zoom').toBeGreaterThanOrEqual(400);
      },
      draws() {
        expect(frames.length).toBeGreaterThan(100);
      },
      drawP95Ms() {
        expect(p95(frames), 'p95 cost of drawing a frame').toBeLessThanOrEqual(FRAME_P95_MS);
      },
      // Every input event's JavaScript (handlers, React, the draw, GC) fits in a frame on
      // average, and nothing holds the main thread for a long animation frame. The browser's
      // rendering is not held to the budget here: headless Chromium on a machine without a
      // GPU rasterises in software, which says nothing of a person's browser.
      events() {
        expect(events, 'the walk sent input events').toBeGreaterThan(300);
      },
      samples() {
        expect(samples.length, 'the profile sampled the walk').toBeGreaterThan(1000);
      },
      scriptMs() {
        expect(scriptMs, 'the profile saw the page run JavaScript').toBeGreaterThan(0);
      },
      scriptPerEventMs() {
        expect(perEvent, 'JavaScript time per input event').toBeLessThanOrEqual(FRAME_P95_MS);
      },
      longMs() {
        expect(long, 'long animation frames (over 50 ms)').toEqual([]);
      },
    };
    for (const [assertion, check] of Object.entries(checks)) {
      try {
        check();
      } catch (error) {
        test.info().annotations.push({
          type: 'atlas-budget',
          description: JSON.stringify({
            assertion,
            drawP95Ms: p95(frames),
            drawMaxMs: Math.max(0, ...frames),
            scriptPerEventMs: perEvent,
            longMs: long,
          }),
        });
        throw error;
      }
    }
  });

  test('every pan and zoom action has a keyboard path, and the tree moves by arrows', async ({
    page,
    world,
  }) => {
    const { tree } = await openBigVault(page, world.alice.link('/atlas'));
    const before = await zoomPercent(page);
    await settled(page.getByTestId('atlas-canvas'));
    await keepPicture(page);
    await page.getByRole('button', { name: 'Zoom in' }).focus();
    await page.keyboard.press('Enter');
    await expect.poll(() => zoomPercent(page)).toBeGreaterThan(before);
    // Each pan button, pressed with Enter, moves the view: the canvas changes.
    const canvas = page.getByTestId('atlas-canvas');
    let panned = 0;
    for (const name of ['Pan left', 'Pan right', 'Pan up', 'Pan down']) {
      // The camera glides (motion tokens): compare against a view at rest.
      const shot = await settled(canvas);
      await page.getByRole('button', { name }).focus();
      await page.keyboard.press('Enter');
      await expect
        .poll(async () => (await canvas.screenshot()).equals(shot), {
          message: `${name} moves the view`,
        })
        .toBe(false);
      await settled(canvas);
      panned = Math.max(panned, await changedSincePicture(page));
    }
    const zoomed = await zoomPercent(page);
    await page.getByRole('button', { name: 'Zoom out' }).focus();
    await page.keyboard.press('Enter');
    await expect.poll(() => zoomPercent(page)).toBeLessThan(zoomed);
    await page.getByRole('button', { name: 'Zoom in' }).focus();
    for (let i = 0; i < 3; i++) await page.keyboard.press('Enter');
    await expect.poll(() => zoomPercent(page)).toBeGreaterThan(before);
    await page.getByRole('button', { name: 'Fit the atlas' }).focus();
    await page.keyboard.press('Enter');
    await expect
      .poll(() => zoomPercent(page), { message: 'Fit returns to the fit zoom' })
      .toBe(before);
    // And to the fit view itself, after the four pans: about the same picture as at first.
    await settled(canvas);
    const fitDiff = await changedSincePicture(page);
    expect(panned, 'the pans changed the picture').toBeGreaterThan(0.05);
    // Labels and the selection may settle a little differently: about 1% of pixels.
    expect(fitDiff, 'Fit returns to the fit view').toBeLessThan(Math.min(0.03, panned / 5));
    // In the tree: down into the vault's first folder, open it, onto its first note.
    await tree.getByRole('treeitem', { name: /^team\/platform/ }).focus();
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowDown');
    const focused = page.locator('[role="treeitem"]:focus');
    await expect(focused).toHaveAttribute('aria-level', '3');
    await expect(focused).toHaveAccessibleName(
      new RegExp(`^${platformTitle(0).slice(0, -4)}\\d{4}, 4 lines, team/platform$`),
    );
    // `]` moves from the selected note to the next of its folder; selection follows focus.
    await expect(focused).toHaveAttribute('aria-selected', 'true');
    const first = await focused.getAttribute('aria-label');
    await page.keyboard.press(']');
    await expect(page.locator('[role="treeitem"]:focus')).not.toHaveAttribute(
      'aria-label',
      first ?? '',
    );
  });

  test('focuses a note’s neighbourhood, and filters hide notes until none match', async ({
    page,
    world,
  }) => {
    await page.goto(world.alice.link(`/atlas?vault=org&note=${encodeURIComponent(HANDBOOK.path)}`));
    const tree = page.getByRole('tree', { name: 'Vaults you can read' });
    const note = tree.getByRole('treeitem', { name: new RegExp(`^${HANDBOOK.title}, `) });
    await expect(note).toBeVisible();
    // f focuses the selected note's neighbourhood; Escape steps back out of it.
    await note.focus();
    const hood = page.getByRole('button', { name: "Focus the selected note's neighbourhood" });
    await expect(hood).toHaveAttribute('aria-pressed', 'false');
    await page.keyboard.press('f');
    await expect(hood).toHaveAttribute('aria-pressed', 'true');
    await page.keyboard.press('Escape');
    // The first clears the selection, as the page shows it; the second the neighbourhood.
    await expect(page).not.toHaveURL(/note=/);
    await expect(note).toHaveAttribute('aria-selected', 'false');
    await page.keyboard.press('Escape');
    await expect(hood).toHaveAttribute('aria-pressed', 'false');
    // inferred: of org's notes, only the agent's Release train has such a line.
    const filters = page.getByRole('region', { name: 'Atlas filters' });
    await filters.getByRole('checkbox', { name: 'inferred' }).check();
    await expect(tree.getByRole('treeitem', { name: /^Release train, / })).toBeVisible();
    await expect(
      tree.getByRole('treeitem', { name: new RegExp(`^${HANDBOOK.title}, `) }),
    ).toHaveCount(0);
    await expect(
      tree.getByRole('treeitem', { name: new RegExp(`^${DEFECT.title}, `) }),
    ).toHaveCount(0);
    // Every vault hidden: nothing matches, and Clear filters brings them back.
    for (const box of await filters
      .getByRole('group', { name: 'Vault' })
      .getByRole('checkbox')
      .all()) {
      await box.uncheck();
    }
    await expect(
      page.getByRole('heading', { name: 'No notes match these filters.' }),
    ).toBeVisible();
    await page.getByRole('button', { name: 'Clear filters' }).first().click();
    await expect(page.getByRole('heading', { name: 'No notes match these filters.' })).toHaveCount(
      0,
    );
    await expect(
      tree.getByRole('treeitem', { name: new RegExp(`^${HANDBOOK.title}, `) }),
    ).toBeVisible();
  });

  test('the scrubber views the brain as of a date, with writes off, and Now returns', async ({
    page,
    world,
  }) => {
    await page.goto(world.alice.link('/atlas'));
    await expect(page.getByRole('treeitem', { name: /^team\/platform/ })).toBeVisible();
    const slider = page.getByRole('slider', { name: 'View the brain as of' });
    await expect(slider).toBeEnabled();
    await expect(slider).toHaveAttribute('aria-valuetext', 'Now');
    await slider.focus();
    await page.keyboard.press('Home');
    await expect(slider).toHaveAttribute('aria-valuetext', '2026-11-01');
    const banner = page.getByRole('status').filter({ hasText: 'Viewing lines valid on' });
    await expect(banner).toContainText(
      'Viewing lines valid on 2026-11-01. Edges are current. Writes are off.',
    );
    await expect(page).toHaveURL(/as_of=2026-11-01/);
    // Right steps one tick, to the next date, not to Now (spec 6), and Left comes back.
    await page.keyboard.press('ArrowRight');
    await expect(slider).toHaveAttribute('aria-valuetext', /^2026-1\d-\d\d$/);
    await expect(slider).not.toHaveAttribute('aria-valuetext', '2026-11-01');
    await page.keyboard.press('ArrowLeft');
    await expect(slider).toHaveAttribute('aria-valuetext', '2026-11-01');
    await page.keyboard.press('End');
    await expect(slider).toHaveAttribute('aria-valuetext', 'Now');
    await expect(banner).toHaveCount(0);
    await expect(page).not.toHaveURL(/as_of=/);
  });
});
