// The direct route must work before anything on the homepage links here.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');

let browser;
before(async () => { browser = await chromium.launch(); });
after(() => browser.close());

async function checkFocus(control) {
  const focused = await control.evaluate(el => {
    const box = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return el.matches(':focus-visible') && style.outlineStyle === 'solid' &&
      parseFloat(style.outlineWidth) >= 3 && box.top >= 0 && box.bottom <= innerHeight;
  });
  assert.ok(focused, await control.innerText());
}

for (const [width, colorScheme] of [[320, 'light'], [390, 'dark'], [1280, 'light']]) {
  test(`/start/ by keyboard at ${width}px in ${colorScheme} mode`, async t => {
    const context = await browser.newContext({
      viewport: { width, height: 844 }, colorScheme, reducedMotion: 'reduce', offline: true,
    });
    t.after(() => context.close());
    const page = await context.newPage();
    const unexpected = [];
    await page.route('**/*', route => {
      const { origin, pathname } = new URL(route.request().url());
      if (origin !== 'https://example.test' ||
          !['/start/', '/style.css', '/start/start.css', '/favicon.svg'].includes(pathname)) {
        unexpected.push(route.request().url());
        return route.abort();
      }
      const path = pathname === '/start/' ? 'index.html' : '..' + pathname;
      return route.fulfill({ path: fileURLToPath(new URL(path, import.meta.url)) });
    });
    await page.goto('https://example.test/start/');
    assert.equal(await page.locator('link[rel=canonical]').getAttribute('href'), 'https://exograph.ai/start/');
    assert.match(await page.locator('meta[http-equiv]').getAttribute('content'), /connect-src 'none'/);
    assert.equal(await page.locator('script, form').count(), 0);
    for (const link of await page.locator('a[href^="#"]').all()) {
      assert.equal(await page.locator(await link.getAttribute('href')).count(), 1);
    }

    await page.keyboard.press('Tab');
    assert.equal(await page.locator(':focus').innerText(), 'Skip to content');
    const links = await page.locator('header a').all();
    for (const link of links) {
      await page.keyboard.press('Tab');
      await checkFocus(link);
    }
    for (let i = 0; i < links.length; i++) await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Enter');
    assert.equal(await page.locator(':focus').getAttribute('id'), 'main');
    for (const control of await page.locator('main a, main summary').all()) {
      await page.keyboard.press('Tab');
      await checkFocus(control);
      if (await control.evaluate(el => el.matches('summary'))) {
        await page.keyboard.press('Enter');
        assert.ok(await control.evaluate(el => el.parentElement.open));
      }
    }

    const overflow = await page.evaluate(() => {
      const outside = r => r.left < -0.5 || r.right > innerWidth + 0.5;
      const range = document.createRange();
      return [...document.querySelectorAll('body *')].filter(el => {
        range.selectNodeContents(el);
        return outside(el.getBoundingClientRect()) || [...range.getClientRects()].some(outside);
      }).map(el => el.tagName);
    });
    assert.deepEqual(overflow, []);
    const { violations } = await new AxeBuilder({ page }).analyze();
    assert.deepEqual(violations.map(v => [v.id, v.nodes.map(n => n.target)]), []);
    assert.deepEqual(unexpected, []);
  });
}
