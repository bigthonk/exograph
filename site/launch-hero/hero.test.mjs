// The same offline Chromium and axe setup as the homepage layout checks.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, test } from 'node:test';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');
const preview = new URL('tests/preview.html', import.meta.url);
let browser;
before(async () => { browser = await chromium.launch(); });
after(() => browser.close());

test('Pages leaves the prototype out of the published site', t => {
  const out = mkdtempSync(join(tmpdir(), 'launch-export-'));
  t.after(() => rmSync(out, { recursive: true, force: true }));
  execFileSync('python3', ['scripts/pages/pages.py', 'export', 'HEAD', out], {
    cwd: new URL('../../', import.meta.url),
  });
  assert.ok(existsSync(join(out, 'index.html')));
  assert.ok(!existsSync(join(out, 'launch-hero')));
});

async function open(t, viewport, options) {
  const context = await browser.newContext({ viewport, offline: true, ...options });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const requests = [];
  page.on('request', request => requests.push(request.url()));
  await page.goto(preview.href);
  const files = ['preview.html', '../../style.css', '../../favicon.svg', 'hero.css', 'atlas.svg'];
  assert.deepEqual(requests.sort(), files.map(file => new URL(file, preview).href).sort());
  assert.equal(await page.locator('script, form, input, video, audio, iframe').count(), 0);
  return page;
}

// The shared style clips overflow at the body. Measure descendants too.
async function checkLayout(page) {
  const spills = await page.locator('main *').evaluateAll(elements => elements
    .filter(el => {
      const box = el.getBoundingClientRect();
      return box.left < 0 || box.right > innerWidth || el.scrollWidth > el.clientWidth + 1;
    })
    .map(el => el.outerHTML.slice(0, 80)));
  assert.deepEqual(spills, []);
}

for (const [width, height] of [[390, 844], [768, 1024], [1280, 800]]) {
  const viewport = { width, height };
  test(`${width} · no scripts, reduced motion and keyboard navigation`, async t => {
    const page = await open(t, viewport, { javaScriptEnabled: false, reducedMotion: 'reduce' });
    assert.equal(await page.locator('h1').textContent(), 'One memory for every AI you use.');
    assert.match(await page.locator('h1 + p').innerText(), /supported.*Claude Code.*Cursor.*explicitly/s);
    assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).scrollBehavior), 'auto');
    assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
    const poster = page.locator('[data-poster] img');
    assert.ok(await poster.evaluate(img => img.naturalWidth > 0));
    assert.ok((await poster.boundingBox()).y < height);
    await checkLayout(page);
    // Tab can scroll a link into view. Check the two actions before moving focus.
    const actions = page.locator('.launch-hero .actions a');
    assert.equal(await actions.count(), 2);
    for (const action of await actions.all()) {
      const box = await action.boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= height, await action.innerText());
    }

    for (const [name, target] of [
      ['Explore the demo', '../../demo/index.html'],
      ['Early access', '#early-access'],
      ['Install locally', '../../index.html#install'],
      ['Read the example', '../../index.html#file'],
    ]) {
      await page.keyboard.press('Tab');
      const link = page.locator(':focus');
      assert.equal(await link.innerText(), name);
      assert.equal(await link.evaluate(a => a.href), new URL(target, preview).href);
      assert.ok(await link.evaluate(a => getComputedStyle(a).outlineStyle === 'solid'));
      const box = await link.boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= height, name);
    }
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Enter');
    assert.equal(await page.locator(':focus').getAttribute('id'), 'early-access');
    assert.match(await page.locator(':focus').innerText(), /locally.*self-hosted preview.*Managed hosting is proposed.*sign-ups/s);
  });

  for (const colorScheme of ['light', 'dark']) {
    test(`${width} · ${colorScheme} mode, accessible names and long text`, async t => {
      const page = await open(t, viewport, { colorScheme });
      const { violations } = await new AxeBuilder({ page }).analyze();
      assert.deepEqual(violations.map(v => v.id), []);
      await page.locator('h1, h2, p, a, figcaption').evaluateAll(elements => {
        for (const el of elements) el.append(' ' + 'a-very-long-name'.repeat(3));
      });
      await checkLayout(page);
    });
  }
}

test('the keyboard reaches the replay and the local install instructions', async t => {
  const page = await open(t, { width: 390, height: 844 });
  await page.keyboard.press('Tab');
  await page.keyboard.press('Enter');
  await page.locator('#story').waitFor();
  await page.goto(preview.href);
  await page.getByRole('link', { name: 'Install locally' }).press('Enter');
  await page.locator('#install:target').waitFor();
});
