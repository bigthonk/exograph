// Do the shared steps mean what the README says, and can the pages that use them be read
// in both themes, at every width, with larger text and with the keyboard?
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, before, test } from 'node:test';
import { fileURLToPath } from 'node:url';

const require = createRequire(new URL('../../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const { default: AxeBuilder } = require('@axe-core/playwright');

const folder = fileURLToPath(new URL('../../', import.meta.url));
const read = path => readFileSync(join(folder, path), 'utf8');
const files = readdirSync(folder, { recursive: true }).map(file => file.replaceAll('\\', '/'));
const sheets = files.filter(file => file.endsWith('.css'));
const plain = css => css.replace(/\/\*.*?\*\//gs, '');

// The steps are the non-colour properties of the first block of style.css.
const steps = new Map([...plain(read('style.css')).match(/:root \{(.*?)\}/s)[1]
  .matchAll(/^\s*(--(?:text|space|width|measure|radius|rule|ring|mono)[\w-]*): (.*);$/gm)]
  .map(([, name, value]) => [name, value]));
/** The rows of the README's table under a heading, as arrays of cells. */
const rows = heading => {
  const [, section] = read('design/README.md').split(`\n## ${heading}\n`);
  return section.split('\n## ')[0].split('\n').filter(line => line.startsWith('| `'))
    .map(line => line.split('|').slice(1, -1).map(cell => cell.trim()));
};
const code = cell => [...cell.matchAll(/`([^`]*)`/g)].map(([, text]) => text);

test('the README gives the value of every step', () => {
  const told = [...rows('Type'), ...rows('Space, widths and edges')]
    .map(([name, value]) => [code(name)[0], code(value)[0]]);
  const { '--mono': mono, ...rest } = Object.fromEntries(steps);
  assert.match(mono, /monospace$/);
  assert.ok(Object.keys(rest).length > 20);
  assert.deepEqual(Object.fromEntries(told), rest);
});

test('text can be read on its ground, for each pair of colours in the README', () => {
  const [light, dark] = [...plain(read('style.css')).matchAll(/:root \{(.*?)\}/gs)].map(([, block]) =>
    Object.fromEntries([...block.matchAll(/(--[\w-]+): (#[0-9a-f]{6});/g)].map(([, name, value]) => [name, value])));
  const brightness = hex => [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16) / 255)
    .map(part => (part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4))
    .reduce((sum, part, i) => sum + part * [0.2126, 0.7152, 0.0722][i], 0);
  const pairs = read('design/README.md').split('\n## Colours\n')[1].split('\n## ')[0].split('\n')
    .filter(line => line.startsWith('| ') && line.includes('`--'))
    .flatMap(line => {
      const [, , ground, texts] = line.split('|');
      return code(texts).map(text => [code(ground)[0], text]);
    });
  assert.ok(pairs.length >= 10);
  for (const colours of [light, { ...light, ...dark }]) {
    for (const pair of pairs) {
      const [low, high] = pair.map(name => brightness(colours[name])).sort((x, y) => x - y);
      assert.ok((high + 0.05) / (low + 0.05) >= 4.5, pair.join(' '));
    }
  }
});

test('the shared rules and the specimen use every step', () => {
  const css = ['style.css', 'design/tests/specimen.css'].map(sheet => plain(read(sheet))).join('');
  assert.deepEqual([...steps.keys()].filter(name => !css.includes(`var(${name})`)), []);
});

test('the README names the steps that each page uses', () => {
  const list = rows('Who uses what');
  assert.ok(list.length >= 2);
  for (const [file, names] of list) {
    const used = new Set([...plain(read(code(file)[0])).matchAll(/var\((--[\w-]+)/g)].map(([, name]) => name));
    assert.deepEqual([...used].filter(name => steps.has(name)).sort(), code(names).sort(), file);
  }
});

test('every property a style sheet uses exists, and a page gives each step its value as a fallback', () => {
  // A fallback may hold brackets of its own, as clamp() does: read to the one that closes var().
  const uses = css => [...css.matchAll(/var\((--[\w-]+)/g)].map(({ 0: start, 1: name, index }) => {
    const from = index + start.length;
    let end = from;
    for (let open = 1; open; end++) {
      assert.ok(end < css.length, `${start} is not closed`);
      open += css[end] === '(' ? 1 : css[end] === ')' ? -1 : 0;
    }
    const rest = css.slice(from, end - 1);
    return [css.slice(index, end), name, rest.includes(',') ? rest.replace(/^\s*,/, '').trim() : undefined];
  });
  assert.deepEqual(uses('a: var(--b, clamp(1rem, calc(2vw + 1px), 3rem)) var(--c)').map(([, ...use]) => use),
    [['--b', 'clamp(1rem, calc(2vw + 1px), 3rem)'], ['--c', undefined]]);
  const own = css => new Set([...css.matchAll(/(--[\w-]+):/g)].map(([, name]) => name));
  const shared = own(plain(read('style.css')));
  for (const sheet of sheets) {
    const css = plain(read(sheet));
    const local = own(css);
    for (const [use, name, fallback] of uses(css)) {
      assert.ok(shared.has(name) || local.has(name) || fallback !== undefined, `${sheet}: ${use}`);
      if (!steps.has(name)) continue;
      const together = ['style.css', 'design/tests/specimen.css'].includes(sheet);
      if (!together || fallback !== undefined) assert.equal(fallback, steps.get(name), `${sheet}: ${use}`);
    }
  }
});

test('the style sheets load nothing, and the specimen has the policy of the homepage', () => {
  for (const sheet of sheets) assert.doesNotMatch(plain(read(sheet)), /@import|@font-face|url\(/, sheet);
  const specimen = read('design/tests/specimen.html');
  const policy = html => html.match(/http-equiv="Content-Security-Policy" content="([^"]*)"/)[1];
  assert.equal(policy(specimen), policy(read('index.html')));
  assert.doesNotMatch(specimen, /<style|\sstyle=|\son\w+=|<script(?![^>]*\ssrc=)/);
});

test('this folder holds only what publishing leaves out', () => {
  // scripts/pages/pages.py (#545) leaves out READMEs and folders named tests.
  const here = files.filter(file => file.startsWith('design/') && /\.\w+$/.test(file));
  assert.ok(here.includes('design/tests/specimen.html'));
  assert.deepEqual(here.filter(file => file !== 'design/README.md' && !file.startsWith('design/tests/')), []);
});

const root = join(folder, '..');
const publisher = existsSync(join(root, 'scripts/pages/pages.py'));
test('the export of the site has nothing of this folder', { skip: !publisher && 'scripts/pages/pages.py is not here yet' }, t => {
  const out = mkdtempSync(join(tmpdir(), 'exograph-export-'));
  t.after(() => rmSync(out, { recursive: true }));
  const { status, stderr } = spawnSync('python3', ['scripts/pages/pages.py', 'export', 'HEAD', out], { cwd: root, encoding: 'utf8' });
  assert.equal(status, 0, stderr);
  assert.ok(existsSync(join(out, 'style.css')));
  assert.ok(!existsSync(join(out, 'design')));
});

const site = 'https://example.test/project/';
const specimen = 'design/tests/specimen.html';
const pages = [specimen, 'agents/index.html', 'engineering/index.html'];
const themes = ['light', 'dark'];

let browser;
before(async () => { browser = await chromium.launch(); });
after(() => browser.close());

/** A page of site/, served under a project prefix. Any other request or error fails the test. */
async function open(t, path, options = {}, prepare = () => {}) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, offline: true, reducedMotion: 'reduce', ...options });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('console', m => m.type() === 'error' && errors.push(m.text()));
  page.setDefaultTimeout(10_000);
  await page.route('**/*', route => {
    const url = route.request().url().split('#')[0];
    // Pages excludes the specimen. Load its shared assets from the export under test.
    const asset = url.slice(site.length);
    const root = asset.startsWith('design/tests/') ? folder : process.env.SITE_DIR ?? folder;
    const file = join(root, asset);
    if (url.startsWith(site) && existsSync(file)) return route.fulfill({ path: file });
    errors.push('No file for ' + url);
    return route.abort();
  });
  t.after(async () => {
    await context.close();
    assert.deepEqual(errors, []);
  });
  await prepare(page);
  await page.goto(site + path);
  return page;
}

// Text that cannot be read whole: hidden, past the sides of the screen or of its block, or cut
// off by a box that does not show what overflows. The style sheet clips the body, so the page's
// scroll width alone would not show it.
const spills = (page, within = 'body') => page.evaluate(within => {
  const out = [];
  const walker = document.createTreeWalker(document.querySelector(within), NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const element = walker.currentNode.parentElement;
    if (!walker.currentNode.data.trim() || element.closest('.skip')) continue;
    const range = document.createRange();
    range.selectNodeContents(walker.currentNode);
    const block = element.closest('pre, td, th, .button, blockquote, li')?.getBoundingClientRect();
    const [left, right] = [Math.max(0, block?.left ?? 0), Math.min(innerWidth, block?.right ?? innerWidth)];
    const lines = [...range.getClientRects()].filter(r => r.width);
    let cut = !element.checkVisibility({ opacityProperty: true, visibilityProperty: true }) || !lines.length
      || lines.some(r => r.left < left - 1 || r.right > right + 1);
    for (let box = element; box !== document.body; box = box.parentElement) {
      const { overflowX, overflowY, clipPath } = getComputedStyle(box);
      // A box shows what is inside its borders.
      const { left: x, top: y } = box.getBoundingClientRect();
      const shown = { left: x + box.clientLeft, top: y + box.clientTop };
      shown.right = shown.left + box.clientWidth;
      shown.bottom = shown.top + box.clientHeight;
      if (overflowX !== 'visible') cut ||= lines.some(r => r.left < shown.left - 1 || r.right > shown.right + 1);
      if (overflowY !== 'visible') cut ||= lines.some(r => r.top < shown.top - 1 || r.bottom > shown.bottom + 1);
      // The homepage hides the head of its table of clients this way, for readers who listen.
      if (clipPath !== 'none' && !box.matches('.sun thead')) cut = true;
    }
    if (cut && !element.closest('.sun thead')) {
      out.push(`${element.tagName}: ${walker.currentNode.data.trim().slice(0, 40)}`);
    }
  }
  return out;
}, within);

// The element with the focus is on the screen, with a ring that stands out from its ground.
async function seesFocus(page) {
  const { name, width, contrast, inView, shown } = await page.evaluate(() => {
    const el = document.activeElement;
    const box = el.getBoundingClientRect();
    const [line] = el.getClientRects();
    const { outlineStyle, outlineWidth, outlineColor } = getComputedStyle(el);
    // The ring is drawn outside the element, on the first ground painted there.
    let around = el.parentElement;
    const ground = () => getComputedStyle(around).backgroundColor;
    while (around.parentElement && ground() === 'rgba(0, 0, 0, 0)') around = around.parentElement;
    const light = color => color.match(/[\d.]+/g).slice(0, 3).map(part => part / 255)
      .map(part => (part <= 0.04045 ? part / 12.92 : ((part + 0.055) / 1.055) ** 2.4))
      .reduce((sum, part, i) => sum + part * [0.2126, 0.7152, 0.0722][i], 0);
    const [low, high] = [light(outlineColor), light(ground())].sort((x, y) => x - y);
    return {
      name: `${el.className} ${el.textContent.trim().slice(0, 40)}`,
      // An opaque colour is rgb(); one that lets the ground through is rgba().
      width: outlineStyle === 'solid' && outlineColor.startsWith('rgb(') ? parseFloat(outlineWidth) : 0,
      contrast: (high + 0.05) / (low + 0.05),
      // What a reader could click is not hidden, cut away or under something else.
      shown: el.checkVisibility({ opacityProperty: true }) && el.contains(document.elementFromPoint(
        (line.left + line.right) / 2, (line.top + line.bottom) / 2)),
      inView: box.top >= 0 && box.left >= 0 && box.bottom <= innerHeight && box.right <= innerWidth,
    };
  });
  assert.ok(inView, `${name}: off the screen`);
  assert.ok(shown, `${name}: hidden`);
  assert.ok(width >= 3 && contrast >= 3, `${name}: ${width} px, ${contrast.toFixed(1)}:1`);
}

for (const path of pages) {
  for (const colorScheme of themes) {
    test(`${path} fits from narrow to wide, also with the text at 200%, in the ${colorScheme} theme`, async t => {
      const page = await open(t, path, { colorScheme });
      const size = () => page.evaluate(() => ['body', '.small, .lead'].map(name =>
        parseFloat(getComputedStyle(document.querySelector(name)).fontSize)));
      const normal = await size();
      // The reader's own text size, which is what the browser gives the root element.
      for (const text of ['100%', '200%']) {
        await page.evaluate(size => { document.documentElement.style.fontSize = size; }, text);
        assert.deepEqual(await size(), normal.map(px => px * parseInt(text) / 100));
        for (const width of [320, 390, 540, 768, 861, 1280, 1920]) {
          await page.setViewportSize({ width, height: 844 });
          assert.deepEqual(await spills(page), [], `at ${width}, text ${text}`);
        }
      }
      // Larger again, because the link is taller then than any fixed distance.
      await page.evaluate(() => { document.documentElement.style.fontSize = '300%'; });
      for (const width of [320, 1920]) {
        await page.setViewportSize({ width, height: 844 });
        const skip = await page.locator('.skip').boundingBox();
        assert.ok(skip.y + skip.height <= 0, `the skip link shows before it has the focus, at ${width}`);
      }
    });

    test(`${path} is accessible in the ${colorScheme} theme`, async t => {
      for (const width of [390, 1280]) {
        const page = await open(t, path, { colorScheme, viewport: { width, height: 844 } });
        const { violations } = await new AxeBuilder({ page }).analyze();
        assert.deepEqual(violations.map(v => [v.id, v.nodes.map(n => n.target.join(' '))]), []);
      }
    });

    test(`the keyboard focus can be seen on ${path} in the ${colorScheme} theme`, async t => {
      const page = await open(t, path, { colorScheme });
      const stops = await page.locator('a, button').count();
      assert.ok(stops > 5);
      for (let i = 0; i < stops; i++) {
        await page.keyboard.press('Tab');
        await seesFocus(page);
      }
    });
  }
}

test('each step has its size, line height, weight and tracking', async t => {
  const page = await open(t, specimen, { viewport: { width: 1280, height: 844 } });
  const resolved = value => {
    const px = part => parseFloat(part) * (part.endsWith('vw') ? 12.8 : 16);
    const [low, middle, high] = value.replace(/clamp\(|\)/g, '').split(', ').map(px);
    return high === undefined ? low : Math.min(Math.max(low, middle), high);
  };
  for (const [name, value, height, weight, tracking] of rows('Type')) {
    const step = code(name)[0].replace('--text-', '');
    const sample = step === 'code' ? page.locator('pre').first() : page.locator(`[data-step="${step}"]`);
    const style = await sample.evaluate(el => {
      const { fontSize, lineHeight, fontWeight, letterSpacing } = getComputedStyle(el);
      return [fontSize, lineHeight, fontWeight, letterSpacing === 'normal' ? '0' : letterSpacing].map(parseFloat);
    });
    const size = resolved(code(value)[0]);
    const wanted = [size, size * height, Number(weight), tracking === 'none' ? 0 : size * parseFloat(tracking)];
    style.forEach((found, i) => assert.ok(Math.abs(found - wanted[i]) < 0.05, `${step}: ${style}, not ${wanted}`));
  }
});

const copies = answer => page => page.addInitScript(answer => {
  window.copied = [];
  Object.defineProperty(navigator, 'clipboard', { value: {
    writeText: async text => {
      if (answer === 'refuse') throw new Error('refused');
      window.copied.push(text);
    },
  } });
}, answer);

// The specimen, and the page whose commands it stands for.
for (const path of [specimen, 'index.html']) {
  const commands = async (t, options, prepare) => {
    const page = await open(t, path, options, prepare);
    await page.locator('#install details').evaluateAll(all => all.forEach(el => { el.open = true; }));
    const blocks = page.locator('#install pre');
    assert.ok(await blocks.count() >= 3);
    assert.ok((await blocks.allInnerTexts()).includes('exograph init'));
    return { page, blocks: await blocks.all(), rows: page.locator('#install .copy') };
  };

  test(`${path}: commands have one size on a phone, in both themes and with the text at 200%`, async t => {
    for (const colorScheme of themes) {
      const { page } = await commands(t, { colorScheme });
      for (const [text, wanted] of [['100%', 15.04], ['200%', 30.08]]) {
        await page.evaluate(size => { document.documentElement.style.fontSize = size; }, text);
        const fonts = await page.locator('#install code').evaluateAll(all => all
          .filter(el => el.closest('pre, td') || el.textContent.startsWith('exograph init'))
          .map(el => [el.textContent, parseFloat(getComputedStyle(el).fontSize)]));
        assert.deepEqual(fonts.filter(([, px]) => Math.abs(px - wanted) > 0.05), [], `not ${wanted} px`);
        assert.deepEqual(await spills(page, '#install'), []);
      }
    }
  });

  test(`${path}: each command holds its Copy button`, async t => {
    const { page, blocks, rows } = await commands(t, {}, copies('accept'));
    assert.equal(await rows.count(), blocks.length);
    const texts = [];
    for (const [i, block] of blocks.entries()) {
      const row = rows.nth(i);
      const [above, below] = [await block.boundingBox(), await row.boundingBox()];
      assert.ok(Math.abs(above.y + above.height - below.y) < 1, 'a gap between the block and its row');
      assert.ok(Math.abs(above.x - below.x) < 1 && Math.abs(above.width - below.width) < 1, 'the row is as wide as its block');
      const ground = locator => locator.evaluate(el => getComputedStyle(el).backgroundColor);
      assert.equal(await ground(row), await ground(block));
      await row.getByRole('button').focus();
      for (const colorScheme of themes) {
        await page.emulateMedia({ colorScheme });
        await seesFocus(page);
      }
      await page.keyboard.press('Enter');
      await row.getByRole('status').filter({ hasText: /^Copied$/ }).waitFor();
      texts.push(await block.evaluate(el => el.textContent.trim()));
    }
    assert.deepEqual(await page.evaluate(() => window.copied), texts);
    assert.deepEqual(await spills(page, '#install'), []);
  });

  test(`${path}: a copy that fails says so, and the message can be read`, async t => {
    for (const [width, text] of [[320, '100%'], [320, '200%'], [1280, '100%']]) {
      const { page, rows } = await commands(t, { viewport: { width, height: 844 } }, copies('refuse'));
      await page.evaluate(size => { document.documentElement.style.fontSize = size; }, text);
      for (const row of await rows.all()) await row.getByRole('button').click();
      await rows.last().getByText('Select the text to copy it').waitFor();
      assert.deepEqual(await spills(page, '#install'), []);
      const { violations } = await new AxeBuilder({ page }).include('#install').analyze();
      assert.deepEqual(violations.map(v => v.id), []);
    }
  });

  test(`${path}: without JavaScript a command stands alone, with all its corners`, async t => {
    const { blocks, rows } = await commands(t, { javaScriptEnabled: false });
    assert.equal(await rows.count(), 0);
    for (const block of blocks) {
      assert.ok(await block.isVisible());
      assert.equal(await block.evaluate(el => getComputedStyle(el).borderRadius), '10px');
    }
  });
}
