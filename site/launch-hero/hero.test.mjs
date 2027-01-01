// Exercise the same committed export that Pages serves, with a fresh cache on each visit.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, mkdtempSync, readdirSync, rmSync, statSync } from 'node:fs';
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
  for (const path of ['', 'atlas/', 'demo/', 'start/', 'mission/']) {
    assert.ok(listed.includes(path), path);
  }
  assert.ok(statSync(join(out, 'Exograph-question.mp4')).size > 0);
  assert.deepEqual(readdirSync(join(out, 'launch-hero')), ['atlas.svg']);
  assert.deepEqual(readdirSync(join(out, 'atlas')).sort(), ['atlas.css', 'atlas.js', 'index.html']);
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
  assert.deepEqual(files.sort(), ['', 'analytics.js', 'copy.js', 'favicon.svg', 'history.js', 'memory.js', 'motion.css', 'style.css']
    .filter(file => !file.endsWith('.js') || options.javaScriptEnabled !== false));
  assert.equal(await page.locator('form, input:not(#slider), audio, iframe, .opening script').count(), 0);
  await expect(page.locator('video')).toHaveCount(1);
  await expect(page.locator('video')).toHaveAttribute('preload', 'none');
  await expect(page.locator('video')).toHaveAttribute('src', 'Exograph-question.mp4');
  await expect(page.locator('#player')).toBeHidden();
  return page;
}

// The shared style clips overflow at the body. Measure descendants too.
async function checkLayout(page) {
  const spills = await page.locator('.opening :is(.intro, .actions, .transport, #sky, .replay-key, h1, p, .button, .fallback)').evaluateAll(elements => elements
    .filter(el => {
      const box = el.getBoundingClientRect();
      return box.left < -0.5 || box.right > innerWidth + 0.5 || el.scrollWidth > el.clientWidth + 1;
    })
    .map(el => el.outerHTML.slice(0, 80)));
  assert.deepEqual(spills, []);
}

for (const [width, height] of [[390, 844], [768, 1024], [1280, 800]]) {
  const viewport = { width, height };
  test(`${width} · no scripts, reduced motion and keyboard navigation`, async t => {
    const page = await open(t, viewport, { javaScriptEnabled: false });
    assert.equal((await page.locator('h1').innerText()).replace(/\s+/g, ' '), 'The model is one node.');
    assert.match(await page.locator('.intro').innerText(), /one node.*shared memory.*discover/is);
    assert.doesNotMatch(await page.locator('body').innerText(), /managed hosting|early access|sign-ups/i);
    assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).scrollBehavior), 'auto');
    assert.equal(await page.evaluate(() => document.getAnimations().length), 0);
    assert.equal(await page.locator('.opening :is(#watch, .transport, #sky, .replay-key):visible').count(), 0);
    await checkLayout(page);
    const actions = page.locator('.intro a');
    assert.equal(await actions.count(), 4);
    for (const action of await actions.all()) {
      const box = await action.boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= height, await action.innerText());
    }

    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter'); // Skip to content
    for (const target of ['atlas/index.html', 'mission/index.html', 'start/index.html', '#install']) {
      await page.keyboard.press('Tab');
      const link = page.locator(':focus');
      assert.equal(await link.getAttribute('href'), target);
      assert.ok(await link.evaluate(a => getComputedStyle(a).outlineStyle === 'solid'));
      const box = await link.boundingBox();
      assert.ok(box.y >= 0 && box.y + box.height <= height, target);
    }
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Enter');
    await expect(page.locator('h1')).toHaveText('Your first memory handoff');
  });

  for (const colorScheme of ['light', 'dark']) {
    test(`${width} · ${colorScheme} mode, accessible names and long text`, async t => {
      const page = await open(t, viewport, { colorScheme });
      const { violations } = await new AxeBuilder({ page }).analyze();
      assert.deepEqual(violations.map(v => v.id), []);
      await page.locator('.intro :is(h1, p, a, button)').evaluateAll(elements => {
        for (const el of elements) el.append(' ' + 'a-very-long-name'.repeat(3));
      });
      await checkLayout(page);
    });
  }
}

for (const javaScriptEnabled of [true, false]) {
  test(`keyboard from the homepage to Atlas, quickstart, install and engineering (JS ${javaScriptEnabled})`, async t => {
    const page = await open(t, { width: 390, height: 844 }, { javaScriptEnabled });
    const follow = name => page.getByRole('link', { name, exact: true }).first().press('Enter');
    await follow('Explore Atlas');
    await expect(page.locator(javaScriptEnabled ? '#atlas' : '#fallback')).toBeVisible();
    await expect(page.locator('h1:visible')).toHaveText(/Building\s*Exograph/);
    await expect(page.locator(javaScriptEnabled ? '#welcome' : '#fallback')).toContainText('1555');
    await page.locator('footer a[href="../start/index.html"]').press('Enter');
    await expect(page.locator('h1')).toHaveText('Your first memory handoff');
    await follow('Exograph');
    await page.locator('.intro a[href="#install"]').press('Enter');
    await expect(page.locator('#install h2')).toBeInViewport();
    await expect(page.locator('#install h2 + .lead')).toContainText('Release 0.2.0 needs');
    await follow('Engineering');
    await expect(page.locator('#scale')).toBeVisible();
    await expect(page.locator('meta[http-equiv]')).toHaveAttribute('content', /connect-src https:\/\/gateway\.umami\.is\/api\/send$/);
    await follow('Install');
    await expect(page.locator('#install h2')).toBeInViewport();
  });
}

test('essay links back to the homepage from disk', async t => {
  const page = await browser.newPage({ offline: true, javaScriptEnabled: false });
  t.after(() => page.close());
  await page.goto(pathToFileURL(join(out, 'mission/index.html')).href);
  await page.getByRole('link', { name: 'Install Exograph' }).press('Enter');
  await expect(page.locator('#install h2')).toBeInViewport();
});

test('every page shares the same versioned card, including when scripts are disabled', () => {
  const png = readFileSync(join(out, 'social/card.png'));
  const id = createHash('sha256').update(png).digest('hex').slice(0, 10);
  const path = `social/card-${id}.png`;
  assert.ok(png.length <= 300000 && png.equals(readFileSync(join(out, path))));
  for (const route of pages(out)) {
    const html = readFileSync(join(out, route, 'index.html'), 'utf8');
    for (const tag of ['property="og:image"', 'name="twitter:image"']) {
      assert.ok(html.includes(`<meta ${tag} content="https://exograph.ai/${path}">`), route);
    }
  }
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

test('reduced motion pauses the replay and the keyboard inspects a change', async t => {
  const page = await open(t, { width: 390, height: 844 }, {});
  const slider = page.getByRole('slider', { name: 'Pull requests in replay' });
  await expect(page.locator('#toggle')).toHaveAccessibleName('Play replay');
  await expect(slider).toHaveValue(await slider.getAttribute('max'));
  await slider.press('Home');
  await expect(slider).toHaveValue('1');
  await expect(page.locator('#record')).toBeVisible();
  await expect(page.locator('#headline')).toHaveAttribute('href', 'https://github.com/bigthonk/exograph/pull/1');
  await page.locator('#back').press('Enter');
  await expect(page.locator('#record')).toBeHidden();
  await expect(page.locator('#toggle')).toBeFocused();
});

test('production views and engagement send only approved fields to the mock tracker', async t => {
  const page = await browser.newPage();
  t.after(() => page.close());
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'webdriver', { value: false });
    Object.defineProperty(navigator, 'clipboard', { value: { writeText: async () => {} } });
  });
  const external = [];
  await page.route('**/*', route => {
    const url = new URL(route.request().url());
    if (url.origin === 'https://exograph.ai') {
      const path = url.pathname.replace(/\/$/, '/index.html');
      return route.fulfill({ path: join(out, path) });
    }
    external.push(url.href);
    if (url.href !== 'https://cloud.umami.is/script.js') return route.abort();
    return route.fulfill({ contentType: 'application/javascript', body: `
      window.calls = [];
      window.umami = { track: fn => calls.push(fn({url: location.href, referrer: document.referrer})) };
    ` });
  });
  for (const path of pages(out)) {
    await page.goto('https://exograph.ai/' + path + '?utm_source=linkedin&secret=private#private',
      { referer: 'https://example.org/private' });
    assert.deepEqual(await page.evaluate(() => window.calls), [
      { url: 'https://exograph.ai/' + path + '?utm_source=linkedin', referrer: 'https://example.org', name: undefined },
    ]);
    if (path === '') {
      const film = page.locator('#player video');
      for (const event of ['playing', 'playing', 'ended']) await film.dispatchEvent(event);
      await page.locator('#install button').first().dispatchEvent('click');
      assert.deepEqual(await page.evaluate(() => calls.slice(1).map(c => c.name)),
        ['Film started', 'Film finished', 'Install command copied']);
    } else if (path === 'atlas/') {
      await page.locator('#slider').dispatchEvent('input');
      assert.deepEqual(await page.evaluate(() => calls.slice(1).map(c => c.name)), ['Atlas interaction']);
    }
  }
  assert.deepEqual(external, pages(out).map(() => 'https://cloud.umami.is/script.js'));
});

for (const [width, height] of [[320, 568], [360, 740], [390, 844], [430, 932]]) {
  test(width + 'px phone · navigation, replay and touch controls', async t => {
    const page = await open(t, { width, height }, { hasTouch: true, isMobile: true });
    const menu = page.getByRole('button', { name: 'Menu', exact: true });
    const nav = page.locator('header nav');
    await expect(nav).toBeHidden();
    await menu.tap();
    await expect(nav).toBeVisible();
    await nav.getByRole('link', { name: 'Atlas' }).press('Escape');
    await expect(menu).toBeFocused();
    await expect(nav).toBeHidden();
    await checkLayout(page);
    const actions = await page.locator('.intro .actions').boundingBox();
    assert.ok(actions.height < 60);
    assert.ok((await page.locator('#sky').boundingBox()).y < height * 0.7);
    if (width >= 360) await expect(page.locator('#slider')).toBeInViewport({ ratio: 1 });
    await page.getByRole('link', { name: 'Explore Atlas' }).tap();
    const graph = page.locator('#sky');
    await expect(graph).toHaveCSS('touch-action', /pan-y/);
    await page.locator('#plus').tap();
    await expect(graph).toHaveCSS('touch-action', 'none');
    await page.locator('#fit').tap();
    await expect(graph).toHaveCSS('touch-action', /pan-y/);
    assert.ok((await page.locator('#slider').boundingBox()).width >= width * 0.9);
  });
}
