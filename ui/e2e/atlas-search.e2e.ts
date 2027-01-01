// Search on the map, and one vault that holds notes (issue 564), on a root of its own:
// 500 invented notes, 220 sources, and three notes on the "retry budget" of which two
// share a source, one points to code and one is connected to nothing.

import type { Locator, Page } from '@playwright/test';

import { type UiServer, removeRoot, startUi, sync, tempRoot } from './support/exograph.ts';
import { FOCUS, FOCUS_NOTES, FOCUS_READER, writeFocusRoot } from './support/focus-vault.ts';
import { expect, expectAccessible, open, test } from './support/classic.ts';

const LAPTOP = { width: 1366, height: 768 };
const PHONE = { width: 390, height: 844 };

const list = (page: Page) => page.getByTestId('focus-list');
const map = (page: Page) => page.getByTestId('focus-map');
const field = (page: Page) => page.getByRole('textbox', { name: 'Search notes on this map' });
const card = (page: Page, title: string) => map(page).locator(`[data-card][title="${title}"]`);

/** The three hits, the source two of them cite and the code one points to; nothing else. */
async function expectThree(page: Page) {
  await expect(page.getByText(/^3 matching notes for “retry budget” in org$/)).toBeVisible();
  const cards = map(page).locator('[data-card]');
  await expect(cards).toHaveCount(5);
  for (const hit of [FOCUS.client, FOCUS.gateway, FOCUS.isolated]) {
    await expect(card(page, hit.title)).toHaveAttribute('data-card', 'match');
    await expect(list(page).getByText(hit.title, { exact: true }).first()).toBeAttached();
  }
  await expect(card(page, FOCUS.source.title)).toHaveAttribute('data-card', 'source');
  await expect(card(page, FOCUS.code.symbol)).toHaveAttribute('data-card', 'code');
  await expect(map(page).locator('[data-edge="citation"]')).toHaveCount(2);
  await expect(map(page).locator('[data-edge="anchor"]')).toHaveCount(1);
  await expect(page.getByText(FOCUS.hub.title)).toHaveCount(0);
}

async function boxesOf(cards: Locator) {
  return cards.evaluateAll((els) =>
    els.map((el) => {
      const { left, right, top, bottom } = el.getBoundingClientRect();
      return { name: el.getAttribute('title') ?? '', left, right, top, bottom };
    }),
  );
}

/** Every card is inside the map as it opened, and none covers another. */
async function expectClear(page: Page) {
  const boxes = await boxesOf(map(page).locator('[data-card]'));
  const frame = await map(page).boundingBox();
  if (!frame) throw new Error('no map');
  for (const [i, a] of boxes.entries()) {
    expect(a.left, a.name).toBeGreaterThanOrEqual(frame.x);
    expect(a.right, a.name).toBeLessThanOrEqual(frame.x + frame.width);
    expect(a.bottom, a.name).toBeLessThanOrEqual(frame.y + frame.height);
    for (const b of boxes.slice(i + 1)) {
      const apart =
        a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
      expect(apart, `${a.name} and ${b.name}`).toBe(true);
    }
  }
}

interface Drawn {
  text: string;
  /** The middle of it, as the map writes its names. */
  x: number;
  y: number;
  /** As the browser measures it in its own font. */
  width: number;
}

/** Keeps every text of the map's last frame, with its place: a frame begins with the sea. */
async function recordCanvasText(page: Page) {
  await page.addInitScript(() => {
    const drawn: Drawn[] = [];
    Object.assign(window, { drawnText: drawn });
    const proto = CanvasRenderingContext2D.prototype;
    /* eslint-disable @typescript-eslint/unbound-method -- called with the context below */
    const fill = proto.fillText;
    const paint = proto.fillRect;
    /* eslint-enable @typescript-eslint/unbound-method */
    proto.fillText = function (text, x, y, ...rest) {
      drawn.push({ text, x, y, width: this.measureText(text).width });
      fill.call(this, text, x, y, ...rest);
    };
    proto.fillRect = function (...box) {
      if (box[0] === 0 && box[1] === 0) drawn.length = 0;
      paint.apply(this, box);
    };
  });
}

const drawnText = (page: Page) =>
  page.evaluate(() => (window as unknown as { drawnText: Drawn[] }).drawnText);

/** Presses Tab until `target` has the focus: it can be reached without a mouse. */
async function tabTo(page: Page, target: Locator) {
  for (let i = 0; i < 60; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) return;
    await page.keyboard.press('Tab');
  }
  throw new Error('not reached by Tab');
}

test.describe('search on the map of one vault', () => {
  let root = '';
  let server: UiServer;

  test.beforeAll(async ({ mode }) => {
    root = tempRoot(`focus-${mode}`);
    writeFocusRoot(root);
    sync(root);
    server = await startUi(root, FOCUS_READER);
  });
  test.afterAll(async () => {
    await server.stop();
    removeRoot(root);
  });

  test('opens on named groups, with the sources behind a button', async ({ page }) => {
    await recordCanvasText(page);
    await page.setViewportSize(LAPTOP);
    await open(page, server, '/atlas');
    await expect(page.getByTestId('atlas-place')).toHaveText(`org · ${FOCUS_NOTES} notes`);
    // Every folder is written on the canvas with its count, inside it, as the tree has them.
    const rows = page.getByRole('treeitem', { level: 2 });
    await expect(rows).toHaveCount(6);
    const canvas = await page.getByTestId('atlas-canvas').boundingBox();
    await expect
      .poll(async () => {
        const drawn = await drawnText(page);
        // Read each time: a folder's count grows while the vault loads.
        const folders = await rows.evaluateAll((items) =>
          items.map((row) =>
            /^(.+), (\d+ notes)/.exec(row.getAttribute('aria-label') ?? '')?.slice(1),
          ),
        );
        return folders.flat().filter((text) => !drawn.some((d) => d.text === text));
      })
      .toEqual([]);
    const names = await drawnText(page);
    expect(names.length).toBeGreaterThanOrEqual(12);
    for (const [i, { text, x, y, width }] of names.entries()) {
      expect(x - width / 2, text).toBeGreaterThan(0);
      expect(x + width / 2, text).toBeLessThan(canvas?.width ?? 0);
      expect(y, text).toBeGreaterThan(0);
      expect(y, text).toBeLessThan(canvas?.height ?? 0);
      for (const other of names.slice(i + 1)) {
        const apart =
          Math.abs(other.x - x) >= (other.width + width) / 2 || Math.abs(other.y - y) >= 12;
        expect(apart, `${text} and ${other.text}`).toBe(true);
      }
    }
    await expect(page.getByRole('group', { name: 'Vault' })).toHaveCount(0);
    await expect(page.getByRole('slider')).toBeVisible();
    await expectAccessible(page, 'the atlas of one vault');

    // Into a folder and out again.
    await page.getByRole('treeitem', { name: /^services/ }).click();
    await expect(page.getByTestId('atlas-place')).toContainText('org · services');
    await page.getByRole('button', { name: 'All groups' }).click();
    await expect(page.getByTestId('atlas-place')).toHaveText(`org · ${FOCUS_NOTES} notes`);

    await page.getByRole('button', { name: /^Sources \(\d+\)$/ }).click();
    const panel = page.getByRole('region', { name: 'Sources' });
    const source = panel.getByRole('button', { name: FOCUS.source.title });
    await expect(source).toContainText('cited by 2 notes');
    await source.click();
    const citing = panel.getByRole('list', { name: `Notes that cite ${FOCUS.source.title}` });
    await expect(citing.getByRole('button')).toHaveText([FOCUS.gateway.title, FOCUS.client.title]);
    await expectAccessible(page, 'the sources of the atlas');
    await panel.getByRole('link', { name: 'Open this source' }).click();
    await expect(page.getByRole('heading', { level: 1, name: 'Inspector' })).toBeVisible();
    await page.goBack();
    await expect(source).toHaveAttribute('aria-expanded', 'true');
    // It is far down a long list, and in view again.
    await expect(source).toBeInViewport();
  });

  test('draws no citation of another day when a vault cannot be listed', async ({ page }) => {
    await recordCanvasText(page);
    await page.setViewportSize(LAPTOP);
    const note = encodeURIComponent(FOCUS.gateway.path);
    await open(page, server, `/atlas?vault=org&note=${note}`);
    const drawn = async () => (await drawnText(page)).map((d) => d.text);
    await expect.poll(drawn).toContain(FOCUS.source.title);
    // The note cites it from October 21 on. Of the day before, only the overview comes.
    await page.route('**/api/graph?*', async (route) => {
      const asked = new URL(route.request().url()).searchParams;
      if (asked.has('as_of') && asked.has('vault')) await route.abort();
      else await route.continue();
    });
    await page.getByLabel('Date to view').fill('2026-10-20');
    await page.getByLabel('Date to view').blur();
    await expect(page).toHaveURL(/as_of=2026-10-20/);
    await expect(page.getByRole('button', { name: 'Sources (0)' })).toBeVisible();
    // Read from one frame: the note is on the map, and its source is not.
    const noteAndSource = async () => {
      const names = await drawn();
      return [FOCUS.gateway.title, FOCUS.source.title].map((title) => names.includes(title));
    };
    await expect.poll(noteAndSource).toEqual([true, false]);
    // The failure is said. Asked for again, and failed again: the map is as it was.
    const again = page.getByRole('alert').getByRole('button', { name: 'Try again' });
    await expect(again).toBeVisible();
    const asked = page.waitForRequest((request) => {
      const { pathname, searchParams } = new URL(request.url());
      return (
        pathname === '/api/graph' &&
        searchParams.get('vault') === 'org' &&
        searchParams.get('as_of') === '2026-10-20'
      );
    });
    await again.click();
    const second = await asked;
    await expect.poll(() => second.failure()).not.toBeNull();
    await page.evaluate(
      () => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))),
    );
    await expect.poll(noteAndSource).toEqual([true, false]);
    await expect(page.getByRole('button', { name: 'Sources (0)' })).toBeVisible();
    await expect(again).toBeVisible();
  });

  test('shows the same three notes from Atlas and from Search', async ({ page }) => {
    await page.setViewportSize(LAPTOP);
    await open(page, server, '/atlas');
    await field(page).fill(FOCUS.query);
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    await expectThree(page);
    await expectClear(page);
    await expectAccessible(page, 'the results on the map');
    const address = new URL(page.url()).search;
    const placed = await boxesOf(map(page).locator('[data-card]'));

    // Choosing one moves nothing.
    await card(page, FOCUS.client.title).click();
    await expect(map(page).locator('[data-lit]')).toHaveCount(2);
    expect(await boxesOf(map(page).locator('[data-card]'))).toEqual(placed);
    await expectAccessible(page, 'a match chosen on the map');

    // The map's keys work on the results too, from its toolbar.
    const controls = page.getByRole('group', { name: 'Map controls' });
    await controls.getByRole('button', { name: 'Zoom in' }).click();
    await expect(controls).toContainText('125%');
    await page.keyboard.press('0');
    await expect(controls).toContainText('100%');
    expect(await boxesOf(map(page).locator('[data-card]'))).toEqual(placed);

    await page.goto(new URL(`/search?q=${encodeURIComponent(FOCUS.query)}`, page.url()).href);
    await page.getByRole('link', { name: 'Show on Atlas' }).click();
    await expectThree(page);
    expect(new URL(page.url()).search).toBe(address);
  });

  test('by keyboard alone, without motion: the shared source, back to it, and Clear', async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.setViewportSize(LAPTOP);
    await open(page, server, '/atlas?vault=org&folder=services');
    await expect(page.getByTestId('atlas-place')).toContainText('services');
    await tabTo(page, field(page));
    await page.keyboard.type(FOCUS.query);
    await page.keyboard.press('Enter');
    await expectThree(page);
    await expect(field(page)).toBeFocused();

    const source = list(page).getByRole('button', { name: new RegExp(`^${FOCUS.source.title}`) });
    await expect(source).toContainText(FOCUS.client.title);
    await expect(source).toContainText(FOCUS.gateway.title);
    await tabTo(page, source);
    await page.keyboard.press('Enter');
    await expect(source).toHaveAttribute('aria-expanded', 'true');
    await tabTo(page, list(page).getByRole('link', { name: 'Open this source' }));
    await page.keyboard.press('Enter');
    await expect(page.getByRole('heading', { level: 1, name: 'Inspector' })).toBeVisible();

    await page.goBack();
    await expectThree(page);
    await expect(source).toHaveAttribute('aria-expanded', 'true');
    await expect(source).toBeFocused();

    await page.keyboard.press('Escape');
    await expect(source).toHaveAttribute('aria-expanded', 'false');
    const clear = page.getByRole('button', { name: 'Clear search' });
    for (let i = 0; i < 60 && !(await clear.evaluate((el) => el === document.activeElement)); i++)
      await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Enter');
    await expect(page.getByTestId('atlas-place')).toContainText('org · services');
    await expect(field(page)).toBeFocused();
  });

  test('gives the overview back where it was panned and zoomed to', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.setViewportSize(LAPTOP);
    await open(page, server, '/atlas');
    await expect(page.getByTestId('atlas-place')).toContainText('org');
    const controls = page.getByRole('group', { name: 'Atlas controls' });
    await controls.getByRole('button', { name: 'Zoom in' }).click();
    await controls.getByRole('button', { name: 'Zoom in' }).click();
    await controls.getByRole('button', { name: 'Pan left' }).click();
    const canvas = page.getByTestId('atlas-canvas');
    const drawing = () => canvas.evaluate((el) => (el as HTMLCanvasElement).toDataURL());
    let before = '';
    await expect
      .poll(async () => {
        const last = before;
        before = await drawing();
        return before === last;
      })
      .toBe(true);
    await field(page).fill(FOCUS.query);
    await field(page).press('Enter');
    await expectThree(page);
    await page.getByRole('button', { name: 'Clear search' }).click();
    await expect.poll(async () => (await drawing()) === before).toBe(true);
  });

  test('on a phone, and on a day before one of the notes', async ({ page }) => {
    await page.setViewportSize(PHONE);
    await open(page, server, `/atlas?q=${encodeURIComponent(FOCUS.query)}`);
    await expectThree(page);
    await expectClear(page);
    await expectAccessible(page, 'the results on a phone');
    const wide = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(wide).toBe(0);

    await page.getByLabel('As of').fill('2026-10-20');
    await expect(page.getByText(/^1 matching note for “retry budget”/)).toBeVisible();
    await expect(card(page, FOCUS.client.title)).toBeVisible();
    await expect(card(page, FOCUS.gateway.title)).toHaveCount(0);
    await expect(map(page).locator('[data-edge="citation"]')).toHaveCount(1);
  });

  test('says how many of a broad search it shows, and that a search found nothing', async ({
    page,
  }) => {
    await page.setViewportSize(LAPTOP);
    await open(page, server, '/atlas?q=harbor');
    await expect(page.getByText(/^Showing 12 of [\d,]+( or more)? matching notes/)).toBeVisible();
    await page.getByRole('button', { name: 'Show more results' }).click();
    await expect(page.getByText(/^Showing 24 of /)).toBeVisible();
    await field(page).fill('zebra');
    await field(page).press('Enter');
    await expect(page.getByText('No notes match “zebra”.')).toBeVisible();
  });
});
