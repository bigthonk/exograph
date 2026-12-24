// Can a visitor correct the launch date, then recover it with no transcript,
// distinguish the agent's guess and trace the correction back to Alice?
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { test } from 'node:test';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium, expect } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');
const demo = new URL('index.html', import.meta.url);
const home = new URL('../index.html', demo);
const assets = new Set([
  'index.html', 'demo.css', 'demo.js', 'replay.js',
  '../index.html', '../style.css', '../favicon.svg', '../copy.js',
].map(file => new URL(file, demo).href));

async function identity(page) {
  const mark = page.locator('header img');
  assert.ok(await mark.isVisible());
  assert.ok(await mark.evaluate(img => img.naturalWidth > 0));
  return page.evaluate(() => ({
    mark: document.querySelector('header img').src,
    header: getComputedStyle(document.querySelector('header')).backgroundColor,
    background: getComputedStyle(document.body).backgroundColor,
    action: getComputedStyle(document.querySelector('main .button')).backgroundColor,
    font: getComputedStyle(document.querySelector('h1')).fontFamily,
    weight: getComputedStyle(document.querySelector('h1')).fontWeight,
  }));
}

for (const [width, height, colorScheme] of [
  [375, 812, 'light'], [390, 844, 'dark'], [1280, 800, 'light'], [1280, 800, 'dark'],
]) {
  test(`offline handoff at ${width}px in ${colorScheme} mode`, { timeout: 60_000 }, async t => {
    const browser = await chromium.launch();
    t.after(() => browser.close());
    const context = await browser.newContext({ viewport: { width, height }, colorScheme, offline: true });
    const page = await context.newPage();
    page.setDefaultTimeout(3000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.on('request', r => {
      if (!assets.has(r.url())) errors.push(r.url());
    });
    await page.goto(demo.href);
    const homeLink = page.getByRole('link', { name: 'Exograph', exact: true });
    assert.ok(await homeLink.isVisible());
    const brand = await identity(page);
    await homeLink.click();
    assert.equal(page.url(), home.href);
    assert.deepEqual(brand, await identity(page));
    await homeLink.click();
    assert.equal(page.url(), home.href);
    const homeScan = await new AxeBuilder({ page }).analyze();
    assert.deepEqual(homeScan.violations.map(v => [v.id, v.nodes.map(n => n.target)]), []);
    const example = page.locator('.example');
    for (const [person, text] of [
      ['You', 'final go-ahead'],
      ['Build agent', 'added the test result'],
      ['Release agent', 'haven’t approved'],
    ]) {
      const participant = example.getByRole('button', { name: person, exact: true });
      await participant.press('Enter');
      await expect(participant).toHaveAttribute('aria-pressed', 'true');
      await expect(example.locator('.voices > div:visible')).toHaveCount(1);
      await expect(example.locator('.voices > div:visible')).toContainText(text);
    }
    const tryDemo = page.getByRole('link', { name: 'Try it in your browser' });
    await expect(tryDemo).toHaveCount(3); // Hero, install section and footer.
    for (const link of await tryDemo.all()) {
      assert.equal(await link.evaluate(a => a.href), demo.href);
    }
    await tryDemo.first().click();
    assert.equal(page.url(), demo.href);
    const button = name => page.getByRole('button', { name });
    const answer = page.locator('#answer');
    const evidence = page.locator('#evidence');
    const checkLayout = async () => {
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const { violations } = await new AxeBuilder({ page }).analyze();
      assert.deepEqual(violations.map(v => v.id), []);
    };

    assert.match(await page.locator('body').innerText(), /simulated clients/i);
    assert.match(await answer.innerText(), /Thursday/);
    const initial = await page.locator('main').innerText();
    await checkLayout();
    await button(/move launch to friday/i).dblclick();
    assert.equal(await button('Scout').getAttribute('aria-pressed'), 'true');
    assert.match(await answer.innerText(), /Friday/);
    await checkLayout();
    await button(/switch reader/i).dblclick();
    assert.equal(page.url(), demo.href);
    assert.equal(await button('Relay').getAttribute('aria-pressed'), 'true');
    assert.match(await answer.innerText(), /Friday[\s\S]*Alice/);
    assert.match(await answer.innerText(), /unconfirmed/i);
    assert.match(await answer.innerText(), /accessibility review/);
    assert.match(await page.locator('body').innerText(), /no transcript/i);
    await checkLayout();
    await page.getByText('Inspect evidence').click();
    assert.ok(await evidence.isVisible());
    assert.match(await evidence.innerText(), /Thursday/);
    assert.match(await evidence.innerText(), /Friday/);
    assert.match(await evidence.innerText(), /agent:scout · inferred/);
    assert.match(await evidence.innerText(), /Review checklist/);
    assert.match(await evidence.innerText(), /The accessibility review is still pending\./);
    assert.match(await evidence.innerText(), /No citation · planning update/);
    assert.match(await evidence.innerText(), /person:alice · stated · supersedes launch-1/);
    await checkLayout();
    await button(/before correction/i).click();
    assert.match(await answer.innerText(), /Thursday/);
    assert.doesNotMatch(await evidence.innerText(), /Friday/);
    assert.doesNotMatch(await evidence.innerText(), /planning update/);
    await button(/after correction/i).click();
    assert.match(await answer.innerText(), /Friday/);
    const install = page.getByRole('link', { name: /install exograph/i });
    assert.ok(await install.isVisible());
    assert.equal(await install.evaluate(link => link.href), home.href + '#install');
    await button('Scout').click();
    assert.ok(await install.isHidden());
    await button(/before correction/i).click();
    await button(/return to friday/i).focus();
    await page.keyboard.down('Enter');
    await page.keyboard.down('Enter');
    await page.keyboard.up('Enter');
    assert.match(await answer.innerText(), /Friday/);
    assert.equal(await button('Scout').getAttribute('aria-pressed'), 'true');
    await button('Relay').press('Enter');
    assert.match(await page.getByRole('status').innerText(), /Handoff complete/);

    await button(/reset/i).click();
    assert.equal(await page.locator('main').innerText(), initial);
    assert.equal(await button('Scout').getAttribute('aria-pressed'), 'true');
    assert.ok(await evidence.isHidden());
    assert.ok(await install.isHidden());

    // A fresh reader without the correction still sees Thursday.
    await button('Relay').press('Enter');
    assert.match(await answer.innerText(), /Thursday/);
    assert.doesNotMatch(await page.locator('#events').innerText(), /Friday/);
    await button(/move launch to friday/i).press('Enter');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'day');
    assert.match(await answer.innerText(), /Friday/);
    assert.ok(await install.isVisible());
    await install.click();
    assert.equal(page.url(), home.href + '#install');
    assert.ok(await page.locator('section#install').isVisible());
    await expect(page.locator('section#install h2')).toBeInViewport();
    assert.deepEqual(errors, []);
  });
}

test('the launch day stays legible as the viewport narrows', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ offline: true, viewport: { width: 640, height: 800 } });
  await page.goto(demo.href);
  const day = page.locator('#day');
  const size = () => day.evaluate(el => getComputedStyle(el).fontSize);
  const initial = await size();
  // At 200% browser zoom a 640px window has a 320 CSS pixel viewport.
  await page.setViewportSize({ width: 320, height: 400 });
  assert.equal(await size(), initial);
  assert.ok(await day.evaluate(el => el.scrollWidth <= el.clientWidth));
});

test('an incomplete copy shows recovery instructions', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ offline: true });
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  await page.route('**/replay.js', route => route.abort());
  await page.goto(demo.href);
  assert.ok(await page.locator('#fallback').isVisible());
  assert.ok(await page.locator('#story').isHidden());
  assert.ok(await page.locator('#reset').isHidden());
  assert.deepEqual(errors, []);
});
