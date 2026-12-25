// Checks and measures the idle layer in Chromium, on the example page's 1,200 notes. Run it
// from ui/ (README.md): it builds the page to a temporary folder, takes about a minute,
// prints what it found and fails if a check does. It asks no server for anything.

import assert from 'node:assert/strict';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { chromium } from '@playwright/test';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { build, preview } from 'vite';

const UI = fileURLToPath(new URL('../../..', import.meta.url));
const PAGE = 'src/atlas/ambient/example/index.html';
const VIEW = { width: 1440, height: 900 };
/** How long the still map and the breathing one are compared. */
const WINDOW_MS = 20_000;
/** 22% of 255, and one for rounding. */
const STRONGEST = 57;
/** `--shots <folder>` also saves the still pictures of the example there. */
const at = process.argv.indexOf('--shots');
const shots = at < 0 ? null : resolve(process.argv[at + 1] ?? '.');
if (shots) mkdirSync(shots, { recursive: true });

/** Runs in the page before its scripts: what is scheduled, and what each callback cost. */
function probe() {
  const seen = { pending: new Set(), scheduled: 0, frames: [], timers: [] };
  window.probe = seen;
  const wrap = (name, cancel, costs) => {
    const schedule = window[name].bind(window);
    const drop = window[cancel].bind(window);
    window[name] = (run, ...rest) => {
      seen.scheduled += 1;
      const id = schedule(
        (...args) => {
          seen.pending.delete(`${name}${id}`);
          const from = performance.now();
          run(...args);
          costs.push(performance.now() - from);
        },
        ...rest,
      );
      seen.pending.add(`${name}${id}`);
      return id;
    };
    window[cancel] = (id) => {
      seen.pending.delete(`${name}${id}`);
      drop(id);
    };
  };
  wrap('requestAnimationFrame', 'cancelAnimationFrame', seen.frames);
  wrap('setTimeout', 'clearTimeout', seen.timers);
  const canvas = (id) => document.querySelector(`[data-testid="${id}"]`);
  const pixels = (id) => {
    const c = canvas(id);
    return c?.width ? c.getContext('2d').getImageData(0, 0, c.width, c.height).data : null;
  };
  /** The strongest veil on the layer's canvas, of 255; 0 when it is blank or not there. */
  window.veiled = () => {
    const data = pixels('atlas-ambient');
    let most = 0;
    if (data) for (let i = 3; i < data.length; i += 4) most = Math.max(most, data[i]);
    return most;
  };
  /** How many of the layer's pixels of `least` or more lie on dark ink of the map: a share. */
  window.shareOnInk = (least) => {
    const layer = pixels('atlas-ambient');
    const map = pixels('atlas-canvas');
    let all = 0;
    let dark = 0;
    for (let i = 0; i < layer.length; i += 4) {
      if (layer[i + 3] < least) continue;
      all += 1;
      if (map[i] < 128) dark += 1;
    }
    return dark / all;
  };
  /** A digest of the map's own canvas. */
  window.mapDigest = async () => {
    const digest = await crypto.subtle.digest('SHA-256', pixels('atlas-canvas'));
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
  };
}

const quantile = (values, q) => {
  const sorted = [...values].sort((a, b) => a - b);
  return sorted[Math.min(sorted.length, Math.max(1, Math.ceil(q * sorted.length))) - 1];
};
const ms = (value) => `${value.toFixed(2)} ms`;

const outDir = mkdtempSync(join(tmpdir(), 'exograph-ambient-'));
const browsers = [];
let server;
try {
  const shared = { root: UI, configFile: false, logLevel: 'warn' };
  await build({
    ...shared,
    plugins: [react(), tailwindcss()],
    build: {
      outDir,
      emptyOutDir: true,
      target: 'es2022',
      rollupOptions: { input: join(UI, PAGE) },
    },
  });
  server = await preview({
    ...shared,
    build: { outDir },
    preview: { host: '127.0.0.1', port: 0 },
  });
  const { port } = server.httpServer.address();
  const outside = [];
  const launch = async () => {
    const browser = await chromium.launch();
    browsers.push(browser);
    return browser;
  };
  const open = async (browser, query = '', options = {}) => {
    const page = await browser.newPage({ viewport: VIEW, ...options });
    page.on('request', (r) => {
      const url = new URL(r.url());
      if (url.port !== String(port) || url.pathname.startsWith('/api')) outside.push(r.url());
    });
    page.on('pageerror', (error) => outside.push(String(error)));
    await page.addInitScript(probe);
    await page.goto(`http://127.0.0.1:${port}/${PAGE}?${query}`);
    await page.getByRole('checkbox').waitFor();
    // The map has settled: nothing is scheduled any more.
    await page.waitForFunction(() => window.probe.frames.length > 0 && !window.probe.pending.size);
    return page;
  };
  const breathe = async (page) => {
    // By key, so the pointer stays where the check put it.
    await page.getByRole('checkbox').press('Space');
    await page.waitForFunction(() => window.veiled() > 30, null, { polling: 100 });
  };

  const checks = await launch();

  const shares = [];
  // One moment is one picture, a period or a day later too; its first is the still map.
  const picture = async (query, name) => {
    const page = await open(checks, query);
    if (query.includes('zoom=')) {
      const zoom = await page.evaluate(() => window.exampleEngine.zoom);
      assert.equal(zoom, Number(new URLSearchParams(query).get('zoom')));
    }
    if (query.includes('at=4500')) {
      // In place, and never stronger than it says, also where notes overlap.
      const [veiled, share] = await page.evaluate(() => [window.veiled(), window.shareOnInk(45)]);
      assert(veiled > 45 && veiled <= STRONGEST, `${query}: a veil of ${veiled} of 255`);
      // Not all of it: on islands the white outline of one disc can cross another.
      shares.push(share);
      assert(share > 0.9, `${query}: only ${share} of the veil lies on ink`);
    }
    const shot = await page.locator('canvas').first().locator('..').screenshot();
    if (shots && name) writeFileSync(join(shots, name), shot);
    await page.close();
    return shot;
  };
  const same = async () => {
    const [still, zero, some, again, day] = await Promise.all([
      picture('', 'still.png'),
      picture('at=0'),
      picture('at=4500', 'at-4500.png'),
      picture('at=4500'),
      picture(`at=${4500 + 9000 * 9600}`),
      picture('zoom=0.9', 'still-close.png'),
      picture('zoom=0.9&at=4500', 'at-4500-close.png'),
      // Here the dots of neighbours overlap.
      picture('zoom=0.15&at=4500'),
      picture('vaults=3&zoom=0.8&at=4500'),
    ]);
    assert(still.equals(zero), 'a breath does not begin with the still map');
    assert(some.equals(again), 'the same moment gave two pictures');
    assert(some.equals(day), 'the picture drifted within a day');
    assert(!some.equals(still), 'the breath cannot be seen');
    return [
      'one moment is one picture, also a day later; the first is the still map',
      `at four zooms and layouts the veil is never over 22%, and at least ${(Math.min(...shares) * 100).toFixed(1)}% of it lies on ink`,
    ].join('\n  ');
  };

  // Real input reaches the map below the layer, which is blank before the map hears it.
  const input = (name, type, act) => async () => {
    const page = await open(checks, 'vaults=3&zoom=0.8');
    // At rest on the map, beside its islands, so that a press or a wheel comes alone.
    await page.mouse.move(20, 880);
    await breathe(page);
    await page.evaluate((heard) => {
      const map = document.querySelector('[data-testid="atlas-canvas"]');
      const target = heard === 'keydown' ? document : map;
      target.addEventListener(
        heard,
        () => {
          window.left ??= window.veiled();
        },
        { once: true },
      );
    }, type);
    await act(page);
    await page.waitForFunction(() => window.left !== undefined, null, { timeout: 5000 });
    assert.equal(await page.evaluate(() => window.left), 0, `${name} found the layer painted`);
    await page.close();
    return `${name}: heard by the map, the layer already blank`;
  };

  // A click picks the same note with the layer painted as without it.
  const click = async () => {
    const query = 'vaults=3&zoom=0.8';
    const [plain, page] = await Promise.all([open(checks, query), open(checks, query)]);
    let spot = null;
    let title = '';
    for (let x = 500; x < 900 && !spot; x += 15) {
      await plain.mouse.click(x, 450);
      title = await plain.getByRole('status').innerText();
      if (title !== 'No note selected') spot = { x, y: 450 };
    }
    assert(spot, 'no note was found to click');
    await breathe(page);
    const top = await page.evaluate(
      ({ x, y }) => document.elementFromPoint(x, y)?.getAttribute('data-testid'),
      spot,
    );
    assert.equal(top, 'atlas-canvas');
    await page.mouse.click(spot.x, spot.y);
    await page.getByText(title, { exact: true }).waitFor();
    // Selected: nothing moves and nothing is scheduled.
    await page.waitForFunction(() => !window.probe.pending.size && window.veiled() === 0);
    await Promise.all([plain.close(), page.close()]);
    return 'a click through the layer selects the note it selects without it';
  };

  // A page moves the map without any input: the layer is blank before the engine moves.
  const camera = async () => {
    const page = await open(checks, 'vaults=3&zoom=0.8');
    await breathe(page);
    const [before, after] = await page.evaluate(() => {
      const first = window.veiled();
      window.exampleEngine.zoomBy(1.25);
      return [first, window.veiled()];
    });
    assert(before > 0);
    assert.equal(after, 0, 'a zoom by the page found the layer painted');
    await page.close();
    return 'a zoom by the page, without input: blank before the map moves';
  };

  // Another size of the map alone: the picture of a moment follows, the live layer is blank.
  const resize = async () => {
    const narrower = () =>
      document
        .querySelector('[data-testid="atlas-canvas"]')
        .parentElement.style.setProperty('margin-right', '300px');
    const [moment, live] = await Promise.all([open(checks, 'at=4500'), open(checks)]);
    const { width } = await moment.getByTestId('atlas-canvas').boundingBox();
    // Neither a drag nor a wheel can part the picture from its map.
    const camera = () =>
      moment.evaluate(async () => {
        for (let i = 0; i < 3; i++) await new Promise((done) => requestAnimationFrame(done));
        const { zoom } = window.exampleEngine;
        return { zoom, ...window.exampleEngine.project({ x: 0, y: 0 }) };
      });
    const before = await camera();
    await moment.mouse.move(700, 450);
    await moment.mouse.down();
    await moment.mouse.move(800, 500, { steps: 3 });
    await moment.mouse.up();
    await moment.mouse.wheel(0, -400);
    assert.deepEqual(await camera(), before, 'the map moved under the picture of a moment');
    await moment.evaluate(narrower);
    await moment.waitForFunction(
      (before) =>
        document.querySelector('[data-testid="atlas-canvas"]').width < before &&
        !window.probe.pending.size,
      width,
    );
    const share = await moment.evaluate(() => window.shareOnInk(45));
    assert(share > 0.9, `after a resize only ${share} of the veil lies on ink`);
    await breathe(live);
    // Read in the frame that brings the new size, before the browser paints it: an observer
    // made now, before the change, hears of it after the layer's.
    const [painted, left] = await live.evaluate(
      () =>
        new Promise((done) => {
          const box = document.querySelector('[data-testid="atlas-canvas"]').parentElement;
          const width = box.clientWidth;
          const before = window.veiled();
          new ResizeObserver(() => {
            if (box.clientWidth !== width) done([before, window.veiled()]);
          }).observe(box);
          box.style.setProperty('margin-right', '300px');
        }),
    );
    assert(painted > 0);
    assert.equal(left, 0, 'the map got another size under the layer');
    await Promise.all([moment.close(), live.close()]);
    return 'another size of the map alone: the picture follows, the live layer is blank';
  };

  // Released after a drag, the pointer rests on a map that still highlights a note.
  const drag = async () => {
    const page = await open(checks, 'vaults=3&zoom=0.8');
    await page.getByRole('checkbox').press('Space');
    const map = page.getByTestId('atlas-canvas');
    const cursor = () => map.evaluate((c) => c.style.cursor);
    let x = 500;
    for (; x < 900; x += 15) {
      await page.mouse.move(x, 450);
      if ((await cursor()) === 'pointer') break;
    }
    assert.equal(await cursor(), 'pointer', 'no note was found to drag from');
    await page.mouse.down();
    await page.mouse.move(x + 40, 460, { steps: 4 });
    await page.mouse.up();
    assert.equal(await cursor(), 'grab');
    await page.waitForTimeout(6000);
    assert.equal(await page.evaluate(() => window.veiled()), 0);
    await page.close();
    return 'after a drag from a note: still, for as long as the note is highlighted';
  };

  const reduced = async () => {
    const page = await open(checks);
    await breathe(page);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.waitForFunction(() => window.veiled() === 0 && !window.probe.pending.size);
    const before = await page.evaluate(() => window.probe.scheduled);
    await page.waitForTimeout(6000);
    assert.equal(await page.evaluate(() => window.probe.scheduled), before);
    assert.equal(await page.evaluate(() => window.veiled()), 0);
    await page.emulateMedia({ reducedMotion: 'no-preference' });
    await page.waitForFunction(() => window.veiled() > 30, null, { polling: 100 });
    await page.close();
    return 'reduced motion asked of the system meanwhile: off, and nothing scheduled in 6 s';
  };

  console.log('Checks');
  for (const line of await Promise.all([
    same(),
    input('a pointer move', 'pointermove', (page) => page.mouse.move(700, 450))(),
    input('a press', 'pointerdown', (page) => page.mouse.down())(),
    input('a wheel zoom', 'wheel', (page) => page.mouse.wheel(0, -120))(),
    input('a key', 'keydown', (page) => page.keyboard.press('Tab'))(),
    click(),
    camera(),
    resize(),
    drag(),
    reduced(),
  ]))
    console.log(`  ${line}`);
  await checks.close();

  // The still map and the breathing one, in a browser each, over the same seconds.
  const pages = [];
  for (const on of [false, true]) {
    const browser = await launch();
    const page = await open(browser, 'perf');
    const digest = await page.evaluate(() => window.mapDigest());
    const repaint = await page.evaluate(() => window.__exographAtlasPerf.crisp.at(-1));
    pages.push({ on, browser, page, digest, repaint });
  }
  const [still, moving] = pages;
  const timersBefore = await moving.page.evaluate(() => window.probe.timers.length);
  await breathe(moving.page);
  const begun = await moving.page.evaluate(
    (n) => Math.max(...window.probe.timers.slice(n)),
    timersBefore,
  );
  const meter = async ({ browser, page }) => {
    const system = await browser.newBrowserCDPSession();
    const session = await page.context().newCDPSession(page);
    await session.send('Performance.enable');
    return async () => {
      const [{ processInfo }, { metrics }, frames, scheduled] = await Promise.all([
        system.send('SystemInfo.getProcessInfo'),
        session.send('Performance.getMetrics'),
        page.evaluate(() => window.probe.frames.length),
        page.evaluate(() => window.probe.scheduled),
      ]);
      return {
        cpu: processInfo.reduce((sum, p) => sum + p.cpuTime, 0) * 1000,
        main: metrics.find((m) => m.name === 'TaskDuration').value * 1000,
        frames,
        scheduled,
      };
    };
  };
  const meters = await Promise.all(pages.map(meter));
  const from = await Promise.all(meters.map((read) => read()));
  const began = performance.now();
  await new Promise((done) => setTimeout(done, WINDOW_MS));
  const to = await Promise.all(meters.map((read) => read()));
  const seconds = (performance.now() - began) / 1000;
  const spent = from.map((a, i) => ({
    cpu: (to[i].cpu - a.cpu) / seconds,
    main: (to[i].main - a.main) / seconds,
    frames: (to[i].frames - a.frames) / seconds,
    scheduled: to[i].scheduled - a.scheduled,
  }));
  assert.equal(spent[0].scheduled, 0, 'the still map scheduled something');
  assert(spent[1].frames > 5 && spent[1].frames <= 12.5, `${spent[1].frames} frames a second`);
  const costs = await moving.page.evaluate((n) => window.probe.frames.slice(n), from[1].frames);

  // Switched off, nothing is left: no canvas, no timer, no frame, and the map as it was.
  await moving.page.getByRole('checkbox').uncheck();
  const after = await moving.page.evaluate(() => window.probe.scheduled);
  await moving.page.waitForTimeout(3000);
  const rest = await moving.page.evaluate(() => ({
    scheduled: window.probe.scheduled,
    pending: window.probe.pending.size,
    layer: document.querySelectorAll('[data-testid="atlas-ambient"]').length,
  }));
  assert.deepEqual(rest, { scheduled: after, pending: 0, layer: 0 });
  assert.equal(await moving.page.evaluate(() => window.mapDigest()), moving.digest);
  assert.equal(moving.digest, still.digest);
  assert.deepEqual(outside, [], 'a request left the page, or the page failed');
  console.log('  switched off: no canvas, timer or frame left in 3 s');
  console.log("  the map's own canvas is the same, pixel for pixel, before and after");
  console.log('  no request but for the page itself');

  console.log(`Cost, ${VIEW.width} by ${VIEW.height}, over ${seconds.toFixed(0)} s`);
  console.log(`  one repaint of the still map (engine)   ${ms(still.repaint)}`);
  console.log(`  beginning a breath, once                ${ms(begun)}`);
  console.log(
    `  a frame of the layer, script            p50 ${ms(quantile(costs, 0.5))}, p95 ${ms(quantile(costs, 0.95))}, of ${costs.length}`,
  );
  for (const [i, name] of ['still map', 'idle motion'].entries()) {
    const { cpu, main, frames } = spent[i];
    console.log(
      `  ${name.padEnd(12)} each second: ${frames.toFixed(1)} frames, main thread ${ms(main)}, whole browser ${ms(cpu)} CPU`,
    );
  }
} finally {
  await Promise.all(browsers.map((b) => b.close()));
  await server?.close();
  rmSync(outDir, { recursive: true, force: true });
}
