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
  // Nothing is edited while it runs (a null `watch` is lost when the settings are merged).
  server: { port: 0, strictPort: false, hmr: false, watch: { ignored: ['**'] } },
});
await vite.listen();
const origin = `http://localhost:${vite.httpServer.address().port}`;
const example = `${origin}/src/atlas/display/example/`;
const browser = await chromium.launch();

/** Counts what runs later on the page, and what it paints. */
function countWork() {
  window.work = { frames: 0, timers: 0, paints: 0 };
  const count = (kind, run) =>
    function (...args) {
      window.work[kind] += 1;
      return run.apply(this, args);
    };
  const frame = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = (run) => frame(count('frames', run));
  for (const name of ['setTimeout', 'setInterval']) {
    const later = window[name].bind(window);
    // All but the development server's own: its client pings the server every 30 seconds.
    window[name] = (run, ms, ...rest) =>
      later(new Error().stack.includes('/@vite/client') ? run : count('timers', run), ms, ...rest);
  }
  const canvas = CanvasRenderingContext2D.prototype;
  for (const name of ['fillRect', 'clearRect']) canvas[name] = count('paints', canvas[name]);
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
  // From before the first load, so that nothing asked on the way is missed.
  const asked = [];
  page.on('request', (r) => asked.push({ url: r.url(), type: r.resourceType() }));
  page.on('websocket', (socket) => asked.push({ url: socket.url(), type: 'websocket' }));
  await page.addInitScript(countWork);
  await page.goto(example);
  await page.getByRole('button', { name: 'Open the display' }).waitFor();
  if (open) await page.getByRole('button', { name: 'Open the display' }).click();
  return { page, errors, asked, press: (name) => page.getByRole('button', { name }).click() };
}

/**
 * What the page does in `seconds`: once the controls have stepped aside, or since the counts
 * in `since` were read.
 */
async function measure(page, since) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  if (!since) await new Promise((done) => setTimeout(done, 5000));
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
  const before = { ...(await read()), ...since };
  const start = await busy();
  await new Promise((done) => setTimeout(done, seconds * 1000));
  const cpu = ((await busy()) - start) / seconds;
  const after = await read();
  return {
    frames: (after.frames - before.frames) / seconds,
    timers: after.timers - before.timers,
    paints: after.paints - before.paints,
    cpu: cpu * 100,
    heap: (after.heap - before.heap) / 1024,
    listeners: after.listeners - before.listeners,
  };
}
const told = (m) =>
  `${m.frames.toFixed(1)} frames/s, ${m.timers} timers, ${m.paints} paints, main thread ${m.cpu.toFixed(2)}%, heap ${m.heap >= 0 ? '+' : ''}${m.heap.toFixed(0)} KiB in ${seconds} s`;

/** Hides the page or shows it, and gives the counts of that moment. A theme comes after. */
const hide = (page, hidden, theme) =>
  page.evaluate(
    ([value, next]) => {
      Object.defineProperty(document, 'visibilityState', {
        configurable: true,
        get: () => (value ? 'hidden' : 'visible'),
      });
      document.dispatchEvent(new Event('visibilitychange'));
      const now = { ...window.work };
      if (next) document.documentElement.dataset.theme = next;
      return now;
    },
    [hidden, theme],
  );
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
    // The counts are read in the task that hides it, before anything it set off can run.
    const since = await hide(page, true, 'dark');
    const m = await measure(page, since);
    check('hidden: no frame, timer or paint', m.frames + m.timers + m.paints === 0, told(m));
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
    check('reduced motion: no frame, timer or paint', m.frames + m.timers + m.paints === 0, told(m)); // prettier-ignore
  },

  async 'privacy, recovery and files'() {
    const { page, press, errors, asked } = await visit();
    const stats = () => page.evaluate(() => window.ambientExample.stats());
    check('startup: the private source was not opened', (await stats()).opened === 0);
    const loaded = asked.length;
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

    // A held Enter covers once: its repeats do not press Uncover, which has the focus now.
    await page.getByRole('button', { name: 'Cover' }).focus();
    for (let i = 0; i < 5; i++) await page.keyboard.down('Enter');
    await page.keyboard.up('Enter');
    check('held Enter: the cover stays', await page.getByText('Display covered').isVisible());
    await press('Uncover');

    // A Space that went down on Hide, and comes up after the session ended, shows nothing.
    await press('Show my graph');
    await page.getByRole('button', { name: 'Hide my graph' }).focus();
    await page.keyboard.down('Space');
    await page.evaluate(() => window.ambientExample.deny());
    await page.getByRole('button', { name: 'Show my graph' }).waitFor();
    await page.keyboard.up('Space');
    await page.waitForTimeout(100);
    check('held Space: the next viewer decides anew', !(await stats()).open); // prettier-ignore

    // The same on Show, when somebody else signs in before the Space comes up.
    await page.getByRole('button', { name: 'Show my graph' }).focus();
    await page.keyboard.down('Space');
    const nextViewer = () =>
      page.evaluate(() => window.dispatchEvent(new Event('example:next-viewer')));
    await nextViewer();
    await page.waitForTimeout(100);
    await page.keyboard.up('Space');
    await page.waitForTimeout(100);
    const opened = await page.evaluate(() => window.ambientOther.stats().opened);
    check('held Space: the graph of whoever signed in stays closed', opened === 0);
    await nextViewer();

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
    // Loading takes the page's own files, and the one socket of the development server's own
    // client. Nothing calls an API, then or later.
    const files = /^\/(src|node_modules|@vite|@react-refresh|@id|favicon\.svg)(\/|$)/;
    const own = ({ url, type }) => {
      const { host, pathname, search } = new URL(url);
      if (host !== new URL(origin).host) return false;
      return type === 'websocket'
        ? /^\/\?token=[\w-]+$/.test(pathname + search)
        : files.test(pathname);
    };
    const strange = [
      ...asked.slice(0, loaded).filter((r) => !own(r)),
      ...asked.slice(loaded).filter((r) => !r.url.startsWith('blob:')),
    ];
    check('the network: its own files, and nothing once open', loaded > 0 && strange.length === 0, strange.map((r) => `${r.type} ${r.url}`).join(' ')); // prettier-ignore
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
