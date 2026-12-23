// Can a colleague open each shared decision from a clean browser, inspect
// the evidence, replay it and try a handoff without the sender's session?
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');

const site = 'https://example.test/exograph/';
const library = site + 'scenarios/';
const assets = new Set([
  'scenarios/', 'scenarios/index.html', 'scenarios/stories.js', 'scenarios/stories.css',
  'scenarios/registry.js', 'demo/index.html', 'demo/demo.css', 'demo/demo.js', 'demo/replay.js',
  'style.css', 'favicon.svg',
]);
const stories = {
  'launch-reversal': [/Alice.*Thursday/s, /Scout.*accessibility review/s, /Alice.*Friday/s],
  'disputed-inference': [/triage-bot.*2027-02-03/s, /Release calendar.*2027-06-02/s, /Dario.*did not agree/s],
  'stale-decision': [/Mara.*30 seconds/s, /changed.*return 30 \* 2/s, /Theo.*five minutes/s],
};

// Serve only the static site, at a project subpath. Catch unexpected requests.
async function visit(t, browser, url, width) {
  const context = await browser.newContext({ viewport: { width, height: 812 }, offline: true });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.setDefaultTimeout(10_000);
  await page.route('**/*', route => {
    const request = route.request().url();
    const asset = request.slice(site.length).split('?')[0];
    if (!request.startsWith(site) || !assets.has(asset)) {
      errors.push(request);
      return route.abort();
    }
    const file = new URL('../' + asset + (asset.endsWith('/') ? 'index.html' : ''), import.meta.url);
    if (!existsSync(file)) {
      errors.push('Missing ' + asset);
      return route.fulfill({ status: 404, body: 'Missing page' });
    }
    return route.fulfill({ path: fileURLToPath(file) });
  });
  t.after(() => assert.deepEqual(errors, []));
  const response = await page.goto(url);
  assert.equal(response.status(), 200, url);
  return page;
}

test('opening a local copy never offers a file path to share', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ offline: true });
  await page.goto(new URL('index.html#stale-decision', import.meta.url).href);
  assert.match(await page.locator('#stage').innerText(), /Mara/);
  assert.ok(await page.locator('#copy').isHidden());
  assert.equal(await page.locator('input').inputValue(), '');
  await page.getByRole('link', { name: /try the handoff/i }).click();
  assert.match(await page.locator('#answer').innerText(), /Thursday/);
});

test('only exact sample IDs select a story, including on history navigation', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await visit(t, browser, library + '#constructor', 375);
  for (const hash of ['constructor', '__proto__', '../demo/', 'stale-decision?sample=other',
    'launch-reversal%2Fother', 'https://example.test/', 'unknown']) {
    await page.goto(library + '#' + hash);
    await page.getByText(/Unknown sample/).waitFor();
    assert.ok(await page.locator('article').isHidden());
    assert.equal(await page.locator('input').inputValue(), '');
  }
  await page.locator('nav a').first().click();
  await page.locator('#next').click();
  await page.goBack();
  await page.getByText(/Unknown sample/).waitFor();
  await page.goForward();
  await page.getByText(/The launch is Thursday/).waitFor();
});

test('clipboard denial leaves a selectable, clean link', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await visit(t, browser, library + 'index.html?extra=discard#stale-decision', 375);
  await page.evaluate(() => {
    navigator.clipboard.writeText = async () => { throw new Error('Denied'); };
  });
  await page.locator('#copy').click();
  const link = page.getByRole('textbox');
  assert.equal(await link.inputValue(), library + '#stale-decision');
  assert.ok(await link.evaluate(el => el.readOnly && document.activeElement === el &&
    el.selectionStart === 0 && el.selectionEnd === el.value.length));
  await page.locator('nav a').first().click();
  await page.getByText(/The launch is Thursday/).waitFor();
  assert.ok(await link.isHidden());
});

for (const [id, stages] of Object.entries(stories)) {
  test('share and replay ' + id, async t => {
    const browser = await chromium.launch();
    t.after(() => browser.close());
    const sender = await visit(t, browser, library + '?extra=discard', 1280);
    await sender.context().grantPermissions(['clipboard-read', 'clipboard-write']);
    await sender.locator(`nav a[href="#${id}"]`).click();
    await sender.locator('#next').dblclick();
    assert.match(await sender.locator('#stage').innerText(), stages[1]);
    await sender.getByRole('button', { name: 'Copy link' }).click();
    await sender.getByText('Copied', { exact: true }).waitFor();
    const link = await sender.evaluate(() => navigator.clipboard.readText());
    assert.equal(link, library + '#' + id);

    const page = await visit(t, browser, link, 375);
    const stage = page.locator('#stage');
    const first = await stage.innerText();
    for (const [index, pattern] of stages.entries()) {
      if (index) await page.locator('#next').press('Enter');
      assert.match(await stage.innerText(), pattern);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    assert.deepEqual((await new AxeBuilder({ page }).analyze()).violations.map(v => v.id), []);
    await page.getByRole('button', { name: 'Replay' }).click();
    assert.equal(await stage.innerText(), first);
    await page.getByRole('link', { name: /try the handoff/i }).click();
    assert.equal(page.url(), site + 'demo/index.html');
    await page.getByRole('button', { name: /move launch to friday/i }).click();
    assert.match(await page.locator('#answer').innerText(), /Friday/);
  });
}
