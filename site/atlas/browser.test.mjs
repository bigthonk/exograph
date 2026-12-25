import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');
const atlas = new URL('tests/index.html', import.meta.url);
const sample = JSON.parse(readFileSync(new URL('../../demo/memory/replay-v1.json', import.meta.url)));
const [plan, guess, correction] = sample.events;

async function open(t, options) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const context = await browser.newContext({ offline: true, hasTouch: true, ...options });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (!request.url().startsWith('file:')) errors.push(request.url());
  });
  t.after(() => assert.deepEqual(errors, []));
  await page.goto(atlas.href);
  return page;
}

async function checkMap(page, count, links) {
  const points = page.locator('.node:visible:not([inert])');
  await expect(points).toHaveCount(count);
  await expect(page.locator('#world path:visible')).toHaveCount(links);
  const clippedOrOverlapping = await points.evaluateAll(buttons => {
    const field = document.querySelector('#viewport').getBoundingClientRect();
    const boxes = buttons.map(b => b.getBoundingClientRect());
    return buttons.filter((button, i) => {
      const a = boxes[i];
      return a.left < field.left || a.right > field.right ||
        a.top < field.top || a.bottom > field.bottom ||
        boxes.slice(i + 1).some(b => b.left < a.right && a.left < b.right &&
          b.top < a.bottom && a.top < b.bottom);
    }).map(b => b.innerText);
  });
  assert.deepEqual(clippedOrOverlapping, []);
}

for (const [width, height, colorScheme] of [
  [320, 720, 'light'], [390, 844, 'dark'], [768, 1024, 'light'], [1280, 800, 'dark'],
]) {
  test(`trace Kestrel offline at ${width}px`, { timeout: 60_000 }, async t => {
    const page = await open(t, { viewport: { width, height }, colorScheme });
    const button = name => page.getByRole('button', { name, exact: true });
    const detail = page.getByRole('status');
    await expect(page.getByText('Fictional replay')).toBeVisible();
    await expect(detail).toContainText(correction.text);
    await expect(detail).toContainText('Alice · Planning update · No source note');
    await expect(detail).toContainText('Thursday');
    await expect(detail).toContainText('unconfirmed');
    const scan = await new AxeBuilder({ page }).analyze();
    assert.deepEqual(scan.violations.map(v => [v.id, v.nodes.map(n => n.target)]), []);
    const overflow = () => page.locator('.tools button:visible, .timeline button, #detail, blockquote')
      .evaluateAll(elements => elements.filter(el => {
        const rect = el.getBoundingClientRect();
        return rect.left < 0 || rect.right > innerWidth || el.scrollWidth > el.clientWidth;
      }).map(el => el.textContent));
    assert.deepEqual(await overflow(), []);
    await checkMap(page, 9, 10);
    const projectPosition = () => button('Kestrel').evaluate(b => [b.style.left, b.style.top]);
    const start = await projectPosition();

    await button('Friday').tap();
    await expect(button('Friday')).toHaveAttribute('aria-pressed', 'true');
    await expect(detail).toContainText('Friday replaces Thursday');
    await expect(button('Scout')).toHaveCount(0);
    await expect.poll(() => button('Friday').evaluate(b => b.style.left)).toBe('50%');
    assert.deepEqual(await overflow(), []);
    await checkMap(page, 5, 10);
    const faint = page.locator('#world path.faint');
    await expect(faint).toHaveCount(6);
    await expect(faint.first()).toHaveCSS('opacity', '0.12');
    await button('Thursday').press('Enter');
    await expect(detail).toContainText(plan.text);
    await expect(detail).toContainText('Replaced');
    await page.keyboard.press('Escape');
    await expect(button('Friday')).toBeFocused();
    // Wait for the return flight. Tapping a point while it's off screen
    // makes Playwright scroll it into view before dispatching the tap.
    await expect.poll(projectPosition).toEqual(start);
    await button('Zoom in').click();
    await expect(button('125% · Fit atlas')).toHaveText('125%');
    const viewport = page.locator('#viewport');
    const scroll = () => viewport.evaluate(el => [el.scrollLeft, el.scrollTop]);
    const offset = await scroll();
    assert.ok(offset.every(value => value > 0));
    await button('Kestrel').tap();
    await button('Back to atlas').click();
    assert.deepEqual(await scroll(), offset);
    await button('Zoom out').press('Enter');
    await expect(button('Zoom out')).toBeFocused();
    await expect(button('Zoom out')).toBeDisabled();
    await expect(button('100% · Fit atlas')).toHaveText('100%');
    for (let i = 0; i < 4; i++) await button('Zoom in').press('Enter');
    await expect(button('Zoom in')).toBeFocused();
    await expect(button('Zoom in')).toBeDisabled();
    await button('244% · Fit atlas').click();
    await button('Scout').press('Space');
    await button('Review?').tap();
    await expect(detail).toContainText(guess.text);
    await expect(detail).toContainText('Scout · AI inference');
    await button('Checklist').tap();
    await expect(detail).toContainText(sample.source.text.trim().split('\n').at(-1));
    await expect(detail).toContainText(sample.source.note);
    await expect(faint).toHaveCount(9);
    await button('Back to atlas').click();
    await expect(button('Scout')).toBeFocused();

    await page.emulateMedia({ reducedMotion: 'reduce' });
    await button('Meeting').click();
    await expect(detail).toContainText('replaced the Thursday decision');
    await expect(detail).toContainText('Alice · Planning meeting · No source note');
    const background = page.locator('.node[data-kind="Project"]');
    assert.ok(await background.evaluate(b => parseFloat(b.style.top) < 30));
    await button('Plan').click();
    await checkMap(page, 4, 3);
    await button('Growth').click();
    await checkMap(page, 7, 6);
    assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
  });
}

test('focus and replay animate without reduced motion', async t => {
  const page = await open(t, { reducedMotion: 'no-preference' });
  const friday = page.getByRole('button', { name: 'Friday', exact: true });
  const x = () => friday.evaluate(b => parseFloat(b.style.left));
  const start = await x();
  const now = new Date('2026-01-01T00:00:00Z');
  await page.clock.install({ time: now });
  await page.clock.pauseAt(new Date(now.getTime() + 1000));
  await friday.press('Enter');
  await page.clock.runFor(200);
  const middle = await x();
  await page.clock.runFor(300);
  const end = await x();
  assert.ok(start < middle && middle < end);

  const thursday = page.getByRole('button', { name: 'Thursday', exact: true });
  const dateX = () => thursday.evaluate(b => parseFloat(b.style.left));
  await page.getByRole('button', { name: 'Replay' }).press('Enter');
  await page.clock.runFor(500);
  const plan = await dateX();
  await page.clock.runFor(4700);
  const moving = await dateX();
  // The simulated clock controls script time, while CSS animations use real time.
  const scout = page.getByRole('button', { name: 'Scout', exact: true });
  assert.equal(await scout.evaluate(b => getComputedStyle(b, '::before').animationName), 'appear');
  await page.clock.runFor(300);
  const growth = await dateX();
  assert.ok(growth < moving && moving < plan);
});

test('step through growth and correction, pause and replay without motion', async t => {
  const page = await open(t, { reducedMotion: 'reduce' });
  const button = name => page.getByRole('button', { name, exact: true });
  const detail = page.getByRole('status');
  await page.clock.install();
  await button('Replay').click();
  await button('Pause').click();
  await page.clock.fastForward(15000);
  await checkMap(page, 4, 3);
  await expect(detail).toContainText(plan.text);
  await expect(button('Scout')).toHaveCount(0);
  await expect(button('Friday')).toHaveCount(0);
  await button('Zoom in').click();
  await button('Resume').click();
  await expect(button('125% · Fit atlas')).toBeVisible();
  await page.clock.fastForward(6000);
  await expect(button('125% · Fit atlas')).toBeVisible();
  await button('125% · Fit atlas').click();
  await checkMap(page, 7, 6);
  await expect(detail).toContainText(guess.text);
  await expect(detail).toContainText('Scout · AI inference');
  await expect(button('Scout')).toBeVisible();
  await expect(button('Friday')).toHaveCount(0);
  await page.clock.fastForward(6000);
  await expect(detail).toContainText(correction.text);
  await expect(detail).toContainText('Alice · Planning update · No source note');
  await button('Replay').click();
  await button('Thursday').click();
  assert.equal(await button('Thursday').evaluate(b => b.style.left), '50%');
  await page.clock.fastForward(15000);
  await expect(button('Resume')).toBeVisible();
  await expect(detail).not.toContainText('Replaced');
  assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
  await button('Growth').click();
  await button('Alice').click();
  await expect(detail).toContainText(plan.text);
  await expect(detail).not.toContainText(guess.text);
  await button('Correction').click();
  await expect(detail).toContainText(correction.text);
  await button('Plan').click();
  await expect(detail).toContainText(plan.text);
});

test('the correction and its limits remain readable without scripts', async t => {
  const page = await open(t, { javaScriptEnabled: false });
  const main = page.getByRole('main');
  for (const text of ['Thursday', 'Friday', 'Alice', 'Scout', 'unconfirmed', 'review is still pending']) {
    await expect(main).toContainText(text);
  }
  await expect(page.getByRole('button')).toHaveCount(0);
});
