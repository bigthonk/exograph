// Does "real output" show the output, however a visitor gets there? Can the steps for
// reading the installer be read?
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { after, before, test } from 'node:test';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');
const home = process.env.SITE_URL ?? new URL('../index.html', import.meta.url).href;

let browser;
before(async () => { browser = await chromium.launch(); });
after(() => browser.close());

async function visit(t, url, options = {}) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 800 }, ...options });
  t.after(() => context.close());
  const page = await context.newPage();
  page.setDefaultTimeout(10_000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  t.after(() => assert.deepEqual(errors, []));
  await page.goto(url);
  return page;
}

const lines = page => page.locator('#markdown pre');
const heading = page => page.locator('#markdown summary');
const realOutput = page => page.getByRole('link', { name: 'real output' });

test('"real output" shows the Markdown, and again after closing it', async t => {
  const page = await visit(t, home);
  await expect(lines(page)).toBeHidden();
  await realOutput(page).click();
  await expect(lines(page)).toBeVisible();
  await expect(heading(page)).toBeInViewport();
  assert.equal(page.url(), home + '#markdown');
  await heading(page).click();
  await expect(lines(page)).toBeHidden();
  await realOutput(page).click();
  await expect(lines(page)).toBeVisible();
});

test('the keyboard opens the Markdown and can close it', async t => {
  const page = await visit(t, home);
  const focused = () => realOutput(page).evaluate(link => link === document.activeElement);
  for (let stops = 0; stops < 40 && !await focused(); stops++) await page.keyboard.press('Tab');
  await expect(realOutput(page)).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(lines(page)).toBeVisible();
  // The next stop after the link is the heading of the lines.
  await page.keyboard.press('Tab');
  await expect(heading(page)).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(lines(page)).toBeHidden();
  await page.keyboard.press('Space');
  await expect(lines(page)).toBeVisible();
});

for (const width of [390, 1280]) {
  test(`a link to #markdown shows it in a fresh tab at ${width}px`, async t => {
    const page = await visit(t, home + '#markdown', { viewport: { width, height: 844 } });
    await expect(lines(page)).toBeVisible();
    await expect(lines(page)).toBeInViewport();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  });
}

test('going back to #markdown shows it again', async t => {
  const page = await visit(t, home + '#markdown');
  await page.getByRole('link', { name: 'Install Exograph' }).click();
  await heading(page).evaluate(summary => { summary.parentElement.open = false; });
  await page.goBack();
  await expect(lines(page)).toBeVisible();
});

test('without JavaScript the link leads to the heading, which opens the lines', async t => {
  for (const fragment of ['', '#markdown']) {
    const page = await visit(t, home + fragment, { javaScriptEnabled: false });
    if (!fragment) await realOutput(page).click();
    await expect(heading(page)).toBeInViewport();
    await heading(page).click();
    await expect(lines(page)).toBeVisible();
  }
});

test('server users are sent to how hosted mode works', async t => {
  const page = await visit(t, home);
  const server = page.locator('#data li').filter({ hasText: 'On a server you run' });
  await expect(server.getByRole('link')).toHaveAttribute('href',
    'https://github.com/bigthonk/exograph/blob/main/docs/CONTRACT.md#74-credentials-and-transports');
});

for (const colorScheme of ['light', 'dark']) {
  test(`the steps for reading the installer are legible on a phone in ${colorScheme} mode`, async t => {
    const page = await visit(t, home, { viewport: { width: 390, height: 844 }, colorScheme });
    await page.getByText('Read the script before you run it').click();
    await expect(page.getByText('sh install.sh', { exact: true }).last()).toBeVisible();
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const { violations } = await new AxeBuilder({ page }).include('#install').include('#data').analyze();
    assert.deepEqual(violations.map(v => [v.id, v.nodes.map(n => n.target)]), []);
  });
}
