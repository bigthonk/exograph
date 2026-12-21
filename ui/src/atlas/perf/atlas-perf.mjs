// Measures the atlas in a real browser and takes its screenshots (design spec 12: pan
// and zoom at 1,000 notes, p95 frame at most 16.7ms). It serves the production build
// from ui/dist with a stand-in /api/session and /api/graph (1,200 invented notes from
// the same fixture the atlas tests use, loaded through Vite), drives pan and zoom at each
// level of detail, and prints frame times.
//
// Playwright is not a dependency of the UI; run this with one installed elsewhere:
//
//   npm run build
//   NODE_PATH=<dir with playwright in node_modules> node src/atlas/perf/atlas-perf.mjs \
//     [--out <dir for screenshots>] [--headed]
//
// Nothing here is part of the build or the tests.

import { createReadStream, existsSync, mkdirSync, statSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { extname, join, normalize, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');

const here = fileURLToPath(new URL('.', import.meta.url));
const dist = resolve(here, '../../../dist');
const args = process.argv.slice(2);
const flag = (name) => args.includes(name);
const option = (name, fallback) => {
  const at = args.indexOf(name);
  return at >= 0 && args[at + 1] ? args[at + 1] : fallback;
};
const out = option('--out', null);

const VAULTS = [
  'org',
  'team/platform',
  'team/payments',
  'team/growth',
  'person/ada',
  'person/lin',
  'agent/cursor-ada',
  'agent/review-bot',
];
const SESSION = {
  api: 1,
  server: { name: 'exograph', version: '0.0.0-perf' },
  mode: 'local',
  caller: { actor: 'person:ada', chain: ['person:ada'], identity_trust: 'local' },
  vaults: { read: VAULTS, write: ['person/ada', 'team/platform'] },
  tools: ['search', 'read', 'symbol', 'map', 'history', 'links', 'note_append', 'status'],
};
const CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'";
const TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.txt': 'text/plain; charset=utf-8',
  '.woff2': 'font/woff2',
};

// The fixture is TypeScript; Vite (a dev dependency of the UI) loads it as it is.
const { createServer: createVite } = await import('vite');
const vite = await createVite({
  root: resolve(here, '../../..'),
  logLevel: 'error',
  appType: 'custom',
  server: { middlewareMode: true, hmr: false, watch: null },
});
const { answerFromWorld, makeFixtureWorld } = await vite.ssrLoadModule('/src/atlas/fixture.ts');
const world = makeFixtureWorld(VAULTS, 1200);

if (!existsSync(join(dist, 'index.html'))) {
  console.error(`No build at ${dist}: run npm run build first.`);
  process.exit(1);
}

const server = createServer((request, response) => {
  const url = new URL(request.url ?? '/', 'http://127.0.0.1');
  response.setHeader('Content-Security-Policy', CSP);
  response.setHeader('Referrer-Policy', 'no-referrer');
  if (url.pathname === '/api/session') {
    response.setHeader('Content-Type', 'application/json');
    response.end(JSON.stringify(SESSION));
    return;
  }
  if (url.pathname === '/api/graph') {
    response.setHeader('Content-Type', 'application/json');
    const query = Object.fromEntries(url.searchParams);
    try {
      response.end(JSON.stringify(answerFromWorld(world, query, { pageSize: 400 })));
    } catch (error) {
      response.statusCode = error.status ?? 500;
      response.end(
        JSON.stringify({ error: { code: error.code ?? 'internal', message: error.message } }),
      );
    }
    return;
  }
  if (url.pathname.startsWith('/api/')) {
    response.statusCode = 404;
    response.setHeader('Content-Type', 'application/json');
    response.end(
      JSON.stringify({ error: { code: 'not_found', message: 'Not served by the perf stand-in.' } }),
    );
    return;
  }
  let path = normalize(join(dist, url.pathname));
  if (!path.startsWith(dist) || !existsSync(path) || statSync(path).isDirectory()) {
    path = join(dist, 'index.html');
  }
  response.setHeader('Content-Type', TYPES[extname(path)] ?? 'application/octet-stream');
  createReadStream(path).pipe(response);
});

await new Promise((done) => server.listen(0, '127.0.0.1', done));
const port = server.address().port;
const origin = `http://127.0.0.1:${port}`;

const browser = await chromium.launch({ headless: !flag('--headed') });
const context = await browser.newContext({
  viewport: { width: 1440, height: 900 },
  deviceScaleFactor: 1,
});
const page = await context.newPage();
const errors = [];
page.on('console', (m) => {
  if (m.type() === 'error') errors.push(m.text());
});
page.on('pageerror', (e) => errors.push(String(e)));

await page.goto(`${origin}/atlas?perf=1#token=perf-token`);
await page.getByRole('tree', { name: 'Vaults you can read' }).waitFor();
await page.waitForFunction(() => document.querySelector('[data-testid="atlas-canvas"]') !== null);
await page.waitForTimeout(600);

const canvas = page.getByTestId('atlas-canvas');
const box = await canvas.boundingBox();
if (!box) throw new Error('no canvas');
const centre = { x: box.x + box.width / 2, y: box.y + box.height / 2 };

function stats(values) {
  const sorted = [...values].sort((a, b) => a - b);
  const at = (q) => sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] ?? 0;
  return {
    n: sorted.length,
    p50: +at(0.5).toFixed(2),
    p95: +at(0.95).toFixed(2),
    max: +(sorted[sorted.length - 1] ?? 0).toFixed(2),
  };
}

async function measure(label, drive) {
  await page.evaluate(() => {
    const perf = window.__exographAtlasPerf;
    perf.frames.length = 0;
    perf.crisp.length = 0;
    window.__rafGaps = [];
    let last = performance.now();
    window.__rafOn = true;
    const loop = (now) => {
      window.__rafGaps.push(now - last);
      last = now;
      if (window.__rafOn) requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  });
  await drive();
  const result = await page.evaluate(() => {
    window.__rafOn = false;
    return {
      frames: window.__exographAtlasPerf.frames,
      crisp: window.__exographAtlasPerf.crisp,
      gaps: window.__rafGaps.slice(1),
      notes: document.querySelector('[data-atlas-held]')?.getAttribute('data-atlas-held') ?? null,
    };
  });
  const row = {
    label,
    drawn: stats(result.frames),
    crisp: stats(result.crisp),
    rafInterval: stats(result.gaps),
  };
  console.log(JSON.stringify(row));
  return row;
}

async function wheel(times, deltaY, at = centre) {
  await page.mouse.move(at.x, at.y);
  for (let i = 0; i < times; i++) {
    await page.mouse.wheel(0, deltaY);
    await page.waitForTimeout(16);
  }
}

async function drag(dx, dy, steps = 60) {
  await page.mouse.move(centre.x, centre.y);
  await page.mouse.down();
  for (let i = 1; i <= steps; i++) {
    await page.mouse.move(centre.x + (dx * i) / steps, centre.y + (dy * i) / steps);
    await page.waitForTimeout(16);
  }
  await page.mouse.up();
}

async function zoomTo(target) {
  // Fit, then zoom toward the centre with the toolbar until the readout reaches target.
  await page.getByRole('button', { name: 'Fit the atlas' }).click();
  await page.waitForTimeout(500);
  for (let i = 0; i < 40; i++) {
    const zoom = await page.evaluate(() => {
      const text = [...document.querySelectorAll('span')].find((s) =>
        /^\d+%$/.test(s.textContent ?? ''),
      );
      return text ? Number.parseInt(text.textContent ?? '0', 10) / 100 : 0;
    });
    if (zoom >= target) return zoom;
    await page.getByRole('button', { name: 'Zoom in' }).click();
    await page.waitForTimeout(380);
  }
  return null;
}

const results = [];
results.push(
  await measure('fit view (below 0.35): wheel zoom and drag', async () => {
    await wheel(20, -60);
    await wheel(20, 60);
    await drag(300, 120);
    await drag(-300, -120);
  }),
);
await zoomTo(0.5);
await page.waitForTimeout(1500);
results.push(
  await measure('0.35 to 0.70: drag and wheel', async () => {
    await drag(400, 200, 90);
    await drag(-400, -200, 90);
    await wheel(10, -40);
    await wheel(10, 40);
  }),
);
await zoomTo(0.9);
await page.waitForTimeout(1500);
results.push(
  await measure('0.70 to 1.20: drag and wheel', async () => {
    await drag(500, 250, 90);
    await drag(-500, -250, 90);
    await wheel(10, -30);
    await wheel(10, 30);
  }),
);
await zoomTo(1.5);
await page.waitForTimeout(1500);
results.push(
  await measure('above 1.20: drag', async () => {
    await drag(400, 200, 90);
    await drag(-400, -200, 90);
  }),
);
const held = await page.evaluate(
  () => document.querySelector('[data-atlas-held]')?.getAttribute('data-atlas-held') ?? null,
);
console.log(JSON.stringify({ notesInMemory: held }));

if (out) {
  mkdirSync(out, { recursive: true });
  for (const theme of ['Light', 'Dark']) {
    await page.goto(`${origin}/atlas`);
    await page.getByRole('tree', { name: 'Vaults you can read' }).waitFor();
    await page.getByRole('radio', { name: `${theme} theme` }).click();
    await page.getByRole('button', { name: 'Fit the atlas' }).click();
    await page.waitForTimeout(900);
    await page.screenshot({ path: join(out, `atlas-fit-${theme.toLowerCase()}.png`) });
    // A note selected and zoomed in, with the as-of banner (13.2, 13.13).
    const tree = page.getByRole('tree', { name: 'Vaults you can read' });
    const first = tree.getByRole('treeitem').first();
    await first.focus();
    await page.keyboard.press('ArrowRight');
    await page.waitForTimeout(700);
    await page.keyboard.press('ArrowDown');
    await page.keyboard.press('ArrowRight');
    await page.keyboard.press('ArrowDown');
    await page.waitForTimeout(500);
    for (let i = 0; i < 3; i++) await page.keyboard.press('+');
    await page.waitForTimeout(900);
    await page.screenshot({ path: join(out, `atlas-note-${theme.toLowerCase()}.png`) });
    const slider = page.getByRole('slider', { name: 'View the brain as of' });
    await slider.focus();
    for (let i = 0; i < 12; i++) await page.keyboard.press('ArrowLeft');
    await page.waitForTimeout(1200);
    await page.screenshot({ path: join(out, `atlas-as-of-${theme.toLowerCase()}.png`) });
  }
}

if (errors.length) console.log(JSON.stringify({ consoleErrors: errors }));
await browser.close();
server.close();
await vite.close();
