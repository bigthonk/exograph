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
const favicon = new URL('favicon.svg', home);
const assets = new Set([
  'index.html', 'demo.css', 'demo.js', 'replay.js',
  '../index.html', '../style.css', '../favicon.svg', '../copy.js', '../history.js', '../memory.js', '../motion.css', '../launch-hero/atlas.svg',
].map(file => new URL(file, demo).href));

// Only print known site assets, never absolute file URLs or arbitrary sources.
function source(url) {
  if (!url) return '(none)';
  return assets.has(url) ? url.slice(new URL('.', home).href.length) : '(unexpected)';
}

async function identity(page) {
  const mark = page.locator('header img');
  assert.ok(await mark.isVisible());
  // The link click can return while the fixed-size header box is still empty.
  const { status, src, currentSrc, complete, width, height } = await mark.evaluate(async img => {
    let timer;
    const status = await Promise.race([
      img.decode().then(() => 'decoded', () => 'failed'),
      new Promise(resolve => { timer = setTimeout(() => resolve('timed out'), 3000); }),
    ]);
    clearTimeout(timer);
    return {
      status, src: img.src, currentSrc: img.currentSrc, complete: img.complete,
      width: img.naturalWidth, height: img.naturalHeight,
    };
  });
  assert.ok(status === 'decoded' && currentSrc === favicon.href && complete && width > 0 && height > 0,
    `${source(page.url())} header image ${status}, expected favicon.svg, src=${source(src)} ` +
    `currentSrc=${source(currentSrc)} complete=${complete} size=${width}x${height}`);
  return page.evaluate(() => ({
    mark: document.querySelector('header img').src,
    header: getComputedStyle(document.querySelector('header')).backgroundColor,
    background: getComputedStyle(document.body).backgroundColor,
    action: getComputedStyle(document.querySelector('main .button')).backgroundColor,
    font: getComputedStyle(document.querySelector('header .name')).fontFamily,
    weight: getComputedStyle(document.querySelector('header .name')).fontWeight,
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
    if (process.env.DEMO_DELAY_MARK === '1') await clickWithPendingMark(page, homeLink);
    else await homeLink.click();
    assert.equal(page.url(), home.href);
    const landing = await identity(page);
    for (const key of ['mark', 'background', 'font', 'weight']) assert.equal(brand[key], landing[key], key);
    assert.equal(landing.header, 'rgb(8, 9, 10)');
    assert.equal(landing.action, 'rgb(255, 255, 255)');
    const homeScan = await new AxeBuilder({ page }).analyze();
    assert.deepEqual(homeScan.violations.map(v => [v.id, v.nodes.map(n => n.target)]), []);
    const argument = page.locator('#mission');
    await expect(argument.getByRole('heading')).toContainText('What can a team pass on?');
    await expect(argument).toContainText('what changed our minds');
    await expect(page.locator('#file')).toBeHidden();
    await page.locator('a[href="#markdown"]').press('Enter');
    await expect(page.locator('#markdown pre')).toBeVisible();
    await expect(page.locator('#markdown pre')).toContainText('The launch is Friday');
    await expect(page.getByRole('link', { name: 'Try it in your browser' })).toHaveCount(0);
    await page.locator('.intro a[href="#install"]').click();
    assert.equal(page.url(), home.href + '#install');
    await page.goto(demo.href);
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

async function clickWithPendingMark(page, homeLink) {
  const gate = Promise.withResolvers();
  // The document icon and the header can request the same URL.
  await page.route(favicon.href, async route => {
    await gate.promise;
    await route.continue();
  });
  await homeLink.click();
  const mark = page.locator('header img');
  assert.ok(await mark.isVisible());
  assert.deepEqual(await mark.evaluate(img => [img.complete, img.naturalWidth]), [false, 0]);
  // Release the actual file only once the check starts decoding it.
  await page.exposeFunction('releaseMark', gate.resolve);
  await mark.evaluate(img => {
    const decode = img.decode.bind(img);
    img.decode = () => {
      window.releaseMark();
      return decode();
    };
  });
}

test('the visible homepage mark can still be loading', { timeout: 10_000 }, async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ offline: true, viewport: { width: 375, height: 812 } });
  await page.goto(demo.href);
  await clickWithPendingMark(page, page.getByRole('link', { name: 'Exograph', exact: true }));
  assert.equal(page.url(), home.href);
  assert.equal((await identity(page)).mark, favicon.href);
});

test('a failed header request and a decoded substitute both fail the handoff', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ offline: true });
  await page.goto(demo.href);
  await page.route(favicon.href, route => route.abort());
  await page.getByRole('link', { name: 'Exograph', exact: true }).click();
  assert.equal(page.url(), home.href);
  await assert.rejects(identity(page), /failed.*currentSrc=favicon\.svg complete=true size=0x0/);
  await page.locator('header img').evaluate(img => { img.src = 'launch-hero/atlas.svg'; });
  await assert.rejects(identity(page), /decoded.*currentSrc=launch-hero\/atlas\.svg complete=true size=[1-9]/);
});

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

test('text grows with the browser default font size setting (issue 1552)', { timeout: 45_000 }, async t => {
  const viewports = [
    { width: 1280, height: 800, expectedH1: 60 },
    { width: 860, height: 800, expectedH1: 52 },
    { width: 600, height: 800, expectedH1: 44 },
    { width: 390, height: 844, expectedH1: 34 },
  ];
  const measure = async (defaultFontSize) => {
    const browser = await chromium.launch({
      args: defaultFontSize ? [`--blink-settings=defaultFontSize=${defaultFontSize}`] : [],
    });
    try {
      const results = [];
      for (const viewport of viewports) {
        const context = await browser.newContext({ offline: true, viewport });
        const page = await context.newPage();
        await page.goto(demo.href);
        await page.getByText('Inspect evidence').click();
        const metrics = await page.evaluate(() => {
          const px = (sel) => Number.parseFloat(getComputedStyle(document.querySelector(sel)).fontSize);
          return {
            root: px('html'),
            heading: px('h1'),
            switchButton: px('.switch button'),
            label: px('.label'),
            reason: px('.reason'),
            memoryHeading: px('.memory h2'),
            evidence: px('#evidence'),
            footer: px('footer'),
            overflows: document.documentElement.scrollWidth > innerWidth,
          };
        });
        const { violations } = await new AxeBuilder({ page }).analyze();
        results.push({ viewport, metrics, violations: violations.map(v => v.id) });
        await context.close();
      }
      return results;
    } finally {
      await browser.close();
    }
  };
  const base = await measure(0);
  for (const { viewport, metrics } of base) {
    assert.equal(metrics.heading, viewport.expectedH1, `16px h1 at ${viewport.width}px`);
  }
  for (const [fontSize, minFactor] of [[20, 1.2], [24, 1.45]]) {
    const scaled = await measure(fontSize);
    for (const [index, { viewport, metrics, violations }] of scaled.entries()) {
      const expectedBase = base[index].metrics;
      assert.equal(metrics.root, fontSize);
      assert.equal(metrics.overflows, false, `no overflow at ${viewport.width}x${viewport.height} (${fontSize}px)`);
      assert.deepEqual(violations, [], `axe clean at ${viewport.width}x${viewport.height} (${fontSize}px)`);
      for (const key of ['heading', 'switchButton', 'label', 'reason', 'memoryHeading', 'evidence', 'footer']) {
        assert.ok(
          metrics[key] >= expectedBase[key] * minFactor,
          `${key} at ${viewport.width}px should scale with ${fontSize}px root (got ${metrics[key]}, base ${expectedBase[key]})`,
        );
      }
    }
  }
});
