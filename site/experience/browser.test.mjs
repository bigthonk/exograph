// Can a visitor follow the real story on a phone or with a keyboard, open each source and
// come back to where they were? record.test.mjs checks what the page quotes.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');

const site = 'https://example.test/exograph/';
const story = site + 'experience/index.html';
const { repository: github, sources } = JSON.parse(readFileSync(new URL('record.json', import.meta.url)));
const assets = new Set([
  'index.html', 'style.css', 'copy.js', 'history.js', 'memory.js', 'motion.css', 'launch-hero/atlas.svg', 'favicon.svg', 'experience/index.html',
  'experience/experience.css', 'scenarios/index.html', 'scenarios/stories.css',
  'scenarios/registry.js', 'scenarios/stories.js',
]);
const steps = ['claim', 'question', 'source', 'correction', 'check', 'decision', 'unknown'];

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

// The same files from a real server, for what depends on the browser's cache: a test that
// answers requests for the page turns it off, and then Chromium has to fetch the style
// sheets again on Back. It loses the place on any page whose address has a fragment when it
// has to do that, now and then, one with an empty style sheet too. A visitor's browser has
// kept them. Links to GitHub lead to a stand-in, which is another origin too.
async function serve(t) {
  const types = { html: 'text/html', css: 'text/css', js: 'text/javascript', svg: 'image/svg+xml' };
  const refused = [];
  t.after(() => assert.deepEqual(refused, []));
  const listen = async answer => {
    const server = createServer((request, response) => {
      const [type, body] = answer(request) ?? [];
      if (type === undefined) {
        refused.push(request.url);
        response.statusCode = 404;
        return response.end();
      }
      // As long as GitHub Pages lets a browser keep them.
      response.setHeader('Cache-Control', 'max-age=600');
      response.setHeader('Content-Type', type);
      return response.end(body);
    });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    t.after(() => new Promise(resolve => { server.close(resolve); server.closeAllConnections(); }));
    return `http://127.0.0.1:${server.address().port}/`;
  };
  const standIn = await listen(({ headers }) =>
    headers['sec-fetch-mode'] === 'navigate' ? ['text/html', '<title>GitHub</title>'] : undefined);
  const pages = await listen(({ url }) => {
    const asset = url.slice('/exograph/'.length);
    if (!url.startsWith('/exograph/') || !assets.has(asset)) return undefined;
    const type = types[asset.split('.').pop()];
    const body = readFileSync(new URL('../' + asset, import.meta.url));
    return [type, type === 'text/html' ? String(body).replaceAll(github, standIn) : body];
  });
  return { pages, story: pages + 'exograph/experience/index.html', github: standIn };
}

const top = locator => locator.evaluate(el => el.getBoundingClientRect().top);

for (const [width, height, colorScheme] of [
  [375, 667, 'light'], [390, 844, 'dark'], [1280, 800, 'light'],
]) {
  test(`the story and the ways back at ${width} by ${height}, ${colorScheme}`, async t => {
    const page = await visit(t, story, { viewport: { width, height }, colorScheme });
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
  const size = () => page.locator('main section').evaluateAll(all =>
    all.map(s => {
      const box = s.getBoundingClientRect();
      return [box.height, s.querySelector('h2').getBoundingClientRect().top - box.top];
    }));
  const sizes = await size();
  for (const id of steps) {
    const fresh = await page.context().newPage();
    await fresh.goto(`${story}#${id}`);
    const heading = fresh.locator(`#${id} h2`);
    const y = await top(heading);
    assert.ok(y >= 0 && y < 844, `#${id} opens with its heading at ${y}`);
    // Being the step the address names moves nothing on the page.
    await page.goto(`${story}#${id}`);
    assert.equal(await page.locator('section:target').getAttribute('id'), id);
    assert.deepEqual(await size(), sizes);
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
  await page.locator('summary').click();
  const links = await page.locator('main a[href^="https:"]').evaluateAll(all => all.map(a => a.href));
  assert.ok(links.every(href => href.startsWith(github)), links.join('\n'));
  for (const id of steps.slice(0, -1)) {
    for (const [n, path] of sources[id].entries()) {
      await page.goto(`${story}#${id}`);
      const source = page.locator(`#${id} .sources a`).nth(n);
      // This test answers for the page, so the browser keeps no style sheet (see serve), and
      // Chromium then comes back to the place or, now and then, to the step the address
      // names. Nowhere else will do, and the test that keeps the sheets takes the place only.
      await page.locator('#' + id).evaluate(step => step.scrollIntoView());
      const landing = await top(source);
      await source.scrollIntoViewIfNeeded();
      const before = await top(source);
      await source.press('Enter');
      await page.waitForURL(url => url.href === github + path);
      await page.goBack();
      assert.equal(page.url(), `${story}#${id}`);
      const after = await top(source);
      assert.ok([before, landing].some(y => Math.abs(after - y) < 2),
        `${path}: was at ${before}, or ${landing} with its step at the top, now at ${after}`);
    }
  }
});

// So a source is a plain link whatever its address, and the stand-in's address does for
// GitHub's in the test after this one. The file is read as text and parsed where nothing in it runs:
// a script could take itself out of the page before a look at the page finds it.
test('the page as written has no script, and its policy allows none', async t => {
  const page = await visit(t, 'about:blank');
  const html = readFileSync(new URL('index.html', import.meta.url), 'utf8');
  const { policies, active } = await page.evaluate(html => {
    const written = new DOMParser().parseFromString(html, 'text/html');
    return {
      policies: [...written.querySelectorAll('meta[http-equiv]')].map(el =>
        [el.parentElement.localName, el.httpEquiv, el.content]),
      // What is in a template is not among the elements, and a template can be a shadow root.
      active: [...written.querySelectorAll('*')]
        .filter(el => el.matches('script, iframe, object, embed, template') ||
          el.getAttributeNames().some(name => name.startsWith('on')))
        .map(el => el.outerHTML),
    };
  }, html);
  assert.deepEqual(policies, [['head', 'Content-Security-Policy',
    "default-src 'none'; style-src 'self'; img-src 'self'; connect-src 'none'; base-uri 'none'; form-action 'none'"]]);
  assert.deepEqual(active, []);
});

test('Back from a source comes to where the reader was', async t => {
  const { pages, story, github } = await serve(t);
  // No other host can be reached.
  const browser = await chromium.launch({ args: ['--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1'] });
  t.after(() => browser.close());
  const context = await browser.newContext({ reducedMotion: 'reduce', viewport: { width: 390, height: 844 } });
  const page = await context.newPage();
  page.setDefaultTimeout(10_000);
  const elsewhere = [];
  context.on('weberror', e => elsewhere.push(e.error().message));
  context.on('request', request => {
    if (![pages, github].some(origin => request.url().startsWith(origin))) elsewhere.push(request.url());
  });
  t.after(() => assert.deepEqual(elsewhere, []));
  await page.goto(story);
  await page.locator('summary').click();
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
  await page.waitForURL(story + '#main');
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
