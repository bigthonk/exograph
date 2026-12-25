// Exploring an indexed repository on the Atlas (issue 565): from its name to a symbol with
// no note anywhere, beside a full vault that does not mention it, and with a note that
// does; by keyboard; for two people who read different vaults; at a size that must not
// load at once; and what the page says when there is no code to show.

import { mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

import type { Locator, Page } from '@playwright/test';

import {
  type UiServer,
  removeRoot,
  startUis,
  sync,
  syncWithRepositories,
  tempRoot,
} from './support/exograph.ts';
import { KNOWN, TIDEPOOL, addRepository, manyFiles, updateReadme } from './support/tidepool.ts';
import { expect, expectAccessible, newContext, open, recordApi, test } from './support/test.ts';
import { CONFIG, writeFixtureRoot } from './support/vaults.ts';

const ALICE = 'person:alice';
const BOB = 'person:bob';

/** A root with no note in it, which `fill` adds to before it is indexed. */
function bareRoot(name: string, fill: (root: string) => void): string {
  const root = tempRoot(name);
  mkdirSync(join(root, 'vaults'), { recursive: true });
  writeFileSync(join(root, 'exograph.toml'), CONFIG);
  fill(root);
  syncWithRepositories(root);
  return root;
}

/** Runs `use` with the root served to `people`, and leaves nothing of it. */
async function serving(
  root: string,
  people: string[],
  use: (...servers: UiServer[]) => Promise<void>,
) {
  let servers: UiServer[] = [];
  try {
    servers = await startUis(root, people);
    await use(...servers);
  } finally {
    await Promise.all(servers.map((server) => server.stop()));
    removeRoot(root);
  }
}

const place = (params: Record<string, string>) =>
  `/atlas?${new URLSearchParams(params).toString()}`;
const SYMBOL = { repo: TIDEPOOL, path: KNOWN.path, symbol: KNOWN.symbol };

const list = (page: Page) => page.getByRole('list', { name: /^Repositories/ });
const level = (page: Page, name: string) => page.getByRole('list', { name, exact: true });
const heading = (page: Page, name: string) =>
  page.getByRole('heading', { level: 2, name, exact: true });
const linked = (page: Page) => page.getByRole('region', { name: 'Linked notes' });

async function expectDefinition(page: Page) {
  await expect(heading(page, KNOWN.symbol)).toBeVisible();
  await expect(level(page, `Symbols in ${KNOWN.path}`)).toBeVisible();
  const [first, last] = KNOWN.lines;
  await expect(page.getByText(`lines ${String(first)}–${String(last)}`)).toBeVisible();
  await expect(page.getByText(KNOWN.body)).toBeVisible();
}

/** `--map` in each theme: what the map, a subgraph and the code map are drawn on. */
const PAPER = { light: [255, 255, 255], dark: [16, 18, 22] };

/** How far, per channel, `paper` is from the colour that most of `area` has on the screen. */
async function offPaper(area: Locator, paper: number[]): Promise<number> {
  const shot = await area.screenshot();
  const most = await area.page().evaluate(
    async (bytes) => {
      const image = await createImageBitmap(
        new Blob([new Uint8Array(bytes)], { type: 'image/png' }),
      );
      const canvas = new OffscreenCanvas(image.width, image.height);
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('no 2D context');
      ctx.drawImage(image, 0, 0);
      const { data } = ctx.getImageData(0, 0, image.width, image.height);
      const seen = new Map<number, number>();
      for (let i = 0; i < data.length; i += 4) {
        const colour = ((data[i] ?? 0) << 16) | ((data[i + 1] ?? 0) << 8) | (data[i + 2] ?? 0);
        seen.set(colour, (seen.get(colour) ?? 0) + 1);
      }
      const [colour] = [...seen].sort((a, b) => b[1] - a[1])[0] ?? [0];
      return [colour >> 16, (colour >> 8) & 255, colour & 255];
    },
    [...shot],
  );
  return Math.max(...most.map((v, i) => Math.abs(v - (paper[i] ?? 0))));
}

/**
 * The texts of `area` below 4.5:1 as they are shown: with the opacity of what they are in,
 * against the backgrounds they are on. `under` is the colour below the area. Without it, a
 * text with no opaque background inside the area counts too: the map shows through.
 */
function unreadable(area: Locator, under: number[] | null = null): Promise<string[]> {
  return area.evaluate((box, base) => {
    const ctx = new OffscreenCanvas(1, 1).getContext('2d', { willReadFrequently: true });
    if (!ctx) throw new Error('no 2D context');
    const rgba = (colour: string) => {
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = colour;
      ctx.fillRect(0, 0, 1, 1);
      const [r = 0, g = 0, b = 0, a = 0] = ctx.getImageData(0, 0, 1, 1).data;
      return { rgb: [r, g, b], alpha: a / 255 };
    };
    type Layer = ReturnType<typeof rgba>;
    const over = (top: Layer, below: Layer): Layer => {
      const alpha = top.alpha + below.alpha * (1 - top.alpha);
      const mix = (v: number, i: number) =>
        (v * top.alpha + (below.rgb[i] ?? 0) * below.alpha * (1 - top.alpha)) / (alpha || 1);
      return { rgb: top.rgb.map(mix), alpha };
    };
    const luminance = (colour: number[]) => {
      const [r = 0, g = 0, b = 0] = colour.map((v) => {
        const c = v / 255;
        return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const out: string[] = [];
    let texts = 0;
    const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const text = walker.currentNode.textContent?.trim();
      const parent = walker.currentNode.parentElement;
      if (!text || !parent?.checkVisibility()) continue;
      texts += 1;
      const own = getComputedStyle(parent);
      const svg = parent instanceof SVGElement;
      // The text and what is behind it, each through the layers from the text to the area.
      let ink = rgba(svg ? own.fill : own.color);
      if (svg) ink.alpha *= Number(own.fillOpacity);
      let back = { rgb: [0, 0, 0], alpha: 0 };
      for (let el: Element | null = parent; el; el = el === box ? null : el.parentElement) {
        const style = getComputedStyle(el);
        const layer = rgba(style.backgroundColor);
        [ink, back] = [over(ink, layer), over(back, layer)];
        ink.alpha *= Number(style.opacity);
        back.alpha *= Number(style.opacity);
      }
      if (base)
        [ink, back] = [ink, back].map((l) => over(l, { rgb: base, alpha: 1 })) as [Layer, Layer];
      if (back.alpha < 1) {
        out.push(`${text}: nothing behind it`);
        continue;
      }
      const [hi = 0, lo = 0] = [ink, back].map((l) => luminance(l.rgb)).sort((a, b) => b - a);
      const ratio = (hi + 0.05) / (lo + 0.05);
      if (ratio < 4.5) out.push(`${text}: ${ratio.toFixed(2)}`);
    }
    return texts ? out : ['no text'];
  }, under);
}

async function findCode(page: Page, text: string) {
  const form = page.getByRole('search', { name: 'Find code' });
  await form.getByRole('searchbox').fill(text);
  await form.getByRole('searchbox').press('Enter');
  return form;
}

const write = (root: string, file: string, line: string) => {
  const at = join(root, 'vaults', file);
  mkdirSync(dirname(at), { recursive: true });
  writeFileSync(at, `---\ntitle: Pricing\ntype: note\n---\n# Pricing\n\n${line}\n`);
};

/**
 * Comes back to the window after a file was edited elsewhere, until the page shows
 * `what`: the server takes a few seconds to see the file, and the page then reads again.
 */
async function comesBackTo(page: Page, what: Locator) {
  await expect(async () => {
    await page.evaluate(() => window.dispatchEvent(new Event('focus')));
    await expect(what).toBeVisible({ timeout: 1500 });
  }).toPass({ timeout: 30_000 });
}

test('Search opens a code result at the matching line', async ({ page }) => {
  let commit = '';
  const root = bareRoot('search-code', (at) => {
    commit = addRepository(at);
    updateReadme(at, '# Tidepool\n\nA different shop.\n');
  });
  await serving(root, [ALICE], async (alice) => {
    await open(page, alice, `/search?q=made&scope=code&as_of=${commit}`);
    await page.getByRole('link', { name: /README\.md/ }).click();
    const reader = page.getByRole('complementary', { name: 'Code reader' });
    // Line 3 as it was at that commit, in no definition: the lines near it.
    await expect(reader.locator('pre')).toHaveText('1 # Tidepool 2 3 A made-up shop.');
    await expect(reader.locator('mark')).toHaveText('3 A made-up shop.');
  });
});

test('Search opens a code result at the definition it is in', async ({ page }) => {
  // A function from line 2 to line `last`, each line of its body unlike any other.
  const adds = (name: string, last: number) =>
    `// Totals.\npub fn ${name}() -> u32 {\n${Array.from({ length: last - 4 }, (_, i) => `    ${name} += ${String(i + 3)};\n`).join('')}    total\n}\n`;
  let commit = '';
  const root = bareRoot('search-definition', (at) => {
    commit = addRepository(at, {
      more: { 'src/long.rs': adds('long_total', 94), 'src/short.rs': adds('short_total', 37) },
    });
    write(
      at,
      'team/platform/pricing.md',
      `- [rule] Ten items earn the bulk price #stated (unsourced - pricing desk) code://${TIDEPOOL}/${KNOWN.path}#L16@${commit} (2026-12-01)`,
    );
  });
  await serving(root, [ALICE], async (alice) => {
    const reader = page.getByRole('complementary', { name: 'Code reader' });
    const code = reader.locator('pre');
    const hit = page.getByRole('list', { name: 'Search results' }).getByRole('link');

    // The body matched on line 17. The function starts a line above, where the note points.
    await open(page, alice, '/search?q=items+%3E%3D+10&mode=literal&scope=code');
    await hit.click();
    await expect(code).toHaveText(
      `16 pub fn bulk_discount(items: usize) -> Discount { 17 ${KNOWN.body} 18 Discount { percent } 19 }`,
    );
    await expect(reader.locator('mark')).toHaveText(`17 ${KNOWN.body}`);
    await expect(reader).toContainText('Lines 16–19, all of bulk_discount.');
    await expect(reader.getByRole('link', { name: /pricing/ })).toBeVisible();
    await expectAccessible(page, 'the code reader at a definition');
    await page.screenshot({ path: test.info().outputPath('definition.png') });

    // The match is in sight on a laptop and on a phone, however far down it is.
    for (const size of [
      { width: 1440, height: 900 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(size);
      for (const [text, line, says] of [
        ['fn long_total', 2, 'Lines 2–37, part of long_total (lines 2–94).'],
        ['long_total += 25;', 25, 'Lines 2–37, part of long_total (lines 2–94).'],
        ['long_total += 60;', 60, 'Lines 50–85, part of long_total (lines 2–94).'],
        ['long_total += 92;', 92, 'Lines 82–94, part of long_total (lines 2–94).'],
        ['short_total += 25;', 25, 'Lines 2–37, all of short_total.'],
        ['short_total += 35;', 35, 'Lines 25–37, part of short_total (lines 2–37).'],
      ] as const) {
        await open(page, alice, `/search?q=${encodeURIComponent(text)}&mode=literal&scope=code`);
        await hit.click();
        await expect(reader).toContainText(says);
        await expect(reader.locator('mark')).toContainText(`${String(line)} `);
        await expect(reader.locator('mark')).toBeInViewport({ ratio: 0.9 });
        await expect(reader).toBeFocused();
      }
    }
  });
});

test('Search brings the code into view past a full page of results', async ({ page }) => {
  const root = bareRoot('search-page', (at) => addRepository(at, { more: manyFiles(25) }));
  await serving(root, [ALICE], async (alice) => {
    await open(page, alice, '/search?q=part_&mode=literal&scope=code');
    const hits = page.getByRole('list', { name: 'Search results' }).getByRole('link');
    await expect(hits).toHaveCount(20);
    const first = hits.first();
    const reader = page.getByRole('complementary', { name: 'Code reader' });
    const code = reader.locator('pre');

    await first.click();
    await expect(code).toContainText('pub fn part_');
    await expect(code).toBeInViewport({ ratio: 1 });
    await expect(reader).toBeFocused();

    // Return to the same hit without closing the reader, this time on a phone.
    await page.setViewportSize({ width: 390, height: 844 });
    await first.focus();
    await expect(code).not.toBeInViewport();
    await first.press('Enter');
    await expect(code).toBeInViewport({ ratio: 1 });
    await expect(reader).toBeFocused();
    await reader.getByRole('button', { name: 'Close' }).press('Enter');
    await expect(first).toBeFocused();
    await expect(first).toBeInViewport();

    await page.getByRole('button', { name: 'More', exact: true }).click();
    await expect(hits).toHaveCount(25);
    const field = page.getByRole('textbox', { name: 'Search notes, code and history' });
    await field.press('Enter');
    await expect(code).toBeInViewport({ ratio: 1 });
    await expect(reader).toBeFocused();
    await reader.getByRole('button', { name: 'Close' }).click();
    await expect(field).toBeFocused();

    // A commit opens a diff taller than the window in the same reader.
    await open(page, alice, '/search?q=shop&scope=commits');
    await hits.getByText('Open the shop', { exact: true }).first().click();
    await expect(code).toContainText('part_0024');
    const top = await reader.evaluate(
      (pane) =>
        pane.getBoundingClientRect().top - (pane.closest('main')?.getBoundingClientRect().top ?? 0),
    );
    expect(top).toBeGreaterThanOrEqual(4);
    expect(top).toBeLessThanOrEqual(24);
  });
});

/** What Back to Search has to put back, and what the person sees of the element left from. */
async function placeOf(page: Page, left: Locator) {
  return {
    results: await page.getByRole('list', { name: 'Search results' }).getByRole('link').count(),
    // Which of the results: those of code all have one address.
    selected: await page
      .getByRole('list', { name: 'Search results' })
      .getByRole('link')
      .evaluateAll((links) =>
        links.flatMap((link, i) => (link.getAttribute('aria-current') === 'true' ? [i] : [])),
      ),
    scroll: await page.locator('#main').evaluate((main) => Math.round(main.scrollTop)),
    top: Math.round((await left.boundingBox())?.y ?? Number.NaN),
  };
}

for (const size of [
  { width: 1440, height: 900 },
  { width: 390, height: 844 },
]) {
  test(`Back returns to Search as it was left, ${String(size.width)} pixels wide`, async ({
    page,
  }) => {
    const cited = 'generated/part_0017.rs';
    const root = bareRoot('search-back', (at) => {
      const commit = addRepository(at, { more: manyFiles(25) });
      for (let i = 0; i < 30; i++) {
        const id = String(i).padStart(2, '0');
        write(
          at,
          `team/platform/tide-${id}.md`,
          `- [rule] The tide table has a row ${id} #stated (unsourced - harbour desk) (2026-12-01)`,
        );
      }
      write(
        at,
        'team/platform/parts.md',
        `- [rule] Part seventeen is kept #stated (unsourced - parts desk) code://${TIDEPOOL}/${cited}#L1@${commit} (2026-12-01)`,
      );
    });
    await page.setViewportSize(size);
    await serving(root, [ALICE], async (alice) => {
      const hits = page.getByRole('list', { name: 'Search results' }).getByRole('link');
      const more = page.getByRole('button', { name: 'More', exact: true });
      const inspector = page.getByRole('heading', { level: 1, name: 'Inspector' });
      const reader = page.getByRole('complementary', { name: 'Code reader' });

      // A note of the second page of results.
      await open(page, alice, '/search?q=tide+table&scope=notes');
      await expect(hits).toHaveCount(20);
      await more.click();
      await expect(hits).toHaveCount(30);
      const note = hits.nth(26);
      await note.scrollIntoViewIfNeeded();
      await note.hover();
      const noteLeft = await placeOf(page, note);
      expect(noteLeft.scroll).toBeGreaterThan(500);
      await note.click();
      await expect(inspector).toBeVisible();
      await page.goBack();
      await expect(note).toBeFocused();
      expect(await placeOf(page, note)).toEqual({ ...noteLeft, selected: [26] });
      // And from there on with the next, by keyboard.
      const next = await hits.nth(27).getAttribute('href');
      await page.keyboard.press('ArrowDown');
      await expect(hits.nth(27)).toHaveAttribute('aria-current', 'true');
      await page.keyboard.press('Enter');
      await expect(inspector).toBeVisible();
      const { pathname, search } = new URL(page.url());
      expect(pathname + search).toBe(next);

      // A code result, and from its reader a note that cites it, then the Atlas.
      await open(page, alice, '/search?q=part_&mode=literal&scope=code');
      await expect(hits).toHaveCount(20);
      await more.click();
      await expect(hits).toHaveCount(25);
      const code = hits.filter({ hasText: cited });
      await code.click();
      await expect(code).toHaveAttribute('aria-current', 'true');
      const citing = reader.getByRole('link', { name: /parts\.md/ });
      const atlas = reader.getByRole('link', { name: 'Show on the Atlas' });
      for (const [link, there] of [
        [citing, inspector],
        [atlas, page.getByRole('navigation', { name: 'Code path' })],
      ] as const) {
        await expect(citing).toBeVisible();
        await link.hover();
        const left = await placeOf(page, link);
        expect(left.scroll).toBeGreaterThan(500);
        await link.click();
        await expect(there).toBeVisible();
        await page.goBack();
        await expect(reader).toBeFocused();
        await expect(citing).toBeVisible();
        expect(await placeOf(page, link)).toEqual(left);
      }

      // The open result is in the address: a reload opens it again.
      await page.reload();
      await expect(reader).toBeFocused();
      await expect(reader.getByRole('heading', { name: cited })).toBeInViewport();
      await expect(reader.locator('pre')).toContainText('pub fn part_0017');
      await reader.getByRole('button', { name: 'Close' }).click();
      await expect(reader).toHaveCount(0);
      expect(new URL(page.url()).searchParams.has('file')).toBe(false);
      await expect(hits).toHaveCount(20);
    });
  });
}

test.describe('exploring a repository on the Atlas', () => {
  test('with no note at all, it is found by name and read down to a symbol', async ({ page }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await serving(bareRoot('zero', addRepository), [ALICE], async (alice) => {
      await open(page, alice);
      const entry = list(page).getByRole('button', { name: TIDEPOOL });
      await expect(entry).toBeVisible();
      await expect(page.getByText('No notes you can read yet.')).toBeVisible();
      await expectAccessible(page, 'the Atlas of a repository without notes');
      await page.screenshot({ path: test.info().outputPath('zero-anchor-overview.png') });

      await entry.click();
      await expect(heading(page, TIDEPOOL)).toBeFocused();
      await level(page, `In ${TIDEPOOL}`).getByRole('button', { name: /^src/ }).click();
      await level(page, 'In src')
        .getByRole('button', { name: /^pricing/ })
        .click();
      await level(page, 'In src/pricing')
        .getByRole('button', { name: /^rules/ })
        .click();
      await level(page, 'In src/pricing/rules')
        .getByRole('button', { name: /^discount\.rs/ })
        .click();
      await level(page, `Symbols in ${KNOWN.path}`)
        .getByRole('button', { name: new RegExp(`^${KNOWN.symbol}`) })
        .click();
      await expectDefinition(page);
      await expect(linked(page).getByText('No linked notes yet.')).toBeVisible();
      const references = page.getByRole('region', { name: 'References in the code' });
      await expect(references.getByRole('button', { name: 'place_order' }).first()).toBeVisible();
      await expectAccessible(page, 'a symbol on the Atlas');
      await page.screenshot({ path: test.info().outputPath('symbol-view.png') });

      // One step of Back for each choice, to the map it began on.
      for (const name of ['discount.rs', 'rules', 'pricing', 'src', TIDEPOOL]) {
        await page.goBack();
        await expect(heading(page, name)).toBeVisible();
      }
      await page.goBack();
      await expect(page.getByRole('navigation', { name: 'Code path' })).toBeHidden();
      await expect(page.getByTestId('atlas-canvas')).toBeVisible();
    });
  });

  test('by keyboard alone, down to the symbol and back up to the map', async ({ page }) => {
    await serving(bareRoot('keys', addRepository), [ALICE], async (alice) => {
      await open(page, alice);
      const entry = list(page).getByRole('button', { name: TIDEPOOL });
      await expect(entry).toBeVisible();
      const search = page.getByRole('search', { name: 'Find code' });
      await search.getByRole('searchbox').focus();
      await page.keyboard.press('Tab');
      await page.keyboard.press('Tab');
      await expect(entry).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(heading(page, TIDEPOOL)).toBeFocused();
      const steps: Array<[string, RegExp]> = [
        [`In ${TIDEPOOL}`, /^src/],
        ['In src', /^pricing/],
        ['In src/pricing', /^rules/],
        ['In src/pricing/rules', /^discount\.rs/],
        [`Symbols in ${KNOWN.path}`, new RegExp(`^${KNOWN.symbol}`)],
      ];
      for (const [name, target] of steps) {
        const tile = level(page, name).getByRole('button', { name: target });
        await expect(tile).toBeVisible();
        await page.keyboard.press('Tab');
        for (let i = 0; i < 10; i++) {
          if (await tile.evaluate((el) => el === document.activeElement)) break;
          await page.keyboard.press('ArrowRight');
        }
        await expect(tile).toBeFocused();
        await page.keyboard.press('Enter');
      }
      await expectDefinition(page);
      for (const [name, target] of steps.reverse()) {
        await page.keyboard.press('Escape');
        // The symbol's tile had the focus already: wait until its details are gone as well,
        // so the next Escape is not pressed on the level this one left.
        await expect(heading(page, KNOWN.symbol)).toHaveCount(0);
        await expect(level(page, name).getByRole('button', { name: target })).toBeFocused();
      }
      await page.keyboard.press('Escape');
      await expect(entry).toBeFocused();
      expect(new URL(page.url()).search).toBe('');
    });
  });

  test('in a narrow window, a symbol brings its details into view each time it is chosen', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await serving(bareRoot('narrow', addRepository), [ALICE], async (alice) => {
      await open(page, alice, place(SYMBOL));
      const tile = level(page, `Symbols in ${KNOWN.path}`).getByRole('button', {
        name: new RegExp(`^${KNOWN.symbol}`),
      });
      const details = page.getByRole('heading', { level: 3, name: KNOWN.symbol, exact: true });
      await expect(details).toBeVisible();
      await page.getByRole('button', { name: 'discount.rs', exact: true }).click();
      for (let i = 0; i < 2; i++) {
        await tile.click();
        await expect(details).toBeFocused();
        await expect(details).toBeInViewport();
        await page.keyboard.press('Escape');
        await expect(tile).toBeFocused();
      }
      await expectAccessible(page, 'code in a narrow window');
    });
  });

  test.describe('on a phone', () => {
    test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

    test('swipes pan the full screen map and scroll past the inline map to files and notes', async ({
      page,
    }) => {
      const root = bareRoot('swipe', (at) => {
        const commit = addRepository(at);
        write(
          at,
          'team/platform/pricing.md',
          `- [rule] Ten items earn the bulk price #stated (unsourced - pricing desk) code://${TIDEPOOL}/${KNOWN.path}#${KNOWN.symbol}@${commit} (2026-12-01)`,
        );
      });
      await serving(root, [ALICE], async (alice) => {
        await open(page, alice, place({ repo: TIDEPOOL }));
        const map = page.getByRole('region', { name: 'Code map' });
        const drawing = map.locator('svg > g').first();
        const touch = await page.context().newCDPSession(page);
        // Start on the map background. Keep swiping at that point in the panel
        // even as the map scrolls away, without Playwright scrolling to a target.
        const swipe = async (y: number) => {
          for (let i = 0; i <= 6; i++) {
            await touch.send('Input.dispatchTouchEvent', {
              type: i === 0 ? 'touchStart' : 'touchMove',
              touchPoints: [{ x: 30, y: y - 30 * i }],
            });
          }
          // Lift after a pause so the panel does not coast past the files.
          await page.waitForTimeout(150);
          await touch.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
        };
        await map.getByRole('button', { name: 'Full screen' }).tap();
        const exit = map.getByRole('button', { name: 'Exit full screen' });
        await expect(exit).toBeInViewport();
        const full = await drawing.getAttribute('transform');
        await swipe(400);
        await expect(drawing).not.toHaveAttribute('transform', String(full));
        // Escape can remove the full screen SVG before the drag ends.
        await page.mouse.move(30, 400);
        await page.mouse.down();
        await page.mouse.move(30, 350);
        await page.keyboard.press('Escape');
        await page.mouse.up();
        await expect(exit).toBeHidden();

        const file = level(page, `In ${TIDEPOOL}`).getByRole('button', { name: /^README\.md/ });
        const note = linked(page).getByRole('link', { name: 'pricing' });
        await expect(note).toBeVisible();
        await expect(file).not.toBeInViewport();
        const inline = await drawing.getAttribute('transform');
        const y = await map.evaluate((el) => el.getBoundingClientRect().top + 235);
        await page.mouse.move(30, y);
        await expect(drawing).toHaveAttribute('transform', String(inline));
        await page.mouse.down();
        await page.mouse.move(30, y - 60);
        await page.mouse.up();
        await expect(drawing).not.toHaveAttribute('transform', String(inline));
        await map.getByRole('button', { name: 'Fit' }).tap();
        await expect(drawing).toHaveAttribute('transform', String(inline));

        for (let i = 0; i < 4; i++) await swipe(y);
        await expect(file).toBeInViewport();
        await expect(drawing).toHaveAttribute('transform', String(inline));
        for (let i = 0; i < 4; i++) await swipe(y);
        await expect(note).toBeInViewport();

        await map.getByRole('button', { name: /^Explore src,/ }).tap();
        await expect(level(page, 'In src')).toBeVisible();
      });
    });
  });

  test('the code map fills its panel and keeps its height, with the files below it', async ({
    page,
  }) => {
    const root = bareRoot('map-height', (at) => {
      addRepository(at);
      // A mention adds a button to the bar over the map, which then wraps in less room.
      write(at, 'team/platform/shop.md', '- [fact] The shop is called tidepool #stated');
    });
    await serving(root, [ALICE], async (alice) => {
      const map = page.getByRole('region', { name: 'Code map' });
      const field = map.getByLabel('Repository, folders, files and linked notes');
      // Every height the map has in a second, as laid out: it is drawn smaller while it
      // arrives. And how far it is from filling the panel, or from its least height.
      const watched = () =>
        field.evaluate(async (svg) => {
          const height = () => svg.parentElement?.offsetHeight ?? 0;
          const seen = new Set<number>();
          const start = performance.now();
          while (performance.now() - start < 1000) {
            seen.add(height());
            await new Promise(requestAnimationFrame);
          }
          const bars = [
            ...(svg.closest('section')?.querySelectorAll<HTMLElement>('.ink-bar') ?? []),
          ]
            .map((bar) => bar.offsetHeight)
            .reduce((sum, bar) => sum + bar, 0);
          const panel = svg.closest('[data-code-panel]')?.clientHeight ?? window.innerHeight;
          return { heights: [...seen], off: height() + bars - Math.max(panel, 340 + bars) };
        });
      const settles = async (what: string) => {
        await expect(async () => {
          const { heights, off } = await watched();
          expect(heights, what).toHaveLength(1);
          expect(Math.abs(off), what).toBeLessThanOrEqual(2);
        }).toPass({ timeout: 8000 });
        await expect(field.getByText('tidepool', { exact: true }), what).toBeInViewport();
      };
      for (const [width, height] of [
        [1101, 800],
        [1280, 720],
        [1366, 768],
        [1440, 900],
        [1920, 960],
      ] as const) {
        const size = `${String(width)}×${String(height)}`;
        await page.setViewportSize({ width, height });
        await open(page, alice, place({ repo: TIDEPOOL }));
        await expect(map.getByRole('button', { name: '1 mentions' })).toBeVisible();
        await settles(size);
        await map.getByRole('button', { name: 'File list' }).click();
        await expect(
          level(page, `In ${TIDEPOOL}`).getByRole('button', { name: 'src' }),
        ).toBeInViewport();
      }

      // The window changes while the map is open, and so does the room beside it. At this
      // size the bars wrap beside the details, and the map is higher than its least height.
      const resized = async (height: number) => {
        const before = await field.evaluate((svg) => svg.parentElement?.offsetHeight);
        await page.setViewportSize({ width: 1280, height });
        await expect
          .poll(() => field.evaluate((svg) => svg.parentElement?.offsetHeight))
          .not.toBe(before);
      };
      await page.setViewportSize({ width: 1280, height: 900 });
      await open(page, alice, place({ repo: TIDEPOOL }));
      await expect(map.getByRole('button', { name: '1 mentions' })).toBeVisible();
      await settles('1280×900');
      await map.getByRole('button', { name: 'Expand map' }).click();
      await settles('expanded');
      await map.getByRole('button', { name: 'Notes' }).click();
      await settles('beside the details again');
      await resized(720);
      await settles('made lower');
      await resized(900);
      await settles('made higher');
      await map.getByRole('button', { name: 'Full screen' }).click();
      await settles('full screen');
      await resized(720);
      await settles('full screen, made lower');
    });
  });

  test('beside a full vault that never mentions it, a symbol is found without its notes', async ({
    page,
  }) => {
    const root = tempRoot('dense');
    writeFixtureRoot(root, { atlasNotes: 300 });
    addRepository(root);
    syncWithRepositories(root);
    await serving(root, [ALICE], async (alice) => {
      await open(page, alice);
      await expect(page.getByRole('treeitem', { name: /team\/platform/ })).toBeVisible();
      await expect(list(page).getByRole('button', { name: TIDEPOOL })).toBeVisible();
      const record = recordApi(page);
      const form = await findCode(page, KNOWN.symbol);
      await expectDefinition(page);
      const found = form.getByRole('list', { name: 'Code found' });
      await expect(found.getByRole('button').first()).toContainText(KNOWN.symbol);
      await expect(linked(page).getByText('No linked notes yet.')).toBeVisible();
      const searches = (await record.answers()).filter(({ url }) => url === '/api/search');
      expect(searches.length).toBeGreaterThan(0);
      for (const { body } of searches) expect(body).not.toContain('platformword');

      // By path too, and nothing for what only a note says.
      await findCode(page, 'rules/disc');
      await found.getByRole('button', { name: /^discount\.rs/ }).click();
      await expect(heading(page, 'discount.rs')).toBeVisible();
      await findCode(page, '[order]/page');
      await found.getByRole('button', { name: /^page\.ts/ }).click();
      await expect(heading(page, 'page.ts')).toBeVisible();
      await findCode(page, 'platformword');
      await expect(form.getByText('No code found for “platformword”.')).toBeVisible();
    });
  });

  test('words that no note holds are found in the code from the search for notes', async ({
    page,
  }) => {
    const root = tempRoot('offered');
    writeFixtureRoot(root);
    addRepository(root);
    syncWithRepositories(root);
    await serving(root, [ALICE], async (alice) => {
      await page.setViewportSize({ width: 1440, height: 900 });
      await open(page, alice);
      const field = page.getByRole('textbox', { name: 'Search notes on this map' });
      const offer = page
        .getByRole('list', { name: 'Code found' })
        .getByRole('button', { name: new RegExp(`^${KNOWN.symbol}.*function in ${KNOWN.path}`) });
      await field.fill(KNOWN.symbol);
      await field.press('Enter');
      await expect(page.getByText(`No notes match “${KNOWN.symbol}”.`)).toBeVisible();
      await expect(
        page.getByText(/This field searches notes only; code is looked for below\.$/),
      ).toBeVisible();
      await expect(offer).toBeInViewport({ ratio: 1 });
      await expect(field).toBeFocused();
      await expectAccessible(page, 'code offered where no note matches');
      await page.screenshot({ path: test.info().outputPath('code-offered.png') });
      const results = page.url();

      // By keyboard: from the field to what is offered, and into it.
      const onOffer = () => offer.evaluate((el) => el === document.activeElement);
      for (let i = 0; i < 20 && !(await onOffer()); i++) await page.keyboard.press('Tab');
      await expect(offer).toBeFocused();
      await page.keyboard.press('Enter');
      await expectDefinition(page);
      await expect(heading(page, KNOWN.symbol)).toBeFocused();
      await page.goBack();
      await expect(offer).toBeVisible();
      expect(page.url()).toBe(results);

      await page.setViewportSize({ width: 390, height: 844 });
      await offer.scrollIntoViewIfNeeded();
      await expect(offer).toBeInViewport({ ratio: 1 });
      const wide = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(wide).toBe(0);
      await expectAccessible(page, 'code offered on a phone');
      await page.evaluate(() => {
        window.scrollTo(0, 0);
      });
      await page.screenshot({ path: test.info().outputPath('code-offered-phone.png') });
      await offer.click();
      await expect(heading(page, KNOWN.symbol)).toBeFocused();
      await expect(heading(page, KNOWN.symbol)).toBeInViewport();
      await page.goBack();
      await expect(offer).toBeVisible();
      expect(page.url()).toBe(results);
    });
  });

  test('a note joins the symbol it points at, and the code stays when the note goes', async ({
    page,
  }) => {
    let commit = '';
    const root = bareRoot('anchor', (at) => {
      commit = addRepository(at);
    });
    const file = 'team/platform/pricing.md';
    const line = `- [rule] Ten items earn the bulk price #stated (unsourced - pricing desk) code://${TIDEPOOL}/${KNOWN.path}#${KNOWN.symbol}@${commit} (2026-12-01)`;
    await serving(root, [ALICE], async (alice) => {
      await open(page, alice, place(SYMBOL));
      await expectDefinition(page);
      await expect(linked(page).getByText('No linked notes yet.')).toBeVisible();
      write(root, file, line);
      await comesBackTo(page, linked(page).getByRole('link', { name: 'pricing' }));
      await expect(linked(page)).toContainText('Ten items earn the bulk price');
      const tile = level(page, `Symbols in ${KNOWN.path}`).getByRole('button', {
        name: new RegExp(`^${KNOWN.symbol}`),
      });
      await expect(tile).toContainText('1 linked note');
      await expect(list(page).getByRole('button')).toHaveCount(1);
      await expectAccessible(page, 'a symbol with a linked note');

      rmSync(join(root, 'vaults', file));
      await comesBackTo(page, linked(page).getByText('No linked notes yet.'));
      await expectDefinition(page);
      await expect(tile).not.toContainText('linked');
      await expect(list(page).getByRole('button')).toHaveCount(1);
    });
  });

  test('is called by its folder when it has no remote, with its whole path on request', async ({
    page,
  }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    // The words the map draws: they are nowhere else to be read.
    await page.addInitScript(() => {
      const drawn: string[] = [];
      const { prototype } = CanvasRenderingContext2D;
      const fillText = Reflect.get(prototype, 'fillText') as (...args: unknown[]) => void;
      prototype.fillText = function (...args) {
        drawn.push(args[0]);
        Reflect.apply(fillText, this, args);
      };
      Object.assign(window, { drawn });
    });
    const drawn = () => page.evaluate(() => (window as unknown as { drawn: string[] }).drawn);
    const FOLDERS = 'localhost/home/ada/work/clients/northwind/2026';
    const LEDGER = `${FOLDERS}/ledger`;
    const [MINE, OLD] = [`${FOLDERS}/my-project`, 'localhost/home/ada/archive/my-project'];
    const root = tempRoot('local');
    writeFixtureRoot(root, { atlasNotes: 40 });
    for (const id of [LEDGER, MINE, OLD]) addRepository(root, { id });
    syncWithRepositories(root);
    await serving(root, [ALICE], async (alice) => {
      await open(page, alice);
      const names = ['2026/my-project', 'archive/my-project', 'ledger'];
      const rows = list(page).getByRole('button');
      await expect(rows).toHaveText(names);
      await expect(rows.nth(2)).toHaveAttribute('title', LEDGER);
      for (const name of names) await expect.poll(drawn).toContain(name);
      expect((await drawn()).filter((text) => text.includes('home/ada'))).toEqual([]);
      await expect(page.locator('body')).not.toContainText('home/ada');
      await page.screenshot({ path: test.info().outputPath('local-overview.png') });

      const form = await findCode(page, 'rules/disc');
      const found = form.getByRole('list', { name: 'Code found' }).getByRole('button');
      await expect(found).toHaveCount(3);
      for (const name of names) await expect(found.filter({ hasText: name })).toHaveCount(1);
      await rows.nth(2).click();
      await expect(heading(page, 'ledger')).toBeFocused();
      expect(new URL(page.url()).searchParams.get('repo')).toBe(LEDGER);
      const id = page.getByText(LEDGER, { exact: true });
      await expect(id).toBeHidden();
      await page.getByText('Full repository name').click();
      await expect(id).toBeVisible();
      await expectAccessible(page, 'a repository without a remote');
      await page.screenshot({ path: test.info().outputPath('local-code.png') });

      // On a phone the way back to the map and the name are on one line.
      await page.setViewportSize({ width: 390, height: 844 });
      const path = page.getByRole('navigation', { name: 'Code path' });
      const box = await path.boundingBox();
      expect(box?.height).toBeLessThan(40);

      await page.goto(new URL('/search?q=bulk_discount&scope=code', page.url()).href);
      const hits = page.getByRole('list', { name: 'Search results' });
      await expect(hits.getByTitle(LEDGER).first()).toHaveText('ledger');
      await expect(hits.getByTitle(OLD).first()).toHaveText('archive/my-project');
      await expect(page.locator('body')).not.toContainText('home/ada');
    });
  });

  test('the map, its key, a subgraph and the code map follow the theme (issue 705)', async ({
    page,
  }) => {
    const root = bareRoot('theme', (at) => {
      const commit = addRepository(at);
      for (const vault of ['person/alice', 'team/platform']) {
        write(
          at,
          `${vault}/pricing.md`,
          `- [fact] Orders over ten items get a discount #stated (unsourced - a call) code://${TIDEPOOL}/${KNOWN.path}#${KNOWN.symbol}@${commit} (2026-12-01)`,
        );
      }
    });
    await serving(root, [ALICE], async (alice) => {
      // The colours at rest: the subgraph and the code map fade in otherwise.
      await page.emulateMedia({ reducedMotion: 'reduce' });
      for (const [width, height] of [
        [1440, 900],
        [390, 844],
      ] as const) {
        await page.setViewportSize({ width, height });
        for (const theme of ['light', 'dark'] as const) {
          const where = (what: string) => `${what}, ${theme}, ${String(width)} pixels wide`;
          const expectPaper = async (area: Locator, what: string) => {
            // The subgraph lies over the map, and the two together may round to a neighbour.
            const off = await offPaper(area, PAPER[theme]);
            expect.soft(off, `the paper of ${where(what)}`).toBeLessThanOrEqual(2);
          };
          // The theme changes while the map is open: the canvas has to paint itself again.
          const other = theme === 'dark' ? 'light' : 'dark';
          // Read from the canvas: a screenshot would show what is behind an unpainted one.
          const corner = () =>
            page.getByTestId('atlas-canvas').evaluate((el) => {
              const pixel = (el as HTMLCanvasElement).getContext('2d')?.getImageData(0, 0, 1, 1);
              return [...(pixel?.data ?? [])];
            });
          await page.emulateMedia({ colorScheme: other });
          await open(page, alice);
          await expect.poll(corner).toEqual([...PAPER[other], 255]);
          await page.emulateMedia({ colorScheme: theme });
          await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
          await expect.poll(corner, where('the map')).toEqual([...PAPER[theme], 255]);
          await expectPaper(page.getByTestId('atlas-canvas'), 'the map');
          const key = page.getByRole('button', { name: 'Key', exact: true });
          await key.click();
          await expect(page.getByText('Note with observations')).toBeVisible();
          const controls = key.locator('..');
          expect.soft(await unreadable(controls), where('the controls and the key')).toEqual([]);
          await expectAccessible(page, where('the open key'));

          // On a phone the note's panel covers its subgraph.
          if (width > 1100) {
            await open(page, alice, place({ vault: 'person/alice', note: 'pricing.md' }));
            await page.getByRole('button', { name: 'Subgraph', exact: true }).click();
            const subgraph = page.getByRole('region', { name: 'Selected note connections' });
            await expect(subgraph.getByRole('button', { name: 'Links 1' })).toBeVisible();
            await expect(subgraph).toHaveCSS('--fade', '1');
            // A sheet of the paper, which lets a little of the map through.
            const sheet = () =>
              subgraph.evaluate((el) =>
                (getComputedStyle(el).backgroundColor.match(/[\d.]+/g) ?? []).map((v) =>
                  Math.round(Number(v) * 255),
                ),
              );
            await expect.poll(sheet).toEqual([...PAPER[theme], Math.round(0.79 * 255)]);
            expect
              .soft(await unreadable(subgraph, PAPER[theme]), where('the subgraph'))
              .toEqual([]);
            await expectPaper(subgraph, 'the subgraph');
          }

          await open(page, alice, place({ repo: TIDEPOOL }));
          const map = page.getByRole('region', { name: 'Code map' });
          await expect(map.getByRole('button', { name: /^Explore src,/ })).toBeVisible();
          // At rest: under the pointer the map dims, on purpose, what is not linked.
          expect.soft(await unreadable(map), where('the code map')).toEqual([]);
          await expectAccessible(page, where('the code map'));
          await expectPaper(map, 'the code map');
        }
      }
    });
  });

  test('shows a person only the linked notes of vaults they read, and counts no other', async ({
    page,
    browser,
  }) => {
    let commit = '';
    const root = bareRoot('access', (at) => {
      commit = addRepository(at);
      for (const vault of ['person/alice', 'team/platform']) {
        write(
          at,
          `${vault}/kestrelquill.md`,
          `- [fact] The kestrelquill price #stated (unsourced - a call) code://${TIDEPOOL}/${KNOWN.path}#${KNOWN.symbol}@${commit} (2026-12-01)`,
        );
      }
    });
    await serving(root, [ALICE, BOB], async (alice, bob) => {
      // What the notes say and where they are. The name he searches for is not in it: the
      // server repeats a name it does not know in its answer.
      const secret = /kestrelquill price|kestrelquill\.md|person\/alice|team\/platform/;
      const hers = recordApi(page);
      await open(page, alice, place(SYMBOL));
      await expect(linked(page).getByRole('link', { name: 'kestrelquill' })).toHaveCount(2);
      const linksOf = (answers: Array<{ url: string; body: string }>) =>
        answers.filter(({ url }) => url === '/api/links');
      expect(linksOf(await hers.answers()).some(({ body }) => secret.test(body))).toBe(true);

      const context = await newContext(browser, {});
      try {
        const his = await context.newPage();
        const record = recordApi(his);
        await open(his, bob, place(SYMBOL));
        await expectDefinition(his);
        await expect(linked(his).getByText('No linked notes yet.')).toBeVisible();
        await findCode(his, 'kestrelquill');
        await expect(his.getByText('No code found for “kestrelquill”.')).toBeVisible();
        for (const crumb of ['discount.rs', 'src', TIDEPOOL]) {
          await his
            .getByRole('navigation', { name: 'Code path' })
            .getByRole('button', { name: crumb })
            .click();
          await expect(heading(his, crumb)).toBeVisible();
          await expect(linked(his).getByText('No linked notes yet.')).toBeVisible();
        }
        await expect(his.locator('body')).not.toContainText(/\d linked note/);
        const answers = await record.answers();
        expect(linksOf(answers).length).toBeGreaterThan(0);
        for (const { url, body } of answers) expect(body, url).not.toMatch(secret);
      } finally {
        await context.close();
      }
    });
  });

  test('a repository taken out of the configuration is as if it had never been there', async ({
    page,
  }) => {
    const root = bareRoot('hidden', (at) => {
      addRepository(at);
      addRepository(at, { id: 'larkspur/secretcove' });
    });
    const config = join(root, 'exograph.toml');
    const kept = readFileSync(config, 'utf8').split('\n[[repo]]\nid = "larkspur/secretcove"')[0];
    writeFileSync(config, kept ?? '');
    sync(root);
    await serving(root, [ALICE], async (alice) => {
      const record = recordApi(page);
      await open(page, alice);
      await expect(list(page).getByRole('button')).toHaveCount(1);
      await findCode(page, KNOWN.symbol);
      await expectDefinition(page);
      for (const { url, body } of await record.answers()) {
        expect(body, url).not.toContain('secretcove');
      }
      // A link to it says what a link to a name nobody ever used says.
      const said: string[] = [];
      for (const repo of ['larkspur/secretcove', 'larkspur/neverthere']) {
        await open(page, alice, place({ ...SYMBOL, repo }));
        await page.reload();
        await expect(page.getByText('Not in the code index')).toBeVisible();
        await expect(page.getByText(KNOWN.body)).toBeHidden();
        const status = page.getByRole('main');
        said.push((await status.innerText()).replaceAll(repo, '<repo>'));
      }
      expect(said[0]).toBe(said[1]);
    });
  });

  test('a large repository opens with a part of it, and more on demand', async ({ page }) => {
    const FILES = 900;
    const root = bareRoot('large', (at) => {
      addRepository(at, { more: manyFiles(FILES) });
    });
    await serving(root, [ALICE], async (alice) => {
      const record = recordApi(page);
      await open(page, alice);
      await list(page).getByRole('button', { name: TIDEPOOL }).click();
      const generated = level(page, `In ${TIDEPOOL}`).getByRole('button', { name: /^generated/ });
      await expect(generated).toContainText(`${String(FILES)} files`);
      // The top level names no file below it, and no symbol was asked for.
      const first = await record.answers();
      for (const { url, body } of first) expect(body, url).not.toContain('part_0');
      expect(first.some(({ url }) => url === '/api/symbol')).toBe(false);

      await generated.click();
      const tiles = level(page, 'In generated').getByRole('button');
      await expect(tiles).toHaveCount(60);
      await page.getByRole('button', { name: /^Show 60 more/ }).click();
      await expect(tiles).toHaveCount(120);
      for (const { url, body } of await record.answers()) {
        expect(body.length, `${url} is bounded`).toBeLessThan(256 * 1024);
      }
      // The last of them is one search away.
      await findCode(page, 'part_0899');
      await expect(heading(page, 'part_0899')).toBeVisible();
    });
  });

  test('says an empty index, a failure and a repository without notes apart', async ({ page }) => {
    const none = bareRoot('none', () => {});
    await serving(none, [ALICE], async (alice) => {
      await open(page, alice, '/atlas?as_of=2026-12-01');
      const hint = page.getByText(/No repository is configured/);
      await expect(hint).toBeVisible();
      await expect(hint).toContainText('exograph repo add');
    });
    await serving(bareRoot('failing', addRepository), [ALICE], async (alice) => {
      const failure = { error: { code: 'internal', message: 'The index cannot be read.' } };
      await page.route('**/api/map', (route) => route.fulfill({ status: 500, json: failure }));
      await open(page, alice, place({ repo: TIDEPOOL }));
      await expect(page.getByRole('alert')).toContainText('The index cannot be read.');
      await expect(page.getByText('No linked notes yet.')).toBeHidden();
      await page.unroute('**/api/map');
      await page.getByRole('button', { name: 'Try again' }).click();
      await expect(level(page, `In ${TIDEPOOL}`)).toBeVisible();
      await expect(linked(page).getByText('No linked notes yet.')).toBeVisible();
    });
  });
});
