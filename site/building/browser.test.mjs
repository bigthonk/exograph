// Can a visitor find the real story on the first screen, follow it on a phone or with a
// keyboard, open each source and come back to where they were?
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');

const site = 'https://example.test/exograph/';
const story = site + 'building/index.html';
const github = 'https://github.com/bigthonk/exograph/';
const assets = new Set([
  'index.html', 'style.css', 'copy.js', 'favicon.svg', 'building/index.html',
  'building/building.css', 'scenarios/index.html', 'scenarios/stories.css',
  'scenarios/registry.js', 'scenarios/stories.js',
]);
const steps = ['claim', 'question', 'source', 'correction', 'check', 'decision', 'unknown'];
// The sources of each step, as read and checked by hand.
const sources = {
  claim: [
    'pull/497',
  ],
  question: [
    'blob/e91a856eaad37faf3fd31110b0cad1e451332466/docs/WHY.md?plain=1#L14-L16',
    'issues/591',
  ],
  source: [
    'pull/497',
    'commit/035f178e0b91f4c6bc33305910c8c5f959c9f254',
  ],
  correction: [
    'commit/f47ab336bc52090a0a9853b0dd2b0bc744f8cd0c',
    'blob/f47ab336bc52090a0a9853b0dd2b0bc744f8cd0c/docs/WHY.md?plain=1#L14-L20',
  ],
  check: [
    'actions/runs/51512402330',
    'actions/runs/51512402231',
    'tree/f47ab336bc52090a0a9853b0dd2b0bc744f8cd0c/.github/workflows',
  ],
  decision: [
    'pull/588',
    'commit/035f178e0b91f4c6bc33305910c8c5f959c9f254',
  ],
};

// Serve the static site at a project subpath. A GitHub page is a stand-in, so that the
// test uses no network; anything else that is asked for is an error.
async function visit(t, url, options) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  // Without reduced motion the page is still scrolling when a position is read.
  const context = await browser.newContext({ reducedMotion: 'reduce', ...options });
  const page = await context.newPage();
  page.setDefaultTimeout(10_000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await context.route('**/*', route => {
    const request = route.request();
    if (request.isNavigationRequest() && request.url().startsWith(github)) {
      return route.fulfill({ contentType: 'text/html', body: '<title>GitHub</title>' });
    }
    const asset = request.url().slice(site.length);
    if (!request.url().startsWith(site) || !assets.has(asset)) {
      errors.push(request.url());
      return route.abort();
    }
    return route.fulfill({ path: fileURLToPath(new URL('../' + asset, import.meta.url)) });
  });
  t.after(() => assert.deepEqual(errors, []));
  await page.goto(url);
  return page;
}

const top = locator => locator.evaluate(el => el.getBoundingClientRect().top);

for (const [width, height, colorScheme] of [
  [375, 667, 'light'], [390, 844, 'dark'], [1280, 800, 'light'],
]) {
  test(`the story from the first screen at ${width} by ${height}, ${colorScheme}`, async t => {
    const page = await visit(t, site + 'index.html', { viewport: { width, height }, colorScheme });
    const link = page.getByRole('link', { name: 'Building Exograph with Exograph' });
    const box = await link.boundingBox();
    assert.ok(box.y >= 0 && box.y + box.height <= height, `the link ends at ${box.y + box.height}`);
    await link.click();
    assert.equal(page.url(), story);
    assert.equal(await page.locator('h1').innerText(), 'Building Exograph with Exograph');
    await page.locator('summary').click();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const { violations } = await new AxeBuilder({ page }).analyze();
    assert.deepEqual(violations.map(v => [v.id, v.nodes.map(n => n.target)]), []);
    await page.getByRole('link', { name: '← Back to the homepage' }).click();
    assert.equal(page.url(), site + 'index.html');
    await page.goBack();
    await page.getByRole('link', { name: 'See three fictional decision stories' }).click();
    assert.equal(page.url(), site + 'scenarios/index.html');
  });
}

test('each step has a link of its own that opens at that step', async t => {
  const page = await visit(t, story, { viewport: { width: 390, height: 844 } });
  const hashes = await page.locator('main nav a').evaluateAll(all => all.map(a => a.hash));
  assert.deepEqual(hashes, steps.map(id => '#' + id));
  assert.deepEqual(await page.locator('main section').evaluateAll(all => all.map(s => s.id)), steps);
  for (const id of steps) {
    const fresh = await page.context().newPage();
    await fresh.goto(`${story}#${id}`);
    const heading = fresh.locator(`#${id} h2`);
    const y = await top(heading);
    assert.ok(y >= 0 && y < 844, `#${id} opens with its heading at ${y}`);
    // The heading is the link to copy.
    assert.equal(await heading.locator('a').evaluate(a => a.href), `${story}#${id}`);
    await fresh.close();
  }
});

test('every step says who, and each source opens and comes back to its step', async t => {
  const page = await visit(t, story, { viewport: { width: 390, height: 844 } });
  for (const id of steps.slice(0, -1)) {
    const step = page.locator('#' + id);
    assert.match(await step.locator('.who').innerText(), /\S+ (on record|retold)$/);
    assert.deepEqual(await step.locator('.sources a').evaluateAll(all => all.map(a => a.href)),
      sources[id].map(path => github + path));
  }
  // A quotation names its source, and the reader can open the same address.
  const quotes = await page.locator('blockquote').evaluateAll(all => all.map(quote => [
    quote.cite, [...quote.closest('section').querySelectorAll('.sources a')].map(a => a.href),
  ]));
  assert.equal(quotes.length, 4);
  for (const [cite, listed] of quotes) assert.ok(listed.includes(cite), cite);
  await page.locator('summary').click();
  const links = await page.locator('main a[href^="https:"]').evaluateAll(all => all.map(a => a.href));
  assert.ok(links.every(href => href.startsWith(github)), links.join('\n'));
  assert.equal(await page.locator('.rounds a').count(), 48 - 36 + 1);
  for (const id of steps.slice(0, -1)) {
    for (const [n, path] of sources[id].entries()) {
      await page.goto(`${story}#${id}`);
      const source = page.locator(`#${id} .sources a`).nth(n);
      await source.scrollIntoViewIfNeeded();
      const before = await top(source);
      await source.press('Enter');
      await page.waitForURL(url => url.href === github + path);
      await page.goBack();
      assert.equal(page.url(), `${story}#${id}`);
      const after = await top(source);
      assert.ok(Math.abs(after - before) < 2, `${path}: was at ${before}, now at ${after}`);
    }
  }
});

test('a keyboard reaches everything in reading order, without JavaScript', async t => {
  const page = await visit(t, story, { viewport: { width: 390, height: 844 }, javaScriptEnabled: false });
  const focused = () => page.locator(':focus');
  for (const name of ['Skip to content', 'Exograph', '← Back to the homepage']) {
    await page.keyboard.press('Tab');
    assert.equal(await focused().innerText(), name);
  }
  for (let i = 0; i < 2; i += 1) await page.keyboard.press('Shift+Tab');
  await page.keyboard.press('Enter');
  assert.equal(page.url(), story + '#main');
  // From the main part on, Tab goes through its links and the list of rounds as they stand.
  const expected = await page.locator('main a, main summary').allTextContents();
  const rounds = await page.locator('.rounds a').allTextContents();
  const reached = [];
  for (let i = 0; i < expected.length; i += 1) {
    await page.keyboard.press('Tab');
    reached.push(await focused().textContent());
    const seen = await focused().boundingBox();
    assert.ok(seen.y > -1 && seen.y + seen.height < 845, `${reached.at(-1)} is on the screen: ${JSON.stringify(seen)}`);
    if (reached.at(-1) === 'Check all thirteen rounds') await page.keyboard.press('Enter');
  }
  assert.deepEqual(reached, expected);
  assert.equal(reached.filter(name => rounds.includes(name)).length, 13);
  await page.keyboard.press('Shift+Tab');
  assert.equal(await focused().innerText(), 'Back to the homepage');
  await page.keyboard.press('Enter');
  await page.waitForURL(site + 'index.html');
});
