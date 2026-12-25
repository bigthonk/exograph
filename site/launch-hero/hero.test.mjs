// Exercise the same committed export that Pages serves, with a fresh cache on each visit.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readdirSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { pathToFileURL } from 'node:url';
import { check, pages } from '../../scripts/discovery/discovery.mjs';
import { serve } from '../../tests/public-site/serve.mjs';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');
const out = mkdtempSync(join(tmpdir(), 'launch-export-'));
let browser, site;
before(async () => {
  execFileSync('python3', ['scripts/pages/pages.py', 'export', 'HEAD', out], {
    cwd: new URL('../../', import.meta.url),
  });
  site = await serve(out);
  browser = await chromium.launch();
});
after(async () => {
  await browser?.close();
  site?.close();
  rmSync(out, { recursive: true, force: true });
});

test('Pages lists the launch routes with their metadata and only the public assets', () => {
  assert.deepEqual(check(out), []);
  const listed = pages(out);
  for (const path of ['', 'atlas/', 'demo/', 'start/', 'early-access/']) {
    assert.ok(listed.includes(path), path);
  }
  assert.deepEqual(readdirSync(join(out, 'launch-hero')), ['atlas.svg']);
  assert.deepEqual(readdirSync(join(out, 'atlas')).sort(), ['atlas.css', 'atlas.js', 'index.html', 'kestrel.js']);
});

async function open(t, viewport, options) {
  const context = await browser.newContext({ viewport, reducedMotion: 'reduce', ...options });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const errors = [], files = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('response', response => {
    if (!response.ok()) errors.push(response.status());
  });
  await page.route('**/*', route => {
    const request = route.request();
    if (request.method() !== 'GET' || !request.url().startsWith(site.base)) {
      errors.push(request.resourceType());
      return route.abort();
    }
    files.push(request.url().slice(site.base.length));
    return route.continue();
  });
  t.after(async () => {
    await context.close();
    assert.deepEqual(errors, []);
  });
  await page.goto(site.base);
  assert.deepEqual(files.sort(), ['', 'copy.js', 'favicon.svg', 'launch-hero/atlas.svg', 'style.css']
    .filter(file => file !== 'copy.js' || options.javaScriptEnabled !== false));
  assert.equal(await page.locator('form, input, video, audio, iframe, .launch-hero script').count(), 0);
  return page;
}

// The shared style clips overflow at the body. Measure descendants too.
async function checkLayout(page) {
  const spills = await page.locator('.launch-hero *').evaluateAll(elements => elements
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
    const page = await open(t, viewport, { javaScriptEnabled: false });
    assert.equal(await page.locator('h1').textContent(), 'One memory for every AI you use.');
    assert.match(await page.locator('h1 + p').innerText(), /supported.*Claude Code.*Cursor.*explicitly/s);
    assert.match(await page.locator('.pitch').innerText(), /local.*[Ss]elf-hosted preview.*Managed hosting is proposed.*Sign-ups are closed/s);
    assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).scrollBehavior), 'auto');
    assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
    const poster = page.locator('[data-poster] img');
    assert.ok(await poster.evaluate(img => img.naturalWidth > 0));
    assert.ok((await poster.boundingBox()).y < height);
    await checkLayout(page);
    const actions = page.locator('.launch-hero .actions a');
    assert.equal(await actions.count(), 2);
    for (const action of await actions.all()) {
      const box = await action.boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= height, await action.innerText());
    }

    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter'); // Skip to content
    for (const target of ['atlas/index.html', 'early-access/index.html', '#install', 'start/index.html',
      '#data', '#limits', '#mission', 'experience/index.html', '#file']) {
      await page.keyboard.press('Tab');
      const link = page.locator(':focus');
      assert.equal(await link.getAttribute('href'), target);
      assert.ok(await link.evaluate(a => getComputedStyle(a).outlineStyle === 'solid'));
      const box = await link.boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= height, target);
    }
    await page.keyboard.press('Enter');
    await expect(page.locator('#file h2')).toBeInViewport();
  });

  for (const colorScheme of ['light', 'dark']) {
    test(`${width} · ${colorScheme} mode, accessible names and long text`, async t => {
      const page = await open(t, viewport, { colorScheme });
      const { violations } = await new AxeBuilder({ page }).analyze();
      assert.deepEqual(violations.map(v => v.id), []);
      await page.locator('.launch-hero :is(h1, p, a, figcaption)').evaluateAll(elements => {
        for (const el of elements) el.append(' ' + 'a-very-long-name'.repeat(3));
      });
      await checkLayout(page);
    });
  }
}

for (const javaScriptEnabled of [true, false]) {
  test(`keyboard from the homepage to Atlas, quickstart, install and closed early access (JS ${javaScriptEnabled})`, async t => {
    const page = await open(t, { width: 390, height: 844 }, { javaScriptEnabled });
    const follow = name => page.getByRole('link', { name, exact: true }).first().press('Enter');
    await follow('Explore the demo');
    await expect(page.locator(javaScriptEnabled ? '#atlas' : '#fallback')).toBeVisible();
    await expect(page.locator('main')).toContainText('Release 0.1.0 doesn’t include Atlas');
    await follow('Quickstart');
    await expect(page.locator('h1')).toHaveText('Your first memory handoff');
    await follow('Exograph');
    await follow('Install Exograph');
    await expect(page.locator('#install h2')).toBeInViewport();
    await expect(page.locator('#install h2 + .lead')).toContainText('For Atlas, build the candidate');
    await follow('Early access');
    await expect(page.locator('#closed')).toBeVisible();
    await expect(page.locator('#email')).toBeDisabled();
    await expect(page.locator('#send')).toBeDisabled();
    await expect(page.locator('meta[http-equiv]')).toHaveAttribute('content', /connect-src 'none'/);
    await follow('Install');
    await expect(page.locator('#install h2')).toBeInViewport();
  });
}

test('early access links back to the homepage from disk', async t => {
  const page = await browser.newPage({ offline: true, javaScriptEnabled: false, reducedMotion: 'reduce' });
  t.after(() => page.close());
  await page.goto(pathToFileURL(join(out, 'early-access/index.html')).href);
  const links = await page.locator('a[href^="../"]').evaluateAll(all => all.map(a => a.getAttribute('href')));
  assert.deepEqual(links, ['../index.html', '../index.html#data', '../index.html#install', '../index.html#install']);
  await page.getByRole('link', { name: 'Install Exograph' }).press('Enter');
  await expect(page.locator('#install h2')).toBeInViewport();
});

test('the shared preview image decodes at the advertised dimensions', async t => {
  const page = await open(t, { width: 1280, height: 800 }, {});
  const size = await page.evaluate(async () => {
    const meta = key => document.querySelector('meta[property="og:image' + key + '"]').content;
    const img = new Image();
    img.src = new URL(meta('')).pathname;
    await img.decode();
    return [img.naturalWidth, img.naturalHeight, Number(meta(':width')), Number(meta(':height'))];
  });
  assert.deepEqual(size, [1200, 630, 1200, 630]);
});
