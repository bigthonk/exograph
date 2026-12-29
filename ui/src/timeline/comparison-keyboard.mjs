// Run with the portable build embedding this UI. See README.md.
import assert from 'node:assert/strict';
import { appendFileSync, cpSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { chromium, expect } from '@playwright/test';
import {
  MODES,
  REPO,
  removeRoot,
  setMode,
  startUi,
  sync,
  tempRoot,
} from '../../e2e/support/exograph.ts';

const fixture = join(REPO, 'eval/time_axes');
const { vault, note, correction, lines } = JSON.parse(
  readFileSync(join(fixture, 'case.json'), 'utf8'),
);
const review = `- [endorsed] @effective:2026-02-16 Checked the original limit [[Harbor refunds#^${lines.first.line_id}]] #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)`;
const direct = review.replace('original', 'new').replace(lines.first.line_id, lines.late.line_id);
const browser = await chromium.launch();
try {
  for (const mode of MODES) {
    setMode(mode);
    const root = tempRoot('harbor-comparison');
    const page = await browser.newPage({ viewport: { width: 360, height: 740 } });
    page.setDefaultTimeout(15000);
    let ui;
    try {
      process.env.HOME = dirname(root);
      cpSync(join(fixture, 'root'), root, { recursive: true });
      appendFileSync(
        join(root, 'vaults', vault, note),
        `${correction.line}\n${review}\n${direct}\n`,
      );
      sync(root);
      ui = await startUi(root, 'person:alice');
      const query = new URLSearchParams({
        vault,
        note,
        line: lines.first.line_id,
        as_of: '2026-02-20',
      });
      await page.goto(ui.link(`/atlas?${query}`));
      await page.getByRole('button', { name: 'Compare', exact: true }).press('Enter');
      const panel = page.getByRole('region', { name: /^Before and after/ });
      const before = panel.getByRole('article', { name: /^Before/ });
      const after = panel.getByRole('article', { name: /^After/ });
      const by = before.getByRole('group', { name: 'Stamped by 2026-02-20' });
      const later = before.getByRole('group', { name: 'Stamped later' });
      const source = by.getByRole('button', { name: 'Harbor sync 2026-02-02' });
      await expect(later).toContainText('Checked the original limit');
      await expect(later).toContainText('Applies from 2026-02-16');
      const order = panel.getByRole('group', { name: 'Same-day order · 2026-03-10' });
      await expect(order).toContainText('line 16 endorses the earlier line');
      await expect(order).toContainText('Order relative to the replacement is unknown');
      await expect(order).toContainText('line 17 endorses the replacement');
      await expect(order).toContainText('Stamped later');
      await expect(after.getByRole('group', { name: 'Stamped later' })).toContainText(
        'Harbor call',
      );
      await source.press('Enter');
      await expect(by).toContainText('anything above needs a second person');
      await page.keyboard.press('Escape');
      await expect(source).toHaveAttribute('aria-expanded', 'false');
      await expect(source).toBeFocused();
      await page.keyboard.press('Tab');
      const location = later.getByRole('link', { name: /harbor-refunds.md.*line 16/ });
      await expect(location).toBeFocused();
      await expect(location).toBeInViewport();
      await page.keyboard.press('Tab');
      await expect(later.getByRole('link', { name: /Harbor call.*message 1/ })).toBeFocused();
      assert(await panel.evaluate((el) => el.scrollWidth <= el.clientWidth));
      await page.keyboard.press('Enter');
      await expect(
        page.getByText(/from Monday the 16th the Harbor refund limit is 80 euros/),
      ).toBeVisible();
      await page.goBack();
      await expect(later).toContainText('Checked the original limit');
      await panel.getByRole('button', { name: /^2026-03-10 / }).press('Enter');
      const march = before.getByRole('group', { name: 'Stamped by 2026-03-10' });
      await expect(march).toContainText('Checked the original limit');
      await expect(later).toHaveCount(0);
      await expect(order).toContainText('Stamped by 2026-03-10');
      await order.getByRole('link', { name: /line 17/ }).focus();
      await page.keyboard.press('Tab');
      await expect(order.getByRole('link', { name: 'the replacement' })).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page.getByRole('option', { selected: true })).toContainText('80 euros');
      assert.equal(new URL(page.url()).searchParams.get('line'), lines.late.line_id);
      assert.equal(new URL(page.url()).searchParams.get('as_of'), '2026-03-10');
      await page.goBack();
      await expect(after.getByRole('group', { name: 'Stamped by 2026-03-10' })).toContainText(
        'Harbor call',
      );
      await march.getByRole('link', { name: /harbor-refunds.md.*line 16/ }).press('Enter');
      await expect(page.getByRole('option', { selected: true })).toContainText(
        'Checked the original limit',
      );
      assert.equal(new URL(page.url()).searchParams.get('as_of'), '2026-03-10');
      console.log(mode, 'Harbor comparison at 360px, keyboard, dates and exact line OK');
    } finally {
      await page.close();
      await ui?.stop();
      removeRoot(root);
    }
  }
} finally {
  await browser.close();
}
