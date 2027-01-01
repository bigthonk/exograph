// Can a visitor with a phone, a keyboard or a dark screen read the homepage, use the
// replay from the opening screen and find each section?
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { createRequire } from 'node:module';
import { after, before, test } from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';

const require = createRequire(new URL('../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');

const root = process.env.SITE_DIR ? pathToFileURL(process.env.SITE_DIR + '/') : new URL('../', import.meta.url);
const site = 'https://example.test/';
const phone = { width: 390, height: 844 };
const desktop = { width: 1280, height: 800 };
const openingScreens = [
  phone, desktop,
  { width: 360, height: 740 },
  { width: 1280, height: 720 },
  { width: 1366, height: 768 },
];
const evidence = 'atlas/index.html#pr-1555';

let browser;
before(async () => { browser = await chromium.launch(); });
after(() => browser.close());

// Serve site/ and nothing else. A request for anything more fails the test.
async function open(t, path, viewport, options = {}) {
  const context = await browser.newContext({ viewport, offline: true, reducedMotion: 'reduce', ...options });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.setDefaultTimeout(10_000);
  await page.route('**/*', route => {
    const { origin, pathname } = new URL(route.request().url());
    const file = new URL(pathname.slice(1) + (pathname.endsWith('/') ? 'index.html' : ''), root);
    if (origin + '/' === site && existsSync(file)) return route.fulfill({ path: fileURLToPath(file) });
    errors.push('No file for ' + route.request().url());
    return route.abort();
  });
  t.after(async () => {
    await context.close();
    assert.deepEqual(errors, []);
  });
  await page.goto(site + path);
  return page;
}

// What reaches past the sides of the screen. The style sheet clips the body, so the
// page's scroll width would not show it: measure the text and the boxes themselves.
// Drawings and the visually hidden table header are left out.
const spills = page => page.evaluate(() => {
  const out = [];
  const outside = r => r.width > 0 && r.height > 0 && (r.left < -0.5 || r.right > innerWidth + 0.5);
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const element = node.nodeType === Node.TEXT_NODE ? node.parentElement : node;
    if (element.closest('svg, .sun thead') || !element.checkVisibility()) continue;
    let rects = [element.getBoundingClientRect()];
    if (node !== element) {
      const range = document.createRange();
      range.selectNodeContents(node);
      rects = [...range.getClientRects()];
    }
    if (rects.some(outside)) out.push(`${element.tagName}: ${element.textContent.trim().slice(0, 40)}`);
  }
  return out;
});

const inside = (box, { width, height }) =>
  box && box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height;

for (const colorScheme of ['light', 'dark']) {
  for (const viewport of openingScreens) {
    test(`the opening screen offers each next step, ${viewport.width}×${viewport.height} ${colorScheme}`, async t => {
      const page = await open(t, '', viewport, { colorScheme });
      assert.equal((await page.locator('h1').innerText()).replace(/\s+/g, ' '), 'The model is one node.');
      assert.equal(await page.locator('#mission h2').innerText(), 'What can a team pass on?');
      // Leave room for extra lines when the system fonts are wider than the runner's.
      const bounds = { ...viewport, height: viewport.height - 60 };
      for (const target of ['a[href="atlas/index.html"]', '#watch', 'a[href="#install"]']) {
        const link = page.locator(`.intro ${target}`);
        assert.equal(await link.count(), 1, target);
        assert.ok(inside(await link.boundingBox(), bounds), `${target} must fit with 60 px to spare`);
      }
    });
  }

  for (const viewport of [phone, desktop]) {
    test(`axe finds nothing, ${viewport.width} ${colorScheme}`, async t => {
      const page = await open(t, '', viewport, { colorScheme });
      for (const summary of await page.locator('summary:visible').all()) await summary.click();
      const { violations } = await new AxeBuilder({ page }).analyze();
      assert.deepEqual(violations.map(v => [v.id, v.nodes.map(n => n.target.join(' '))]), []);
    });
  }
}

test('the navigation keeps whole links in shared rows at every width', async t => {
  const page = await open(t, '', phone);
  const links = page.locator('.top nav a');
  assert.deepEqual(await links.evaluateAll(all => all.map(a => a.getAttribute('href'))), [
    '#mission', 'atlas/index.html', 'engineering/index.html', 'start/index.html', '#install', 'https://github.com/bigthonk/exograph',
  ]);
  await page.getByRole('button', { name: 'Menu', exact: true }).click();
  // Every 20 px, and both sides of the style sheet's breakpoints.
  const widths = [599, 601, 641, 809, 811, 861, 901, ...Array.from({ length: 57 }, (_, i) => 320 + 20 * i)];
  for (const width of widths) {
    await page.setViewportSize({ width, height: 844 });
    const boxes = await links.evaluateAll(all => all.map(a => {
      const range = document.createRange();
      range.selectNodeContents(a);
      const { top, height, left, right } = a.getBoundingClientRect();
      return { top, height, left, right, lines: new Set([...range.getClientRects()].map(r => r.top)).size };
    }));
    const rows = Map.groupBy(boxes, box => box.top);
    for (const [, row] of rows) {
      assert.ok(row.length > 1, `a link is alone on its row at ${width}`);
      row.forEach((box, i) => assert.ok(!i || box.left >= row[i - 1].right, `links overlap at ${width}`));
    }
    assert.ok(rows.size <= (width <= 640 ? 2 : 1), `${rows.size} rows at ${width}`);
    assert.ok(boxes.every(box => box.lines === 1 && box.height >= 40), `a link is broken or small at ${width}`);
    const header = await page.locator('header').boundingBox();
    assert.ok(header.height <= 150, `the header is ${header.height} high at ${width}`);
  }
});

test('a header with two links keeps them beside the name at 390 px', async t => {
  const page = await open(t, '', phone);
  const links = page.locator('.top nav a');
  await links.evaluateAll(all => all.slice(2).forEach(a => a.remove()));
  const middles = await page.locator('.top a').evaluateAll(all => all.map(a => {
    const { top, bottom } = a.getBoundingClientRect();
    return (top + bottom) / 2;
  }));
  assert.equal(middles.length, 3);
  assert.ok(Math.max(...middles) - Math.min(...middles) < 3, `the header wraps: ${middles}`);
});

test('nothing reaches past the sides of the screen', async t => {
  // Every page shares the style sheet.
  const pages = ['', 'scenarios/', 'demo/', 'experience/', 'mission/', 'engineering/', 'agents/', 'atlas/', 'start/'];
  await Promise.all(pages.map(async path => {
    const page = await open(t, path, phone);
    await page.locator('details').evaluateAll(all => all.forEach(el => { el.open = true; }));
    for (const width of [320, 360, 390, 480, 540, 640, 768, 860, 861, 1024, 1280]) {
      await page.setViewportSize({ width, height: 844 });
      assert.deepEqual(await spills(page), [], `${path || 'index.html'} at ${width}`);
    }
  }));
});

test('the tables are readable without scrolling sideways', async t => {
  const page = await open(t, '', phone);
  await page.locator('#benchmarks summary').click();
  const comparison = page.locator('#benchmarks .scores');
  assert.equal(await comparison.locator('tbody tr').count(), 11);
  for (const width of [320, 390, 861, 1280]) {
    await page.setViewportSize({ width, height: 844 });
    assert.ok(await comparison.evaluate(el => el.scrollWidth <= el.clientWidth), `the comparison scrolls at ${width}`);
    for (const table of await page.locator('table').all()) {
      const cut = await table.locator('tbody th, tbody td').evaluateAll(cells =>
        cells.filter(c => c.scrollWidth > c.clientWidth || parseFloat(getComputedStyle(c).fontSize) < 14)
          .map(c => c.textContent));
      assert.deepEqual(cut, [], `cells at ${width}`);
    }
  }
});

test('each section opens at its heading, from its address and from its link', async t => {
  for (const viewport of [phone, desktop]) {
    const shown = async (page, id) => {
      const box = await page.locator(`#${id} h2`).boundingBox();
      assert.ok(inside(box, viewport), `#${id} at ${viewport.width}: ${JSON.stringify(box)}`);
    };
    for (const id of ['install', 'mission', 'limits']) {
      await shown(await open(t, '#' + id, viewport), id);
      const page = await open(t, '', viewport);
      const link = page.locator(`a[href="#${id}"]`).first();
      if (viewport === phone && await link.isHidden()) await page.locator('#menu-toggle').click();
      await link.click();
      assert.equal(new URL(page.url()).hash, '#' + id);
      await shown(page, id);
    }
  }
});

for (const viewport of [phone, desktop]) {
  for (const [label, id, selectors] of [
    ['Benchmarks', 'benchmarks', ['summary', 'table caption', 'tbody tr:first-child']],
    ['Data', 'data', ['h2', 'p']],
    ['Agent setup', 'agents', [
      'h3:text-is("Connect your assistant")', 'pre code:text-is("exograph init")', 'p.lead',
    ]],
  ]) {
    test(`footer and direct links show ${label} at ${viewport.width}px`, async t => {
      const shown = async page => {
        assert.equal(new URL(page.url()).hash, '#' + id);
        for (const selector of selectors) {
          const target = page.locator(`#${id} ${selector}`);
          await target.waitFor();
          assert.ok(inside(await target.boundingBox(), viewport), `#${id} ${selector} is off screen`);
        }
      };
      const page = await open(t, '', viewport);
      const link = page.locator('footer').getByRole('link', { name: label, exact: true });
      await link.click();
      await shown(page);
      if (id === 'benchmarks') {
        await page.locator('#benchmarks summary').click();
        assert.ok(await page.locator('#benchmarks table').isHidden());
        await link.click();
        await shown(page);
      }
      await shown(await open(t, '#' + id, viewport));
    });
  }
}

test('a keyboard reaches the navigation and the next steps, with the focus in sight', async t => {
  for (const [viewport, colorScheme] of [[phone, 'light'], [phone, 'dark'], [desktop, 'light'], [desktop, 'dark']]) {
    const page = await open(t, '', viewport, { colorScheme });
    const focused = () => page.evaluate(() => {
      const el = document.activeElement;
      const { x, y, width, height } = el.getBoundingClientRect();
      const { outlineStyle, outlineWidth, outlineColor } = getComputedStyle(el);
      // The ring is drawn outside the element, on the first ground that is painted there.
      const clear = 'rgba(0, 0, 0, 0)';
      let around = el.parentElement;
      while (around.parentElement && getComputedStyle(around).backgroundColor === clear) around = around.parentElement;
      // Their contrast, as WCAG measures it. The body paints a ground in both modes.
      const light = color => color.match(/[\d.]+/g).slice(0, 3)
        .map(part => part / 255)
        .map(part => (part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4))
        .reduce((sum, part, i) => sum + part * [0.2126, 0.7152, 0.0722][i], 0);
      const [low, high] = [light(outlineColor), light(getComputedStyle(around).backgroundColor)].sort((x, y) => x - y);
      return {
        href: el.getAttribute('href') ?? '#' + el.id, box: { x, y, width, height },
        ring: outlineStyle === 'solid' && parseFloat(outlineWidth) >= 3 && outlineColor !== clear &&
          (high + 0.05) / (low + 0.05) >= 3,
        main: el.closest('main') !== null,
      };
    });
    const order = ['#main', './', '#mission', 'atlas/index.html', 'engineering/index.html', 'start/index.html', '#install',
      'https://github.com/bigthonk/exograph', 'atlas/index.html', '#watch',
      '#install', '#toggle', '#slider'];
    if (viewport === phone) order.splice(2, 0, '#menu-toggle');
    for (const href of order) {
      await page.keyboard.press('Tab');
      const now = await focused();
      assert.equal(now.href, href);
      if (href === '#menu-toggle') await page.keyboard.press('Enter');
      assert.ok(now.ring, `${href} has no visible focus ring, ${colorScheme}`);
      assert.ok(inside(now.box, viewport), `${href} has the focus out of sight`);
    }

    await page.goto(site);
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');
    await page.keyboard.press('Tab');
    assert.ok((await focused()).main, 'the skip link passes the navigation');

    const notes = page.locator('details#benchmarks');
    await notes.locator('summary').focus();
    await page.keyboard.press('Enter');
    await notes.getByText(/6bc1419/).waitFor();
  }
});

test('without JavaScript the page still fits and every step is there', async t => {
  const page = await open(t, '', phone, { javaScriptEnabled: false });
  assert.deepEqual(await spills(page), []);
  assert.ok(await page.locator(`footer a[href="${evidence}"]`).isVisible());
  await page.locator('footer a[href="#benchmarks"]').click();
  const summary = page.locator('#benchmarks summary');
  assert.ok(inside(await summary.boundingBox(), phone));
  await summary.click();
  await page.getByText(/6bc1419/).waitFor();
});

test('the homepage leads to each page beside it', async t => {
  for (const [folder, section] of [
    ['mission', '#mission'],
    ['agents', 'section[aria-labelledby="agent-title"]'],
    ['engineering', '.why'],
    ['atlas', '.intro'],
    ['start', '#install .lead'],
  ]) {
    for (const from of [section, 'footer']) {
      const page = await open(t, '', phone);
      await page.locator(`${from} a[href="${folder}/index.html"]`).click();
      await page.waitForURL(site + folder + '/index.html');
      await page.locator('h1:visible').waitFor();
    }
  }
});

test('Explore Atlas opens Atlas and the standalone replay stays unlisted', async t => {
  const page = await open(t, '', phone);
  assert.equal(await page.getByRole('link', { name: 'Explore Atlas', exact: true }).getAttribute('href'), 'atlas/index.html');
  assert.equal(await page.locator('a[href*="demo"], a[href*="experience/"]').count(), 0);
});
