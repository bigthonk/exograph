// Run from the repository root with EXOGRAPH_BIN set to the embedded build (Node 22.12+):
//   EXOGRAPH_BIN="$PWD/target/portable/debug/exograph" node --experimental-strip-types ui/src/welcome/check-walkthrough.mjs
// Verifies the disposable walkthrough in real Chromium against a populated root:
// no write calls or sample leakage, keyboard-only completion, reduced motion, small screens,
// accessible text alternative, WCAG 2.2 AA contrast in light and dark, and reopening.
import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import AxeBuilder from '@axe-core/playwright';
import { chromium, expect } from '@playwright/test';

import { vaultDigest } from '../../e2e/support/disk.ts';
import { startUi, sync } from '../../e2e/support/exograph.ts';
import { CONFIG } from '../../e2e/support/vaults.ts';

const DURATIONS = ['--duration-fast', '--duration-base', '--duration-slow', '--duration-live'];
const PRIVATE_TEXT = /person\/bob|budget\.md|Private budget|Budget approved/i;
const SAMPLE_TEXT =
  /Larkspur|releases\/schedule\.md|support\/handoff\.md|release-meeting\.md|last-three-releases\.md|sample\/larkspur/i;
const ALLOWED_READ_CALLS = new Set([
  'GET /api/session',
  'GET /api/graph',
  'GET /api/review',
  'GET /api/events',
  'GET /api/trace',
  'POST /api/status',
  'POST /api/read',
  'POST /api/links',
  'POST /api/review',
  'POST /api/search',
]);

function safeDecode(text) {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}

function hasSampleLeak(url, body = '') {
  if (SAMPLE_TEXT.test(url.pathname) || SAMPLE_TEXT.test(safeDecode(url.pathname))) return true;
  if (SAMPLE_TEXT.test(url.search) || SAMPLE_TEXT.test(safeDecode(url.search))) return true;
  for (const [key, value] of url.searchParams.entries()) {
    if (SAMPLE_TEXT.test(key) || SAMPLE_TEXT.test(value)) return true;
  }
  return SAMPLE_TEXT.test(body) || SAMPLE_TEXT.test(safeDecode(body));
}

// Self-check: percent-encoded sample paths must be caught by the leakage detector.
assert.equal(
  hasSampleLeak(new URL('http://example.test/api/graph?note=support%2Fhandoff.md')),
  true,
);
assert.equal(hasSampleLeak(new URL('http://example.test/api/graph?note=roadmap.md')), false);

async function checkAxe(page, label) {
  const result = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze();
  assert.equal(
    result.violations.length,
    0,
    `${label}: ${result.violations.map((v) => `${v.id}: ${v.help}`).join('; ')}`,
  );
}

async function checkReducedMotion(page) {
  const durations = await page.evaluate(
    (names) =>
      names.map((n) => {
        const v = getComputedStyle(document.documentElement).getPropertyValue(n).trim();
        return v.endsWith('ms') ? Number.parseFloat(v) : Number.parseFloat(v) * 1000;
      }),
    DURATIONS,
  );
  assert.deepEqual(durations, [0, 0, 0, 0]);
  const moving = await page.evaluate(() => {
    const out = [];
    for (const el of document.querySelectorAll('*')) {
      const s = getComputedStyle(el);
      const t = s.transitionDuration.split(',').some((d) => Number.parseFloat(d) > 0);
      const a =
        s.animationName !== 'none' &&
        s.animationDuration.split(',').some((d) => Number.parseFloat(d) > 0);
      if (t || a) out.push(el.tagName);
    }
    return out;
  });
  assert.deepEqual(moving, []);
}

async function tabTo(page, role, name, { reverse = false, limit = 40 } = {}) {
  const target = page.getByRole(role, { name });
  const key = reverse ? 'Shift+Tab' : 'Tab';
  for (let i = 0; i < limit; i += 1) {
    if (await target.evaluate((el) => el === document.activeElement)) return target;
    await page.keyboard.press(key);
  }
  throw new Error(`Could not reach ${role} "${name}" by ${key} within ${String(limit)} presses`);
}

const browser = await chromium.launch();
const home = mkdtempSync(join(tmpdir(), 'exograph-welcome-'));
const root = join(home, 'project');
process.env.HOME = home;

try {
  const aliceVault = join(root, 'vaults', 'person', 'alice');
  const bobVault = join(root, 'vaults', 'person', 'bob');
  mkdirSync(aliceVault, { recursive: true });
  mkdirSync(bobVault, { recursive: true });
  writeFileSync(join(root, 'exograph.toml'), CONFIG);
  writeFileSync(
    join(aliceVault, 'roadmap.md'),
    '# Roadmap\n\n## Observations\n\n- [decision] Keep local indexes disposable #stated\n',
  );
  writeFileSync(
    join(bobVault, 'budget.md'),
    '# Private budget\n\n## Observations\n\n- [fact] Budget approved #stated\n',
  );
  sync(root);
  const before = vaultDigest(root);
  const ui = await startUi(root, 'person:alice');

  try {
    for (const theme of ['light', 'dark']) {
      const context = await browser.newContext({
        colorScheme: theme,
        reducedMotion: 'reduce',
        viewport: { width: 360, height: 640 },
      });
      const page = await context.newPage();
      const apiCalls = [];
      const sampleLeaks = [];
      let inFlight = 0;
      const isStream = (url) => url.pathname === '/api/events';
      page.on('request', (req) => {
        const url = new URL(req.url());
        if (url.pathname.startsWith('/api/')) {
          const body = req.postData() ?? '';
          apiCalls.push(`${req.method()} ${url.pathname}`);
          if (hasSampleLeak(url, body)) {
            sampleLeaks.push(`${req.method()} ${url.pathname}${url.search}`);
          }
          if (!isStream(url)) inFlight += 1;
        }
      });
      const done = (req) => {
        const url = new URL(req.url());
        if (url.pathname.startsWith('/api/') && !isStream(url))
          inFlight = Math.max(0, inFlight - 1);
      };
      page.on('requestfinished', done);
      page.on('requestfailed', done);

      // Open populated root with a selection, then reopen walkthrough with selection preserved.
      await page.goto(ui.link('/atlas?vault=person%2Falice&note=roadmap.md&walkthrough=1'));
      await expect(page.getByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
      await expect(page.getByText('No notes you can read yet.')).toHaveCount(0);
      await expect(page.locator('body')).not.toContainText(PRIVATE_TEXT);

      await checkReducedMotion(page);
      const overflowBefore = await page.evaluate(
        () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
      );
      assert.equal(overflowBefore, false, `${theme}: horizontal overflow at 360px before steps`);

      // Wait for initial non-SSE Atlas read requests to settle on this isolated quiescent root
      // before starting walkthrough interactions; interactions inside the walkthrough must
      // initiate zero API calls.
      await expect.poll(() => inFlight, { timeout: 5000 }).toBe(0);
      const callsBeforeWalkthrough = apiCalls.length;

      // Pure keyboard-only completion (Tab / Shift+Tab / Enter — no .focus() or .click()).
      await expect(page.getByRole('heading', { level: 1, name: 'Sample memory' })).toBeInViewport();
      const inSight = (name) =>
        expect(page.getByRole('button', { name, exact: true })).toBeInViewport({ ratio: 1 });
      const keepThursday = await tabTo(page, 'button', 'Keep Thursday guess');
      await expect(keepThursday).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page.getByText(/unverified AI inference/)).toBeVisible();
      await inSight('Kept Thursday guess');
      await inSight('Change to Wednesday');

      const change = await tabTo(page, 'button', 'Change to Wednesday', { reverse: true });
      await expect(change).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page.getByText('Superseded', { exact: true })).toBeVisible();
      await expect(page.getByText(/We ship on Wednesdays/)).toBeVisible();
      await inSight('Changed to Wednesday');
      await inSight('Follow the correction');

      const follow = await tabTo(page, 'button', 'Follow the correction');
      await expect(follow).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page.getByText(/Staff two support engineers on Wednesday/)).toBeVisible();
      await inSight('Correction followed');
      await inSight('Inspect why Thursday no longer holds');

      const inspect = await tabTo(page, 'button', 'Inspect why Thursday no longer holds');
      await expect(inspect).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(
        page.getByText('Missing record is not a negative result', { exact: true }),
      ).toBeVisible();
      await inSight('Evidence inspected');
      await checkAxe(page, `walkthrough visual (${theme})`);

      const overflowAfter = await page.evaluate(
        () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
      );
      assert.equal(overflowAfter, false, `${theme}: horizontal overflow at 360px at step 3`);

      const textToggle = await tabTo(page, 'button', 'Text alternative');
      await expect(textToggle).toBeFocused();
      await expect(textToggle).toHaveAttribute('aria-pressed', 'false');
      await page.keyboard.press('Enter');
      await expect(textToggle).toHaveAttribute('aria-pressed', 'true');
      const textRegion = page.getByRole('region', { name: 'Accessible text alternative' });
      await expect(textRegion).toBeVisible();
      await expect(textRegion).toContainText(/l2 supersedes l1/);
      await expect(textRegion).toContainText(/Missing record is not a negative result/);
      await checkAxe(page, `walkthrough text alternative (${theme})`);

      // Reset sample via Shift+Tab + Enter.
      const reset = await tabTo(page, 'button', 'Reset sample', { reverse: true });
      await expect(reset).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page.getByText('Superseded', { exact: true })).toHaveCount(0);
      await expect(textRegion).toHaveCount(0);

      // Zero API calls of any kind occurred during walkthrough interactions.
      assert.deepEqual(
        apiCalls.slice(callsBeforeWalkthrough),
        [],
        `${theme}: unexpected API calls during walkthrough`,
      );

      await checkReducedMotion(page);
      await expect(page.locator('body')).not.toContainText(PRIVATE_TEXT);

      // Pressing Escape on the standalone walkthrough must not clear the preserved Atlas selection.
      await page.keyboard.press('Escape');
      await expect(page.getByRole('heading', { level: 1, name: 'Sample memory' })).toBeVisible();
      await expect(page).toHaveURL(/vault=person%2Falice&note=roadmap\.md&walkthrough=1/);

      // Return to the populated project via Shift+Tab + Enter.
      const exitButton = await tabTo(page, 'button', 'Return to current project', {
        reverse: true,
      });
      await expect(exitButton).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeVisible();
      await expect(page).toHaveURL(/vault=person%2Falice&note=roadmap\.md$/);
      await expect(page.locator('body')).not.toContainText(PRIVATE_TEXT);

      // Verify Command Palette recent items contain no sample notes.
      await page.keyboard.press('ControlOrMeta+k');
      const palette = page.getByRole('dialog', { name: 'Command palette' });
      await expect(palette).toBeVisible();
      await expect(palette).not.toContainText(SAMPLE_TEXT);
      await page.keyboard.press('Escape');

      // Every API call in the entire session stayed strictly within the read-only allowlist
      // and carried no sample identifiers (raw or percent-encoded) in URLs or request bodies.
      const unexpected = apiCalls.filter((call) => !ALLOWED_READ_CALLS.has(call));
      assert.deepEqual(unexpected, [], `${theme}: unexpected non-read API calls`);
      assert.deepEqual(sampleLeaks, [], `${theme}: sample data leaked into API request`);
      await context.close();
    }

    assert.deepEqual(vaultDigest(root), before);
    console.log(
      'Walkthrough verified in Chromium (light & dark, 360px, reduced motion, keyboard-only, populated root, zero writes, axe-core clean).',
    );
  } finally {
    await ui.stop();
  }
} finally {
  await browser.close();
  rmSync(home, { recursive: true, force: true });
}
