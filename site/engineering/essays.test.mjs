// From the repository root, after installing the UI dependencies and Chromium
// as in CONTRIBUTING.md, run node --test site/engineering/essays.test.mjs.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');
const root = new URL('../../', import.meta.url);
const read = path => readFileSync(new URL(path, root), 'utf8').replaceAll('\r\n', '\n');
const revision = '68d04fe663b28f7aee78a329ba090fb20a30ab81';

// Works in a shallow checkout. After a change, compare the cited passages with
// the essays, update the prose and permalinks, then refresh the digests below.
test('essay sources have not changed since ' + revision, () => {
  const essays = ['mission', 'engineering'].map(name => read('site/' + name + '/index.html'));
  for (const page of essays) {
    assert.ok(page.includes('<code>' + revision.slice(0, 9) + '</code>'));
    for (const [, sha] of page.matchAll(/\/blob\/([^/]+)\//g)) {
      assert.equal(sha, revision, 'Check the source revision of each permalink');
    }
  }
  function source(path, digest, start, end) {
    assert.ok(essays.some(page => page.includes('/blob/' + revision + '/' + path)), path);
    let text = read(path);
    if (start) {
      const from = text.indexOf(start);
      const to = text.indexOf(end, from);
      assert.ok(from >= 0 && to > from, path + ' changed near ' + start);
      text = text.slice(from, to);
    }
    assert.equal(createHash('sha256').update(text).digest('hex'), digest,
      'Review the essays against ' + path + (start ? ' near ' + start : ''));
  }

  source('docs/WHY.md', 'abcf915d64ec75ef6d799b09e9d0f56339303ace982e0761233db951e5b62a14');
  assert.match(read('README.md'), /^Pre-alpha · macOS and Linux · Apache-2\.0$/m);
  // Includes "What works today" and "Why Rust and Rattle".
  source('README.md', '9e3926ca4b16da691ddf1bbbebd642a5ddb9e81a224445c3b274139cf0c49db0',
    '## The mission\n', '## For AI agents\n');
  source('README.md', 'f50c569445f91801af9af9a118163bcb37b795f9ed1230caeff7e67f8875d4e4',
    '## Limits\n', '## Does it work?\n');
  source('README.md', '3b9e84e84742a84ff354e5c7446b50cf09831ff44b688d64bba55d99c297ed9b',
    '## The handoff\n', '## What is on your disk\n');
  source('docs/RATTLE.md', '7229e97be13cf4b34f8af7c80368b6d2bd06c6f618b324585debc66abeadc405');
  source('rattle/TOOLCHAIN.md', '4126265cb5f148b8ac1e08a82888e7a53527ef0f874ff3e9c73dc2eecc7b8673',
    'Rattle runs only on', '\n**Where things are.');
  source('rattle/assurance/README.md', 'af8c6695c74502dd51f7d4f97674b01f841f07ad2418589e73bc75cb5f156b77');
  source('rattle/rt/crates/exo_notes_gate/src/gate.rt',
    'a6b7772b4f95bacbca747d20c240033168288379b06f6cfea76f3ceed2da848e',
    '    pub fn notes(&self, vault:', '    {\n');
  source('eval/memory_scale/results.md', 'fb1f1e5b195f043895f3746090f998731c3db81846bbb23273fd9da94ec55770');
  source('eval/memory_scale/README.md', 'f886185d187e4727d642d11841d9e7e2525378021de388d9e721c69f77f351e7');
  source('docs/BENCHMARKS.md', '53af520ce727bb0c6a520faaddd62cc9bc040659ca7a067c1ae45e8abb4b4c37');
});

const site = 'https://example.test/project/';
const headings = {
  mission: ['mission', 'connections', 'evidence', 'control', 'today'],
  engineering: ['engineering', 'first-read', 'builds', 'vault', 'benchmarks'],
};

function inViewport(element) {
  const rect = element.getBoundingClientRect();
  return rect.top >= 0 && rect.bottom <= innerHeight && rect.left >= 0 && rect.right <= innerWidth;
}

for (const [name, ids] of Object.entries(headings)) {
  const other = name === 'mission' ? 'engineering' : 'mission';
  test(name + ' supports keyboard reading and direct links', async t => {
    const browser = await chromium.launch();
    t.after(() => browser.close());
    const context = await browser.newContext({ offline: true, reducedMotion: 'reduce' });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('console', msg => { if (msg.type() === 'error') errors.push(msg.text()); });
    await page.route('**/*', route => {
      const url = route.request().url();
      if (!url.startsWith(site)) {
        errors.push(url);
        return route.abort();
      }
      const path = url.slice(site.length) + (url.endsWith('/') ? 'index.html' : '');
      return route.fulfill({ path: fileURLToPath(new URL('site/' + path, root)) });
    });

    const url = site + name + '/';
    for (const width of [390, 1280]) {
      await page.setViewportSize({ width, height: 844 });
      await page.goto(url);
      assert.equal(await page.locator('link[rel=canonical]').getAttribute('href'),
        'https://exograph.ai/' + name + '/');
      assert.deepEqual(await page.locator('h1, h2').evaluateAll(nodes =>
        nodes.map(h => [h.id, h.querySelector('a').hash])), ids.map(id => [id, '#' + id]));
      assert.ok(await page.evaluate(() => [...document.links].every(a =>
        !a.hash || a.pathname !== location.pathname || document.getElementById(a.hash.slice(1)))));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      for (const colorScheme of ['light', 'dark']) {
        await page.emulateMedia({ colorScheme });
        const { violations } = await new AxeBuilder({ page }).analyze();
        assert.deepEqual(violations.map(v => [v.id, v.nodes.map(n => n.target)]), []);
      }

      await page.keyboard.press('Tab');
      assert.ok(await page.locator('.skip:focus-visible').evaluate(inViewport));
      await page.keyboard.press('Enter');
      assert.ok(await page.locator('main:focus').count());
      for (const link of await page.locator('main a').all()) {
        await page.keyboard.press('Tab');
        assert.ok(await link.evaluate(a => a.matches(':focus-visible') &&
          getComputedStyle(a).outlineStyle !== 'none'), await link.innerText());
      }
      for (const id of ids) {
        await page.goto(url + '#' + id);
        assert.ok(await page.locator(':target').evaluate(inViewport), id);
      }
      await page.locator('header a[href="../' + other + '/"]').press('Enter');
      assert.equal(page.url(), site + other + '/');
      await page.locator('header a[href="../#install"]').press('Enter');
      assert.equal(page.url(), site + '#install');
      assert.ok(await page.locator('#install').isVisible());
    }
    assert.deepEqual(errors, []);
  });
}
