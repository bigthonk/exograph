import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');
const atlas = new URL('index.html', import.meta.url);
const canonical = new URL('../../demo/atlas-sample/graph.json', import.meta.url);
const sample = JSON.parse(readFileSync(canonical));
const nodes = Object.fromEntries(sample.nodes.map(n => [n.id, n]));
const friday = nodes['line-launch-friday'];
const thursday = nodes['line-launch-thursday'];

test('the file-compatible script carries exactly the validated Kestrel export', () => {
  execFileSync('python3', [fileURLToPath(new URL('graph.py', canonical))]);
  assert.equal(readFileSync(new URL('kestrel.js', atlas), 'utf8'),
    'const kestrel = ' + readFileSync(canonical, 'utf8'));
});

async function open(t, options) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const context = await browser.newContext({ offline: true, hasTouch: true, ...options });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const errors = [];
  const allowed = new Set(['index.html', 'atlas.css', 'atlas.js', 'kestrel.js', '../style.css',
    '../favicon.svg', '../index.html', '../copy.js', '../launch-hero/atlas.svg', '../demo/index.html',
    '../demo/demo.js', '../demo/replay.js', '../demo/demo.css']
    .map(name => new URL(name, atlas).href));
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => {
    if (!allowed.has(request.url()) || request.method() !== 'GET') errors.push(request.resourceType());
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
    // Compact labels extend beyond the fixed touch targets.
    const boxes = buttons.map(b => {
      const box = b.getBoundingClientRect();
      const label = b.querySelector('span').getBoundingClientRect();
      if (!label.width) return box;
      return {
        left: Math.min(box.left, label.left), right: Math.max(box.right, label.right),
        top: Math.min(box.top, label.top), bottom: Math.max(box.bottom, label.bottom),
      };
    });
    return buttons.filter((button, i) => {
      const a = boxes[i];
      const target = button.getBoundingClientRect();
      // Leave space for the shared three-pixel focus outline and its offset.
      return target.left < field.left + 6 || target.right > field.right - 6 ||
        target.top < field.top + 6 || target.bottom > field.bottom - 6 ||
        a.left < field.left || a.right > field.right ||
        a.top < field.top || a.bottom > field.bottom ||
        boxes.slice(i + 1).some(b => b.left < a.right && a.left < b.right &&
          b.top < a.bottom && a.top < b.bottom);
    }).map(b => b.getAttribute('aria-label'));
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
    await expect(detail).toContainText(sample.summary);
    await expect(detail).toContainText(sample.events.at(-1).summary);
    await expect(detail).toContainText('Relay · inferred');
    await expect(page.getByText(/simulated assistants/)).toBeVisible();
    const scan = await new AxeBuilder({ page }).analyze();
    assert.deepEqual(scan.violations.map(v => [v.id, v.nodes.map(n => n.target)]), []);
    const overflow = () => page.locator('.tools button:visible, .timeline button, #detail, blockquote')
      .evaluateAll(elements => elements.filter(el => {
        const rect = el.getBoundingClientRect();
        return rect.left < 0 || rect.right > innerWidth || el.scrollWidth > el.clientWidth;
      }).map(el => el.textContent));
    assert.deepEqual(await overflow(), []);
    await checkMap(page, 29, 45);
    const weekPosition = () => button('Launch week').evaluate(b => [b.style.left, b.style.top]);
    const start = await weekPosition();

    await button(friday.label).tap();
    await expect(button(friday.label)).toHaveAttribute('aria-pressed', 'true');
    await expect(detail).toContainText(friday.text);
    await expect(detail).toContainText('Alice · stated');
    await expect(detail).toContainText(friday.ref.note + '#' + friday.ref.line);
    await expect(detail).toContainText('Launch on Friday replaces Launch on Thursday');
    await expect(detail).toContainText('Relay found Launch on Friday');
    await expect(button('Scout')).toHaveCount(0);
    await expect.poll(() => button(friday.label).evaluate(b => b.style.left)).toBe('50%');
    assert.deepEqual(await overflow(), []);
    await checkMap(page, 6, 45);
    const faint = page.locator('#world path.faint');
    await expect(faint).toHaveCount(40);
    await expect(faint.first()).toHaveCSS('opacity', '0.12');
    await button('Rollout call').tap();
    const call = nodes['source-rollout-call'];
    await expect(detail).toContainText(call.text);
    await expect(detail).toContainText(call.ref.note);
    await button(friday.label).press('Enter');
    await button(thursday.label).press('Enter');
    await expect(detail).toContainText(thursday.text);
    await expect(detail).toContainText('Replaced');
    await page.keyboard.press('Escape');
    await expect(button(friday.label)).toBeFocused();
    // Wait for the return flight. Tapping a point while it's off screen
    // makes Playwright scroll it into view before dispatching the tap.
    await expect.poll(weekPosition).toEqual(start);
    await button('Zoom in').click();
    await expect(button('125% · Fit atlas')).toHaveText('125%');
    const viewport = page.locator('#viewport');
    const scroll = () => viewport.evaluate(el => [el.scrollLeft, el.scrollTop]);
    const offset = await scroll();
    assert.ok(offset.every(value => value > 0));
    await button('Launch week').tap();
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
    await button('Pilot paths in the build').tap();
    await expect(detail).toContainText(nodes['line-pilot-packs'].text);
    await expect(detail).toContainText('Scout · inferred');
    await button('build_pack').tap();
    const code = nodes['code-build-pack'];
    await expect(detail).toContainText(code.text);
    await expect(detail).toContainText(code.ref.commit);
    await expect(page.locator('#excerpt')).toHaveCSS('font-family', /monospace/);
    await expect(faint).toHaveCount(43);
    assert.deepEqual(await overflow(), []);
    await button('Back to atlas').click();
    await expect(button('Scout')).toBeFocused();

    await page.emulateMedia({ reducedMotion: 'reduce' });
    await button('Planning meeting').click();
    await expect(detail).toContainText(nodes['source-planning-meeting'].text);
    await button('Plan').click();
    await checkMap(page, 4, 3);
    await button('Maps').click();
    await checkMap(page, 10, 10);
    await button('Zoom in').click();
    await button('Theo').tap();
    await expect(detail).toContainText(sample.events[1].summary);
    await expect(detail).not.toContainText('reports');
    await button('Reset').click();
    await expect(button('100% · Fit atlas')).toBeVisible();
    await checkMap(page, 29, 45);
    assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
  });
}

test('every neighbourhood fits on a narrow phone and shows only its own links', async t => {
  const page = await open(t, { viewport: { width: 320, height: 720 }, reducedMotion: 'reduce' });
  for (const { id, label } of sample.nodes) {
    const button = page.getByRole('button', { name: label, exact: true });
    await button.press('Enter');
    await expect(page.locator('#title')).toHaveText(label);
    const links = sample.edges.filter(e => e.source === id || e.target === id);
    await expect(page.locator('#relations li')).toHaveText(links.map(e =>
      `${nodes[e.source].label} ${e.label ?? e.kind.replaceAll('_', ' ')} ${nodes[e.target].label}`));
    await checkMap(page, links.length + 1, sample.edges.length);
    await page.keyboard.press('Escape');
    await expect(button).toBeFocused();
  }
});

async function pauseClock(page) {
  const now = new Date('2026-01-01T00:00:00Z');
  await page.clock.install({ time: now });
  await page.clock.pauseAt(new Date(now.getTime() + 60_000));
}

test('focus and replay animate without reduced motion', async t => {
  const page = await open(t, { reducedMotion: 'no-preference' });
  const current = page.getByRole('button', { name: friday.label, exact: true });
  const x = () => current.evaluate(b => parseFloat(b.style.left));
  const start = await x();
  await pauseClock(page);
  await current.press('Enter');
  await page.clock.runFor(200);
  const middle = await x();
  await page.clock.runFor(300);
  const end = await x();
  assert.ok(start < middle && middle < end);

  const original = page.getByRole('button', { name: thursday.label, exact: true });
  const dateX = () => original.evaluate(b => parseFloat(b.style.left));
  await page.getByRole('button', { name: 'Replay' }).press('Enter');
  await page.clock.runFor(500);
  const plan = await dateX();
  await page.clock.runFor(4700);
  const moving = await dateX();
  // The simulated clock controls script time, while CSS animations use real time.
  const theo = page.getByRole('button', { name: 'Theo', exact: true });
  assert.equal(await theo.evaluate(b => getComputedStyle(b, '::before').animationName), 'appear');
  await page.clock.runFor(300);
  const growth = await dateX();
  assert.ok(plan < moving && moving < growth);
});

test('step through growth and correction, pause and replay without motion', async t => {
  const page = await open(t, { viewport: { width: 320, height: 720 }, reducedMotion: 'reduce' });
  const button = name => page.getByRole('button', { name, exact: true });
  const detail = page.getByRole('status');
  await pauseClock(page);
  await button('Replay').click();
  await button('Pause').click();
  await page.clock.fastForward(15000);
  await checkMap(page, 4, 3);
  await expect(detail).toContainText(thursday.text);
  await expect(button('Scout')).toHaveCount(0);
  await expect(button(friday.label)).toHaveCount(0);
  await button('Zoom in').click();
  await button('Resume').click();
  await expect(button('125% · Fit atlas')).toBeVisible();
  await page.clock.fastForward(6000);
  await expect(button('125% · Fit atlas')).toBeVisible();
  await button('125% · Fit atlas').click();
  const visible = new Set(sample.events[0].nodeIds);
  for (const [i, event] of sample.events.entries()) {
    if (!i) continue;
    if (i > 1) await page.clock.fastForward(5000);
    for (const id of event.nodeIds) visible.add(id);
    const links = sample.edges.filter(e => visible.has(e.source) && visible.has(e.target));
    await checkMap(page, visible.size, links.length);
    await expect(page.locator('.current span')).toBeVisible();
    await expect(detail).toContainText(event.summary);
    await expect(page.locator('#steps [aria-current="step"]')).toHaveText(
      ['Plan', 'Maps', 'Access', 'Reports', 'Checklist', 'Screen', 'Correction', 'Handoff', 'Growth'][i]);
    if (i < 6) await expect(button(friday.label)).toHaveCount(0);
    if (i < 7) await expect(button('Relay')).toHaveCount(0);
    if (i < 8) await expect(button('Launch week')).toHaveCount(0);
  }
  await button('Launch week').tap();
  await expect(detail).toContainText('Launch week mentions Trail reports');
  await expect(detail).toContainText('Launch week mentions First screen');
  await button('Replay').click();
  await button(thursday.label).click();
  assert.equal(await button(thursday.label).evaluate(b => b.style.left), '50%');
  await page.clock.fastForward(15000);
  await expect(button('Resume')).toBeVisible();
  await expect(detail).not.toContainText('Replaced');
  assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
  await expect(detail).not.toContainText('Friday');
  await button('Correction').click();
  await expect(detail).toContainText(friday.text);
  await expect(detail).toContainText('Alice · stated');
  await button('Handoff').click();
  await expect(detail).toContainText(sample.events[7].summary);
  await button('Plan').click();
  await expect(detail).toContainText(thursday.text);
  await button('Resume').click();
  await button('Reset').click();
  await page.clock.fastForward(15000);
  await expect(detail).toContainText(sample.summary);
  await expect(button('Replay')).toBeVisible();
  await checkMap(page, 29, 45);
});

async function checkInstall(page) {
  // The original demo also has an #install, on the link itself.
  await expect(page).toHaveURL(new URL('../index.html#install', atlas).href);
  await expect(page.locator('section#install')).toBeInViewport();
}

test('the correction and links remain readable without scripts', async t => {
  const page = await open(t, { javaScriptEnabled: false });
  for (const text of ['Thursday 3 June', 'Friday 4 June', 'rollout call', 'Alice', 'Relay', 'inference']) {
    await expect(page.getByRole('main')).toContainText(text);
  }
  await expect(page.getByRole('button')).toHaveCount(0);
  await page.getByRole('link', { name: 'Install Exograph' }).click();
  await checkInstall(page);
});

test('follow both routes to installation from the offline explorer', async t => {
  const page = await open(t);
  await page.keyboard.press('Tab');
  await expect(page.locator('header a')).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: 'Zoom out' })).toBeFocused();
  await page.getByRole('link', { name: 'Install Exograph' }).press('Enter');
  await checkInstall(page);
  await page.goBack();
  const demo = page.getByRole('link', { name: 'Try the original demo' });
  await expect(demo).toHaveCSS('text-decoration-line', 'underline');
  await demo.tap();
  await expect(page).toHaveURL(new URL('../demo/index.html', atlas).href);
  await page.locator('#next').click();
  await page.locator('#fresh').click();
  await page.locator('#install').click();
  await checkInstall(page);
});
