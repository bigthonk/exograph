import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');
const atlas = new URL('index.html', import.meta.url);
test('every link traces one earlier merge through a named file', () => {
  const raw = readFileSync(new URL('../history.js', atlas), 'utf8');
  const [data, evidence] = raw
    .trim()
    .split(';const evidence=')
    .map((part, i) => JSON.parse(i ? part.slice(0, -1) : part.slice('const data='.length)));
  assert.equal(data.length, 948);
  assert.equal(new Set(data.map((d) => d[0])).size, 948);
  assert.equal(evidence.length, data.length);
  assert.equal(data.flatMap((d) => d[2]).length, 1345);
  data.forEach(([number, group, earlier], i) => {
    const [commit, date, title, files] = evidence[i];
    assert.match(commit, /^[a-f0-9]{8}$/);
    assert.match(date, /^2026-12-\d{2}$/);
    assert.ok(title && number > 0 && group >= 0 && group < 6);
    assert.equal(earlier.length, files.length);
    earlier.forEach((j, k) => assert.ok(Number.isInteger(j) && j >= 0 && j < i && files[k]));
  });
  assert.equal(data.at(-1)[0], 1555);
  assert.equal(data[data.at(-1)[2][0]][0], 5);
});

async function open(t, options) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const context = await browser.newContext({ offline: true, hasTouch: true, ...options });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const errors = [];
  const allowed = new Set(
    ['index.html', 'atlas.css', 'atlas.js', '../history.js', '../favicon.svg'].map(
      (name) => new URL(name, atlas).href,
    ),
  );
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('request', (request) => {
    if (!allowed.has(request.url()) || request.method() !== 'GET')
      errors.push(request.resourceType());
  });
  t.after(() => assert.deepEqual(errors, []));
  await page.goto(atlas.href);
  return page;
}

for (const width of [320, 390, 1280]) {
  const viewport = { width, height: 844 };
  test('Atlas search, links, timeline and access at ' + width, async (t) => {
    const page = await open(t, { viewport, reducedMotion: 'reduce' });
    await expect(page.locator('#meter')).toHaveText('948 / 948');
    await expect(page.getByRole('button', { name: 'Play replay' })).toBeVisible();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const search = page.locator('#search');
    await search.fill('not-a-known-change');
    await expect(page.locator('#results')).toHaveText('No matching change.');
    await search.fill('#1555');
    await search.press('Enter');
    await expect(page.locator('#title')).toContainText('Retire SQLite');
    await expect(page.locator('#open')).toHaveAttribute(
      'href',
      'https://github.com/bigthonk/exograph/pull/1555',
    );
    await expect(page.locator('#links button').first()).toContainText('BUILD.bazel');
    assert.match(page.url(), /#pr-1555$/);
    await page.reload();
    await expect(page.locator('#stamp')).toContainText('#1555');
    await page.locator('#links button').first().tap();
    await expect(page.locator('#title')).toContainText('Native rewrite');
    await page.locator('#slider').press('Home');
    await expect(page.locator('#prev')).toBeDisabled();
    await page.locator('#next').click();
    await expect(page.locator('#stamp')).toContainText('#2 ');
    await page.locator('#slider').press('End');
    await expect(page.locator('#next')).toBeDisabled();
    await page.locator('#latest').click();
    const canvas = page.locator('#sky');
    const pixels = () => canvas.evaluate((el) => el.toDataURL());
    const original = await pixels();
    await page.locator('#plus').click();
    assert.ok((await pixels()) !== original);
    await page.locator('#fit').click();
    assert.ok((await pixels()) === original);
    const { violations } = await new AxeBuilder({ page }).analyze();
    assert.deepEqual(
      violations.map((v) => [v.id, v.nodes.map((n) => n.target)]),
      [],
    );
    await page.locator('#toggle').click();
    await expect(page.locator('#toggle')).toHaveAccessibleName('Pause replay');
    await expect(page.locator('#meter')).not.toHaveText('948 / 948');
  });
}
test('the public history is accessible without JavaScript', async (t) => {
  const page = await open(t, { javaScriptEnabled: false });
  await expect(page.locator('#fallback')).toBeVisible();
  await expect(page.locator('#atlas')).toBeHidden();
  await expect(page.locator('#fallback a')).toHaveCount(2);
});
