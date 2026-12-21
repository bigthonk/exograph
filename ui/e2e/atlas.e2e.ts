// The Brain Atlas at 1,000+ notes (design spec 8.1 and 12): the 1,200 notes of
// team/platform drawn by the real server's /api/graph, panned and zoomed by pointer and
// keyboard within the frame budget, and the as_of scrubber.

import type { Page } from '@playwright/test';

import { ATLAS_NOTES, platformTitle } from './support/vaults.ts';
import { expect, test } from './support/test.ts';

/** The p95 frame cost the spec sets for pan and zoom at 1,000 notes (60 frames a second). */
const FRAME_P95_MS = Number(process.env['E2E_FRAME_P95_MS'] ?? 16.7);

interface PerfWindow {
  __exographAtlasPerf?: { frames: number[]; crisp: number[] };
}

function p95(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length - 1, Math.floor(0.95 * sorted.length))] ?? 0;
}

async function zoomPercent(page: Page): Promise<number> {
  const text = await page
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
      const perf = (window as PerfWindow).__exographAtlasPerf;
      if (!perf) throw new Error('the atlas frame probe is off');
      perf.frames.length = 0;
      perf.crisp.length = 0;
    });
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
    const { frames, crisp } = await page.evaluate(() => {
      const perf = (window as PerfWindow).__exographAtlasPerf;
      return { frames: perf?.frames ?? [], crisp: perf?.crisp ?? [] };
    });
    const zooms = Object.values(levels);
    test.info().annotations.push({
      type: 'frames',
      description: `${frames.length} frames, p95 ${p95(frames).toFixed(2)} ms, max ${Math.max(...frames).toFixed(2)} ms; crisp p95 ${p95(crisp).toFixed(2)} ms; zoom ${Math.min(...zooms)}%..${Math.max(...zooms)}%`,
    });
    expect(Math.max(...zooms), 'the walk reached the line-mark level (above 120%)').toBeGreaterThan(
      120,
    );
    expect(frames.length).toBeGreaterThan(100);
    expect(p95(frames)).toBeLessThanOrEqual(FRAME_P95_MS);
  });

  test('every pan and zoom action has a keyboard path, and the tree moves by arrows', async ({
    page,
    world,
  }) => {
    const { tree } = await openBigVault(page, world.alice.link('/atlas'));
    const before = await zoomPercent(page);
    await page.getByRole('button', { name: 'Zoom in' }).focus();
    await page.keyboard.press('Enter');
    await expect.poll(() => zoomPercent(page)).toBeGreaterThan(before);
    for (const name of [
      'Pan left',
      'Pan right',
      'Pan up',
      'Pan down',
      'Zoom out',
      'Fit the atlas',
    ]) {
      await expect(page.getByRole('button', { name })).toBeEnabled();
    }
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
    // `]` moves to the next note of the folder.
    const first = await focused.getAttribute('aria-label');
    await page.keyboard.press(']');
    await expect(page.locator('[role="treeitem"]:focus')).not.toHaveAttribute(
      'aria-label',
      first ?? '',
    );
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
    await page.keyboard.press('End');
    await expect(slider).toHaveAttribute('aria-valuetext', 'Now');
    await expect(banner).toHaveCount(0);
    await expect(page).not.toHaveURL(/as_of=/);
  });
});
