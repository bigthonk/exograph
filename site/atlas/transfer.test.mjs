import assert from 'node:assert/strict';
import { once } from 'node:events';
import { copyFileSync, mkdirSync, readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const site = new URL('../', import.meta.url);
const output = new URL('../target/atlas/', site);
const files = new Map([
  ['/favicon.svg', 'image/svg+xml'],
  ['/atlas/index.html', 'text/html'],
  ['/atlas/atlas.css', 'text/css'],
  ['/atlas/atlas.js', 'text/javascript'],
  ['/history.js', 'text/javascript'],
]);

// Serve only the five static resources. Don't allow a request to leave this origin,
// even on the error path where the sample script returns 404.
async function load(t, viewport, fault) {
  const server = createServer((req, res) => {
    const script = req.url.endsWith('/history.js');
    if (!files.has(req.url) || (script && fault === 'missing')) {
      res.writeHead(404).end();
      return;
    }
    res.writeHead(200, { 'Content-Type': files.get(req.url) + '; charset=utf-8' });
    const body = readFileSync(new URL(req.url.slice(1), site), 'utf8');
    res.end(script && fault === 'incompatible' ? body + '\ndata.pop();' : body);
  });
  server.listen(0, 'localhost');
  await once(server, 'listening');
  t.after(() => server.close());
  const origin = `http://localhost:${server.address().port}`;
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({
    viewport,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  });
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/*', (route) => {
    const request = route.request();
    const path = new URL(request.url()).pathname;
    if (request.method() === 'GET' && files.has(path) && request.url() === origin + path) {
      return route.continue();
    }
    errors.push('Unexpected ' + request.resourceType());
    return route.abort();
  });
  t.after(() => assert.deepEqual(errors, []));
  await page.goto(origin + '/atlas/index.html');
  return page;
}

for (const fault of ['missing', 'incompatible']) {
  test(`${fault} sample leaves the story and routes, without a broken graph`, async (t) => {
    const page = await load(t, { width: 320, height: 720 }, fault);
    await expect(page.locator('#fallback')).toBeVisible();
    await expect(page.locator('#fallback')).toContainText('Retiring SQLite');
    await expect(page.getByRole('button')).toHaveCount(0);
    await expect(page.getByRole('link')).toHaveCount(5);
  });
}

for (const [name, width, height] of [
  ['mobile', 390, 844],
  ['desktop', 1280, 800],
]) {
  test(`cold ${name} load and interactions`, async (t) => {
    const page = await load(t, { width, height });
    await expect(page.locator('#atlas')).toBeVisible();
    const resources = await page.evaluate(() =>
      performance
        .getEntries()
        .filter((e) => ['navigation', 'resource'].includes(e.entryType))
        .map((e) => ({ path: new URL(e.name).pathname, bytes: e.transferSize })),
    );
    assert.deepEqual(resources.map((r) => r.path).sort(), [...files.keys()].sort());
    const bytes = resources.reduce((sum, r) => sum + r.bytes, 0);
    assert.ok(bytes > 0);
    if (name === 'mobile') await capture(page, name);
    assert.ok(bytes < 220 * 1024, 'cold Atlas transfer: ' + bytes);
    await page.locator('[data-id="1555"]').click();
    await expect(page.locator('#title')).toContainText('SQLite');
    if (name === 'desktop') await capture(page, name);
    await page.locator('#links button').first().click();
    await expect(page.locator('#stamp')).toContainText('#5 ');
    await page.locator('#clear').click();
    await expect(page.locator('#welcome')).toBeVisible();
    t.diagnostic('cold transfer: ' + bytes + ' bytes');
  });
}

async function capture(page, name) {
  if (process.env.ATLAS_CAPTURE !== '1') return;
  mkdirSync(new URL('atlas/', output), { recursive: true });
  for (const path of files.keys()) {
    copyFileSync(new URL(path.slice(1), site), new URL(path.slice(1), output));
  }
  await page.screenshot({ path: fileURLToPath(new URL(name + '.png', output)), fullPage: true });
}
