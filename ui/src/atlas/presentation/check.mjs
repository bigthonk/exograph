// Run from ui/ with EXOGRAPH_BIN set to the portable UI build. Only invented notes.
import assert from 'node:assert/strict';
import { setTimeout as sleep } from 'node:timers/promises';
import { chromium, expect } from '@playwright/test';
import {
  makeFixtureRoot,
  removeRoot,
  startUi,
  StdioAgent,
  answered,
} from '../../../e2e/support/exograph.ts';

const seconds = Number(process.argv[2] ?? 10);
assert(Number.isFinite(seconds) && seconds >= 5);
const root = makeFixtureRoot('presentation');
let browser, server, agent;
try {
  server = await startUi(root, 'person:alice');
  agent = await StdioAgent.start(root, 'agent:alice-assistant', 'person:alice');
  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const errors = [];
  const streams = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/events') streams.push(request);
  });
  await page.addInitScript(() => {
    window.voices = 0;
    window.paints = 0;
    const clear = CanvasRenderingContext2D.prototype.clearRect;
    CanvasRenderingContext2D.prototype.clearRect = function (...args) {
      if (this.canvas.closest('[aria-label="Graph display"]')) window.paints++;
      return clear.apply(this, args);
    };
    window.contexts = [];
    window.AudioContext = class extends AudioContext {
      constructor(...args) {
        super(...args);
        window.contexts.push(this);
      }
      createOscillator() {
        window.voices++;
        return super.createOscillator();
      }
    };
    // Simulate a browser refusing fullscreen.
    Element.prototype.requestFullscreen = () => Promise.reject(new Error());
  });
  const button = (name) => page.getByRole('button', { name, exact: true });
  const settings = button('Display and sound');
  const open = async () => {
    await settings.click();
    await button('Open display').click();
  };
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  async function metric(name) {
    const { metrics } = await cdp.send('Performance.getMetrics');
    return metrics.find((entry) => entry.name === name).value;
  }
  async function measure(label) {
    const from = await metric('TaskDuration');
    await sleep(seconds * 1000);
    const cpu = (100 * ((await metric('TaskDuration')) - from)) / seconds;
    console.log(label, cpu.toFixed(2) + '% renderer main thread over ' + seconds + ' s');
  }
  async function expectStill(label) {
    await sleep(500);
    const paints = await page.evaluate(() => window.paints);
    assert(paints > 0);
    await measure(label);
    assert.equal(await page.evaluate(() => window.paints), paints);
  }
  const search = async () => {
    const result = await agent.call('search', { query: 'platformword', scope: ['notes'] });
    assert(answered(result));
  };
  await page.goto(server.link('/atlas?vault=team%2Fplatform'));
  await page.waitForFunction(
    () => Number(document.querySelector('[data-atlas-held]')?.dataset.atlasHeld) >= 1200,
  );
  await expect(settings).toBeVisible();
  // Islands at the fit zoom can have no individual discs to animate.
  await page.getByRole('treeitem', { name: /^team\/platform,/ }).click();
  await sleep(500);
  for (let i = 0; i < 9; i++) {
    await button('Zoom in').click();
    await sleep(350);
  }
  await settings.focus();
  await page.keyboard.press('Enter');
  const motion = page.getByLabel('Idle motion');
  await expect(motion).toBeFocused();
  await page.keyboard.press('Control+k');
  const commands = page.getByRole('dialog', { name: 'Command palette' }).getByRole('combobox');
  await expect(commands).toBeFocused();
  await commands.click({ trial: true });
  await page.keyboard.press('Escape');
  await expect(motion).toBeFocused();
  await motion.check();
  await button('Done').click();
  await page.mouse.move(1, 1);
  const idle = page.getByTestId('atlas-ambient');
  await expect(idle).toBeAttached();
  await sleep(5000);
  await expect.poll(() => idle.evaluate((c) => c.width), { timeout: 6000 }).toBeGreaterThan(300);
  await measure('Idle motion');
  await open();
  await expect(idle).toHaveCount(0);
  await page.keyboard.press('f');
  await expect(page.getByText(/browser refused full screen/)).toBeVisible();
  const file = page.waitForEvent('download');
  await button('Save illustration as wallpaper').click();
  assert.equal((await file).suggestedFilename(), 'exograph-wallpaper.png');
  await button('Show my graph').click();
  await expect(page.getByText(/^Your graph · [\d,]+ notes/)).toBeVisible();
  await search();
  await sleep(1200);
  assert.equal(await page.evaluate(() => window.contexts.length), 0);
  await button('Sound').focus();
  await page.keyboard.press('Enter');
  await expect(button('Sound')).toHaveAttribute('aria-pressed', 'true');
  await search();
  await page.waitForFunction(() => window.voices > 0);
  await sleep(300);
  assert.equal(await page.evaluate(() => window.voices), 1);
  await sleep(2000);
  await measure('Private display at rest');
  await page.keyboard.press('c');
  await expect(button('Uncover')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(button('Uncover')).toBeVisible();
  await button('Uncover').click();
  await expect(page.getByText('Illustration, not your graph')).toBeVisible();
  await page.keyboard.press('Control+k');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog', { name: 'Command palette' })).toHaveCount(0);
  await expect(settings).toBeFocused();
  await page.waitForFunction(() => window.contexts.every((ctx) => ctx.state === 'closed'));
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await settings.click();
  await button('Show anonymous size ring').click();
  await expect(page.getByText(/200\+ selected notes/)).toBeVisible();
  await page.keyboard.press('Escape');
  await open();
  await expectStill('Reduced motion');
  await button('Show my graph').press('Enter');
  await expect(page.getByText(/^Your graph · [\d,]+ notes/)).toBeVisible();
  // A headless tab remains visible. Send the same visibility changes as a browser.
  const hide = (hidden) =>
    page.evaluate((value) => {
      Object.defineProperty(document, 'visibilityState', {
        configurable: true,
        value: value ? 'hidden' : 'visible',
      });
      Object.defineProperty(document, 'hidden', { configurable: true, value });
      document.dispatchEvent(new Event('visibilitychange'));
    }, hidden);
  assert.equal(streams.length, 1);
  const released = page.waitForEvent('requestfailed', (request) => request === streams[0]);
  await hide(true);
  await released;
  const missed = 'whilehidden';
  assert(answered(await agent.call('search', { query: missed, scope: ['notes'] })));
  await expectStill('Simulated hidden tab');
  assert.equal(streams.length, 1);
  await hide(false);
  await expect.poll(() => streams.length).toBe(2);
  assert(streams[1].headers()['last-event-id']);
  const drawer = page.locator('[data-trace-drawer]');
  await expect(drawer).toContainText(missed);
  await expect(drawer.locator('[aria-live="polite"]')).not.toContainText(missed);
  await expect(page.getByText('Illustration, not your graph')).toBeVisible();
  await page.keyboard.press('Escape');
  await settings.click();
  await page.getByLabel('Idle motion').uncheck();
  await button('Done').click();
  const listeners = async () => {
    await sleep(500);
    await cdp.send('HeapProfiler.collectGarbage');
    return metric('JSEventListeners');
  };
  const before = await listeners();
  for (let i = 0; i < 15; i++) {
    await open();
    await button('Show my graph').click();
    await button('Close').click();
  }
  const after = await listeners();
  console.log('Listeners before/after 15 cycles', before, after);
  assert(after <= before);
  // Opening and closing the display never adds a stream of its own.
  assert.equal(streams.length, 2);
  assert.deepEqual(errors, []);
  await expect(idle).toHaveCount(0);
  await measure('After exit');
} finally {
  await browser?.close();
  await agent?.stop();
  await server?.stop();
  removeRoot(root);
}
