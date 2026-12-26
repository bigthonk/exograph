// Can the guide be read without JavaScript on a phone or a desktop, in either theme, and
// does it lead back to installation?
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');

const site = 'https://example.test/exograph/';
const guide = site + 'agents/';

/** A page of the static site, served under a project prefix. Any other request fails. */
async function open(t, options, url = guide) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const context = await browser.newContext({ offline: true, ...options });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => m.type() === 'error' && errors.push(m.text()));
  page.setDefaultTimeout(10_000);
  await page.route('**/*', route => {
    const request = route.request().url().split('#')[0];
    if (!request.startsWith(site)) {
      errors.push('A request left the site: ' + request);
      return route.abort();
    }
    const path = request.slice(site.length).replace(/(^|\/)$/, '$1index.html');
    return route.fulfill({ path: fileURLToPath(new URL('../' + path, import.meta.url)) });
  });
  await page.goto(url);
  return { page, errors };
}

for (const [name, viewport] of Object.entries({ phone: { width: 390, height: 844 }, desktop: { width: 1280, height: 900 } })) {
  for (const colorScheme of ['light', 'dark']) {
    test(`reads without JavaScript on a ${name} in the ${colorScheme} theme`, async t => {
      const { page, errors } = await open(t, { viewport, colorScheme, javaScriptEnabled: false });
      const main = page.getByRole('main');
      assert.equal(await main.getByRole('heading', { level: 1 }).count(), 1);
      for (const block of await main.locator('h2, h3, p, li, pre').all()) assert.ok(await block.isVisible());
      const boxes = await main.locator('pre, blockquote, p, li').evaluateAll(
        all => all.filter(e => e.scrollWidth > e.clientWidth + 1 || e.getBoundingClientRect().right > innerWidth).map(e => e.textContent));
      assert.deepEqual(boxes, [], 'text runs off the screen');
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.deepEqual(errors, []);
    });

    test(`is accessible on a ${name} in the ${colorScheme} theme`, async t => {
      const { page } = await open(t, { viewport, colorScheme });
      const { violations } = await new AxeBuilder({ page }).analyze();
      assert.deepEqual(violations.map(v => `${v.id}: ${v.nodes[0].html}`), []);
    });
  }
}

test('leads back to installation without JavaScript, by keyboard', async t => {
  const { page, errors } = await open(t, { viewport: { width: 390, height: 844 }, javaScriptEnabled: false });
  await page.keyboard.press('Tab');
  assert.equal(await page.locator(':focus').innerText(), 'Skip to content');
  const install = page.getByRole('banner').getByRole('link', { name: 'Install', exact: true });
  for (let i = 0; i < 5 && !(await install.evaluate(e => e === document.activeElement)); i++) await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await page.waitForURL(site + 'index.html#install');
  assert.ok(await page.getByRole('heading', { name: /run exograph locally/i }).isVisible());
  await page.goBack();
  await page.waitForURL(guide);
  assert.deepEqual(errors, []);
});

test('opens from a copy on disk, and its links work there', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ offline: true, javaScriptEnabled: false });
  await page.goto(new URL('index.html', import.meta.url).href);
  await page.getByRole('main').getByRole('link', { name: 'decision stories', exact: true }).click();
  assert.match(await page.title(), /Decision stories/);
  await page.goBack();
  await page.getByRole('link', { name: 'Plain text' }).click();
  assert.match(await page.locator('body').innerText(), /^# Pick up where the last agent stopped/);
});
