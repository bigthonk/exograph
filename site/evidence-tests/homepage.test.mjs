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
const realOutput = page => page.getByRole('link', { name: 'Markdown example' });

test('The footer shows the Markdown, and again after closing it', async t => {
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
  await realOutput(page).focus();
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
  await page.getByRole('contentinfo').getByRole('link', { name: 'Install', exact: true }).click();
  await heading(page).evaluate(summary => { summary.parentElement.open = false; });
  await page.goBack();
  await expect(lines(page)).toBeVisible();
});

for (const viewport of [{ width: 1280, height: 800 }, { width: 390, height: 844 }]) {
  for (const reducedMotion of ['no-preference', 'reduce']) {
    test(`the footer shows the benchmark table and Back reopens it at ${viewport.width}px (${reducedMotion})`, async t => {
      const page = await visit(t, home, { viewport, reducedMotion });
      const details = page.locator('#benchmarks');
      const caption = details.locator('caption');
      try {
        await page.getByRole('link', { name: 'Benchmarks' }).click();
        await expect(caption).toBeInViewport({ ratio: 1 });
        await page.getByRole('contentinfo').getByRole('link', { name: 'Install', exact: true }).click();
        await details.evaluate(el => { el.open = false; });
        await expect(caption).toBeHidden();
        // Listen before Back to catch instant scrolling too. Only an unchanged
        // position can count as settled without a scrollend.
        await page.evaluate(() => {
          window.backScroll = { start: scrollY, end: null };
          document.addEventListener('scrollend', () => { window.backScroll.end = scrollY; });
        });
        await page.goBack();
        assert.equal(new URL(page.url()).hash, '#benchmarks');
        await expect(caption).toBeVisible();
        // A smooth scroll can pass through the caption on its way elsewhere.
        await page.waitForFunction(() => (window.backScroll.end ?? window.backScroll.start) === scrollY &&
          Math.abs(document.querySelector('#benchmarks').getBoundingClientRect().top) < 1);
        await expect(caption).toBeInViewport({ ratio: 1 });

        // One page down from the Install link would leave the caption below us.
        await page.keyboard.press('PageDown');
        await page.waitForFunction(() => window.backScroll.end === scrollY &&
          document.querySelector('#benchmarks caption').getBoundingClientRect().bottom < 0);
        await page.keyboard.press('End');
        await expect(page.getByRole('link', { name: 'Benchmarks' })).toBeInViewport({ ratio: 1 });
      } catch (error) {
        t.diagnostic(JSON.stringify(await page.evaluate(() => {
          const el = document.querySelector('#benchmarks');
          return {
            hash: location.hash, scrollY, innerWidth, innerHeight, open: el?.open,
            backScroll: window.backScroll ?? null,
            details: el?.getBoundingClientRect() ?? null,
            caption: el?.querySelector('caption')?.getBoundingClientRect() ?? null,
          };
        }).catch(() => null)));
        throw error;
      }
    });
  }
}

test('opening the comparison in a new tab leaves the original tab alone', async t => {
  const page = await visit(t, home + '#benchmarks', { reducedMotion: 'reduce' });
  await page.locator('#benchmarks summary').click();
  await expect(page.locator('#benchmarks caption')).toBeHidden();
  const [tab] = await Promise.all([
    page.context().waitForEvent('page', { timeout: 5000 }),
    page.getByRole('link', { name: 'Benchmarks' }).click({ modifiers: ['ControlOrMeta'] }),
  ]);
  await expect(tab.locator('#benchmarks caption')).toBeVisible();
  await expect(page.locator('#benchmarks caption')).toBeHidden();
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

test('storage explains local notes and what can reach the assistant’s provider', async t => {
  const page = await visit(t, home);
  await expect(page.locator('#data p')).toHaveText(
    'By default, Exograph saves your notes as Markdown files in ~/exograph on your computer. ' +
    'Your assistant can send text it retrieves from your notes to its provider.');
  await expect(page.locator('#file')).toBeHidden();
  await expect(page.locator('main')).not.toContainText('Five agents agree');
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
