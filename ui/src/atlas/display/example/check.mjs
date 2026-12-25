// Runs the example in a real browser and checks what jsdom cannot show: how much work a
// long quiet session does, that a hidden or still one does none, full screen granted and
// refused, the wallpaper file, and that nothing asks the network. From ui/:
//
//   npx playwright install chromium-headless-shell
//   node src/atlas/display/example/check.mjs [--seconds 40] [--shots <dir>]
//
// A headless page is never really hidden and never loses the focus, so those two are
// told to the page by the events a browser would send.

import { readFile } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

import { chromium } from '@playwright/test';
import { createServer } from 'vite';

const { values } = parseArgs({
  options: { seconds: { type: 'string', default: '40' }, shots: { type: 'string' } },
});
const seconds = Number(values.seconds);
const ui = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../../..');
const failures = [];
const check = (what, ok, detail = '') => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}${detail && ` (${detail})`}`);
  if (!ok) failures.push(what);
};

const vite = await createServer({
  root: ui,
  logLevel: 'error',
  server: { port: 0, strictPort: false, hmr: false, watch: null },
});
await vite.listen();
const origin = `http://localhost:${vite.httpServer.address().port}`;
const example = `${origin}/src/atlas/display/example/`;
const browser = await chromium.launch();

/** Counts what the page asks the browser to run later. */
function countWork() {
  window.work = { frames: 0, timers: 0 };
  const frame = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = (run) => {
    window.work.frames += 1;
    return frame(run);
  };
  const timeout = window.setTimeout.bind(window);
  window.setTimeout = (run, ms, ...rest) => {
    window.work.timers += 1;
    return timeout(run, ms, ...rest);
  };
}

async function visit({ open = true, ...options } = {}) {
  const context = await browser.newContext({
    viewport: { width: 1920, height: 1080 },
    reducedMotion: 'no-preference',
    acceptDownloads: true,
    ...options,
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.addInitScript(countWork);
  await page.goto(example);
  await page.getByRole('button', { name: 'Open the display' }).waitFor();
  if (open) await page.getByRole('button', { name: 'Open the display' }).click();
  return { page, errors, press: (name) => page.getByRole('button', { name }).click() };
}

/** What the page does in `seconds`, once the controls have stepped aside. */
async function measure(page) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  await new Promise((done) => setTimeout(done, 5000));
  const read = async () => {
    await cdp.send('HeapProfiler.collectGarbage');
    const { metrics } = await cdp.send('Performance.getMetrics');
    const get = (name) => metrics.find((m) => m.name === name).value;
    const work = await page.evaluate(() => ({ ...window.work }));
    return { ...work, heap: get('JSHeapUsedSize'), listeners: get('JSEventListeners') };
  };
  const busy = async () => {
    const { metrics } = await cdp.send('Performance.getMetrics');
    return metrics.find((m) => m.name === 'TaskDuration').value;
  };
  const before = await read();
  const start = await busy();
  await new Promise((done) => setTimeout(done, seconds * 1000));
  const cpu = ((await busy()) - start) / seconds;
  const after = await read();
  return {
    frames: (after.frames - before.frames) / seconds,
    timers: after.timers - before.timers,
    cpu: cpu * 100,
    heap: (after.heap - before.heap) / 1024,
    listeners: after.listeners - before.listeners,
  };
}
const told = (m) =>
  `${m.frames.toFixed(1)} frames/s, ${m.timers} timers, main thread ${m.cpu.toFixed(2)}%, heap ${m.heap >= 0 ? '+' : ''}${m.heap.toFixed(0)} KiB in ${seconds} s`;

const hide = (page, hidden) =>
  page.evaluate((value) => {
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      get: () => (value ? 'hidden' : 'visible'),
    });
    document.dispatchEvent(new Event('visibilitychange'));
  }, hidden);
const pixels = (page) =>
  page.evaluate(() => document.querySelector('canvas').toDataURL('image/png'));

const scenarios = {
  async 'left alone with the illustration'() {
    const { page, errors } = await visit();
    const m = await measure(page);
    check('illustration: moves, below 10 frames/s and 10% of a core', m.frames > 1 && m.frames < 10 && m.cpu < 10, told(m)); // prettier-ignore
    check('illustration: heap and listeners stay', m.heap < 1024 && m.listeners === 0);
    check('illustration: no page error', errors.length === 0, errors.join('; '));
  },

  async 'left alone with a private graph'() {
    const { page, press } = await visit();
    await press('Show my graph');
    const m = await measure(page);
    check('private graph, a call each 2.5 s: below 20 frames/s and 15% of a core', m.frames > 1 && m.frames < 20 && m.cpu < 15, told(m)); // prettier-ignore
    check('private graph: heap stays', m.heap < 1024);
  },

  async 'hidden, then back'() {
    const { page, press } = await visit();
    await press('Show my graph');
    await hide(page, true);
    const m = await measure(page);
    check('hidden: no frame and no timer', m.frames === 0 && m.timers === 0, told(m));
    const stats = await page.evaluate(() => window.ambientExample.stats());
    check('hidden: the private source is closed', !stats.open);
    await hide(page, false);
    const before = await page.evaluate(() => window.work.frames);
    await page.waitForTimeout(7000);
    check('back: it moves again', (await page.evaluate(() => window.work.frames)) > before);
  },

  async 'reduced motion'() {
    const { page } = await visit({ reducedMotion: 'reduce' });
    const m = await measure(page);
    check('reduced motion: no frame and no timer', m.frames === 0 && m.timers === 0, told(m));
  },

  async 'privacy, recovery and files'() {
    const { page, press, errors } = await visit();
    const asked = [];
    page.on('request', (request) => asked.push(request.url()));
    const invented = await pixels(page);
    if (values.shots) await page.screenshot({ path: join(values.shots, 'illustration.png') });
    await press('Show my graph');
    await page.getByText(/^Your graph · \d+ notes$/).waitFor();
    await page.waitForTimeout(100);
    check('private graph: another picture', (await pixels(page)) !== invented);
    if (values.shots) await page.screenshot({ path: join(values.shots, 'private.png') });

    await page.evaluate(() => window.ambientExample.lose());
    await page.getByText(/disconnected, as of/).waitFor();
    await page.evaluate(() => window.ambientExample.recover());
    await page.getByText(/^Your graph · \d+ notes$/).waitFor();
    check('lost stream: says so, and recovers', true);

    // Read in the same task as the event: the wipe waits for nothing.
    const left = await page.evaluate(() => {
      window.dispatchEvent(new Event('blur'));
      return document.querySelector('canvas').toDataURL('image/png');
    });
    check('blur: the canvas holds the illustration again in the same task', left === invented);

    await press('Show my graph');
    await page.keyboard.press('c');
    if (values.shots) await page.screenshot({ path: join(values.shots, 'covered.png') });
    check('cover: the graph is gone below it too', (await pixels(page)) === invented);
    await page.keyboard.press('Escape');
    check('cover: Escape leaves it on', await page.getByText('Display covered').isVisible());
    await press('Uncover');

    await press('Full screen');
    await page.waitForFunction(() => document.fullscreenElement?.getAttribute('role') === 'dialog');
    await press('Leave full screen');
    await page.waitForFunction(() => document.fullscreenElement === null);
    check('full screen: granted, and left', true);

    const [download] = await Promise.all([
      page.waitForEvent('download'),
      press('Save illustration as wallpaper'),
    ]);
    const png = await readFile(await download.path());
    if (values.shots) await download.saveAs(join(values.shots, 'wallpaper.png'));
    const chunks = new Set();
    for (let at = 8; at < png.length; at += 12 + png.readUInt32BE(at)) {
      chunks.add(png.toString('latin1', at + 4, at + 8));
    }
    // Headless Chromium's screen is the viewport.
    check('wallpaper: a PNG of the screen, with no text or date in it', png.readUInt32BE(16) === 1920 && png.readUInt32BE(20) === 1080 && ['tEXt', 'zTXt', 'iTXt', 'tIME', 'eXIf'].every((c) => !chunks.has(c)), `${png.readUInt32BE(16)}x${png.readUInt32BE(20)}, ${[...chunks].join(' ')}`); // prettier-ignore

    for (let i = 0; i < 30; i++) {
      await press('Close');
      await press('Open the display');
    }
    const cdp = await page.context().newCDPSession(page);
    await cdp.send('Performance.enable');
    const count = async () => {
      await cdp.send('HeapProfiler.collectGarbage');
      const { metrics } = await cdp.send('Performance.getMetrics');
      return metrics.find((m) => m.name === 'JSEventListeners').value;
    };
    const listeners = await count();
    for (let i = 0; i < 30; i++) {
      await press('Close');
      await press('Open the display');
    }
    check('closed and opened 30 times: as many listeners', (await count()) === listeners, String(listeners)); // prettier-ignore
    check('after that: the same illustration', (await pixels(page)) === invented);
    check('the network: nothing asked', asked.every((u) => u.startsWith('blob:')), asked.join(' ')); // prettier-ignore
    check('no page error', errors.length === 0, errors.join('; '));
  },

  async 'full screen refused'() {
    const page = await (await browser.newContext()).newPage();
    await page.goto(example);
    await page.setContent(
      `<iframe src="${example}" allow="fullscreen 'none'" width="1000" height="700"></iframe>`,
    );
    const frame = page.frameLocator('iframe');
    await frame.getByRole('button', { name: 'Open the display' }).click();
    await frame.getByRole('button', { name: 'Full screen' }).click();
    await frame.getByText('The browser refused full screen').waitFor();
    await frame.getByRole('button', { name: 'Pause' }).click();
    check('full screen refused: says so, and goes on', true);
  },
};

// Each in a context, and so a process, of its own: they do not count each other's work.
await Promise.all(
  Object.entries(scenarios).map(async ([name, run]) => {
    try {
      await run();
    } catch (error) {
      check(name, false, String(error));
    }
  }),
);
await browser.close();
await vite.close();
console.log(failures.length === 0 ? 'all checks passed' : `${failures.length} failed`);
process.exit(failures.length === 0 ? 0 : 1);
