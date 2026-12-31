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
  const essays = ['engineering'].map(name => read('site/' + name + '/index.html'));
  for (const page of essays) {
    assert.ok(page.includes('<code>' + revision.slice(0, 9) + '</code>'));
    for (const [, sha] of page.matchAll(/\/blob\/([^/]+)\//g)) {
      assert.equal(sha, revision, 'Check the source revision of each permalink');
    }
  }
  function source(path, digest, start, end) {
    const cited = path.replace('rattle/crates/', 'rattle/rt/crates/');
    assert.ok(essays.some(page => page.includes('/blob/' + revision + '/' + cited)), path);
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

  const mission = read('site/mission/index.html');
  for (const section of read('docs/WHY.md').matchAll(/^## (.+)$/gm)) {
    assert.ok(mission.includes('>' + section[1] + '</a>'), section[1]);
  }
  assert.match(read('README.md'), /^Pre-alpha · macOS and Linux · Apache-2\.0$/m);
  source('README.md', 'f50c569445f91801af9af9a118163bcb37b795f9ed1230caeff7e67f8875d4e4',
    '## Limits\n', '## Does it work?\n');
  source('README.md', '3b9e84e84742a84ff354e5c7446b50cf09831ff44b688d64bba55d99c297ed9b',
    '## The handoff\n', '## What is on your disk\n');
  source('docs/RATTLE.md', 'cd8f248f4c729a9e57a63b7096394d1532d5b355f436e9e751d09972ab3f5ba4');
  source('rattle/TOOLCHAIN.md', '4126265cb5f148b8ac1e08a82888e7a53527ef0f874ff3e9c73dc2eecc7b8673',
    'Rattle runs only on', '\n**Where things are.');
  source('rattle/assurance/README.md', '5ea7dd603a675bd8ef606d1b5828af254f4fdffaa8fe3e5a5f9347853f03e0d3');
  source('rattle/crates/exo_notes_gate/src/gate.rt',
    'a6b7772b4f95bacbca747d20c240033168288379b06f6cfea76f3ceed2da848e',
    '    pub fn notes(&self, vault:', '    {\n');
  source('docs/BENCHMARKS.md', '53af520ce727bb0c6a520faaddd62cc9bc040659ca7a067c1ae45e8abb4b4c37');
});

const site = 'https://example.test/project/';
const headings = {
  mission: ['mission', 'connections', 'evidence', 'compounding', 'control', 'network', 'question'],
  engineering: ['engineering', 'scale', 'confidence', 'builds', 'vault', 'benchmarks'],
};

function inViewport(element) {
  const rect = element.getBoundingClientRect();
  return rect.top >= 0 && rect.bottom <= innerHeight && rect.left >= 0 && rect.right <= innerWidth;
}

for (const [name, ids] of Object.entries(headings)) {
  const other = name === 'engineering' ? 'mission' : 'engineering';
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
      await page.locator('header a[href="../index.html#install"]').press('Enter');
      assert.equal(page.url(), site + 'index.html#install');
      assert.ok(await page.locator('#install').isVisible());
    }
    assert.deepEqual(errors, []);
  });
}
