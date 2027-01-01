// One person's way through the app (issue 387): from a search to a line, its place on the
// map and back, without losing what they were looking at. By pointer with the browser's
// Back, by keyboard alone, and on a narrow display. And a new person's first step, from an
// empty root to Setup.

import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Locator, Page } from '@playwright/test';

import { removeRoot, run, startUi, sync, tempRoot, type UiServer } from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/classic.ts';
import { HANDBOOK } from './support/vaults.ts';

const NOTE = `vault=${HANDBOOK.vault}&note=${encodeURIComponent(HANDBOOK.path)}`;
/** Its second line: the Inspector never comes to it without being told which line. */
const LINE = /A deploy needs one approving review/;
/** The source that line cites, at the page only it names. */
const SOURCE = /Release notes\s*page 2(?!\d)/;

/** The line's address in the Inspector, with the line named. */
const INSPECTED = new RegExp(`/inspect\\?${NOTE.replace(/[.]/g, '\\.')}&line=[^&]+$`);

/** The Inspector shows the note with the line selected. */
async function lineIsOpen(page: Page) {
  await expect(page).toHaveURL(INSPECTED);
  await expect(page.locator('[role="option"][aria-selected="true"]')).toHaveText(LINE);
}

/** Finds the line in Search and opens it in the Inspector. */
async function openLine(page: Page, server: UiServer) {
  await open(page, server, '/search?q=approving');
  await page.getByRole('main').getByRole('link', { name: LINE }).first().click();
  await lineIsOpen(page);
}

/** The Atlas has the note selected, and the line in focus beside the map. */
async function lineIsOnTheMap(page: Page) {
  await expect(page.getByRole('heading', { level: 2, name: HANDBOOK.title })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Decision focus' })).toContainText(LINE);
}

/** The note's row is the one selected in the tree, which a narrow display folds away. */
async function noteIsInTheTree(page: Page) {
  await expect(
    page
      .getByRole('tree', { name: 'Vaults you can read' })
      .getByRole('treeitem', { name: new RegExp(`^${HANDBOOK.title}`), selected: true }),
  ).toBeVisible();
}

function heading(page: Page, name: string) {
  return page.getByRole('heading', { level: 1, name });
}

/** Presses Tab until `target` has focus. */
async function tabTo(page: Page, target: Locator) {
  await expect(async () => {
    await page.keyboard.press('Tab');
    await expect(target).toBeFocused({ timeout: 100 });
  }).toPass({ intervals: [0], timeout: 10_000 });
}

/** The page's path and query, without the origin. */
function address(page: Page) {
  const { pathname, search } = new URL(page.url());
  return pathname + search;
}

test.describe('one note across the views', () => {
  test('the sidebar keeps the note, and Back returns through every step', async ({
    page,
    world,
  }) => {
    const views = page.getByRole('navigation', { name: 'Views' });
    await openLine(page, world.alice);
    const inspected = address(page);

    await views.getByRole('link', { name: 'Atlas' }).click();
    await lineIsOnTheMap(page);
    await noteIsInTheTree(page);
    const mapped = address(page);
    expect(mapped).toBe(inspected.replace('/inspect', '/atlas'));
    // Status has no selection of its own, and does not lose it either.
    await views.getByRole('link', { name: 'Status' }).click();
    await expect(heading(page, 'Status')).toBeVisible();
    expect(address(page)).toBe('/status');
    await views.getByRole('link', { name: 'Inspector' }).click();
    await lineIsOpen(page);
    expect(address(page)).toBe(inspected);

    await page.goBack();
    await expect(heading(page, 'Status')).toBeFocused();
    await page.goBack();
    await lineIsOnTheMap(page);
    await noteIsInTheTree(page);
    expect(address(page)).toBe(mapped);
    await page.goBack();
    await lineIsOpen(page);
    expect(address(page)).toBe(inspected);
    await page.goBack();
    await expect(page.getByRole('textbox', { name: 'Search notes, code and history' })).toHaveValue(
      'approving',
    );
    await page.goForward();
    await lineIsOpen(page);
  });

  test('by keyboard alone, from the first page to a line, its evidence and its place on the map', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/');
    await expect(heading(page, 'Atlas')).toBeVisible();
    await page.keyboard.press('/');
    const palette = page.getByRole('combobox', { name: 'Search commands, views and notes' });
    await expect(palette).toBeFocused();
    await page.keyboard.type('approving review');
    const hit = page.getByRole('listbox', { name: 'Commands' }).getByRole('option', { name: LINE });
    await expect(hit).toBeVisible();
    for (let i = 0; i < 10 && (await hit.getAttribute('aria-selected')) !== 'true'; i++) {
      await page.keyboard.press('ArrowDown');
    }
    await page.keyboard.press('Enter');
    await expect(heading(page, 'Inspector')).toBeFocused();
    await lineIsOpen(page);
    await expect(page.getByRole('region', { name: 'Evidence' })).toContainText(SOURCE);
    const inspected = address(page);

    await page.keyboard.press('g');
    await page.keyboard.press('a');
    await lineIsOnTheMap(page);
    await noteIsInTheTree(page);
    expect(address(page)).toBe(inspected.replace('/inspect', '/atlas'));
    // The palette's own "Inspector" keeps the line too.
    await page.keyboard.press('ControlOrMeta+k');
    await expect(palette).toBeFocused();
    await page.keyboard.type('inspector');
    await page.keyboard.press('Enter');
    await lineIsOpen(page);
    // The browser's own Back key belongs to its window, which a headless one has not.
    await page.goBack();
    await lineIsOnTheMap(page);
    await noteIsInTheTree(page);
  });
});

/**
 * What is wrong with how the tab bar shows that it goes on: a side past which a tab is out
 * of sight is marked and fades, no other side is, and the current tab is clear of the fade.
 * After a scroll by hand the current tab may be anywhere: `current: false` leaves it out.
 */
function tabBarProblems(tabs: Locator, { current: held = true } = {}): Promise<string[]> {
  return tabs.evaluate((bar, held) => {
    const FADE = 24;
    const CLEAR = 32;
    const box = bar.getBoundingClientRect();
    const boxes = [...bar.querySelectorAll('a')].map((a) => a.getBoundingClientRect());
    const hidden = [
      boxes.some((b) => b.left < box.left - 1) ? 'left' : '',
      boxes.some((b) => b.right > box.right + 1) ? 'right' : '',
    ]
      .join(' ')
      .trim();
    const marked = bar.getAttribute('data-more') ?? '';
    const problems: string[] = [];
    if (marked !== hidden) {
      problems.push(`tabs are out of sight on "${hidden}", and the bar marks "${marked}"`);
    }
    // The fade is a mask over the bar itself, so it stays put while the tabs scroll: whole
    // up to the last 24px before a marked side, and from there to nothing at the side.
    // The text is Chromium's, of the gradient Tailwind 4.3 writes: a change of either may
    // need this line changed with no fault in the bar.
    const mask = getComputedStyle(bar).maskImage;
    if ((mask !== 'none') !== (marked !== '')) problems.push(`marked "${marked}", mask ${mask}`);
    for (const side of ['left', 'right']) {
      const fades = mask.includes(
        `linear-gradient(to ${side}, rgb(0, 0, 0) calc(100% - ${String(FADE)}px), rgba(0, 0, 0, 0) 100%)`,
      );
      if (marked.includes(side) !== fades) {
        problems.push(`the ${side} side: marked "${marked}", mask ${mask}`);
      }
    }
    // Brought into sight, the current tab stops at least 32px short of a side that goes on.
    const current = bar.querySelector('[aria-current="page"]')?.getBoundingClientRect();
    if (!current) problems.push('no current tab');
    else if (held) {
      if (marked.includes('left') && current.left < box.left + CLEAR - 1) {
        problems.push(`the current tab starts at ${String(current.left)}, too near the fade`);
      }
      if (marked.includes('right') && current.right > box.right - CLEAR + 1) {
        problems.push(`the current tab ends at ${String(current.right)}, too near the fade`);
      }
    }
    return problems;
  }, held);
}

/** An address with no space to break at, as a drift reason names it. */
const ANCHOR =
  'code://example.test/acme/payments/src/billing/reconcile.rs#Ledger.reconcile_pending@bf11ab6321f2831be5390fdd71ab0bb2edbd9ed5';

test.describe('on a narrow display', () => {
  test.use({ viewport: { width: 390, height: 844 } });

  test('every view is in reach, its tab in sight, and nothing spills sideways', async ({
    page,
    world,
  }) => {
    await openLine(page, world.alice);
    const tabs = page.getByRole('navigation', { name: 'Views' });
    await expect(tabs).toHaveCount(1);
    // By key, so the bar is not scrolled by the press itself.
    for (const [key, title] of [
      ['c', 'Setup'],
      ['t', 'Status'],
      ['a', 'Atlas'],
      ['b', 'Briefing'],
      ['r', 'Review'],
      ['s', 'Search'],
      ['y', 'Activity'],
      ['i', 'Inspector'],
    ] as const) {
      await page.locator('#main').focus();
      await page.keyboard.press('g');
      await page.keyboard.press(key);
      await expect(heading(page, title)).toBeVisible();
      const tab = tabs.getByRole('link', { name: title });
      await expect(tab).toHaveAttribute('aria-current', 'page');
      await expect(tab, `the ${title} tab is in sight`).toBeInViewport({ ratio: 0.95 });
      // The bar says where it goes on: eight tabs do not fit, so some side always fades.
      await expect
        .poll(() => tabBarProblems(tabs), { message: `the tab bar on ${title}` })
        .toEqual([]);
      // The first tab has nothing before it, the last nothing after it.
      const side = title === 'Atlas' ? /^right$/ : title === 'Setup' ? /^left$/ : /left|right/;
      await expect(tabs).toHaveAttribute('data-more', side);
      if (title === 'Review') {
        // Brought in from the right, after Atlas: it stops 32px short of that side, no more.
        const gap = await tab.evaluate(
          (link) =>
            (link.parentElement?.getBoundingClientRect().right ?? 0) -
            link.getBoundingClientRect().right,
        );
        expect(Math.abs(gap - 32), `Review stops ${String(gap)}px short`).toBeLessThanOrEqual(1);
      }
      const spill = await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      );
      expect(spill, `${title} is no wider than the screen`).toBeLessThanOrEqual(0);
    }
    await lineIsOpen(page);
    // And by the tab itself, then Back.
    await tabs.getByRole('link', { name: 'Atlas' }).click();
    await lineIsOnTheMap(page);
    // From the view already shown: the address is cleared, and its tab, scrolled away by
    // hand, comes back into sight.
    await tabs.evaluate((bar) => {
      bar.scrollLeft = bar.scrollWidth;
    });
    await expect(tabs.getByRole('link', { name: 'Atlas' })).not.toBeInViewport();
    await page.locator('#main').focus();
    await page.keyboard.press('g');
    await page.keyboard.press('a');
    await expect(tabs.getByRole('link', { name: 'Atlas' })).toBeInViewport({ ratio: 0.95 });
    expect(address(page)).toBe('/atlas');
    await page.goBack();
    await lineIsOnTheMap(page);
    await page.goBack();
    await lineIsOpen(page);
  });

  test('a count that arrives late does not push the current tab out of sight', async ({
    page,
    world,
  }) => {
    let answer = () => {};
    const asked = new Promise<void>((resolve) => {
      answer = resolve;
    });
    await page.route('**/api/review*', async (route) => {
      await asked;
      await route.continue();
    });
    await open(page, world.alice, '/status');
    const tabs = page.getByRole('navigation', { name: 'Views' });
    const status = tabs.getByRole('link', { name: 'Status' });
    await expect(status).toBeInViewport({ ratio: 0.95 });
    await expect(tabs.getByText(/to review/)).toHaveCount(0);
    answer();
    await expect(tabs.getByText(/to review/)).toHaveCount(1);
    await expect(status).toBeInViewport({ ratio: 0.95 });

    // The tab the keyboard is on stays in sight too, before the count or after it.
    for (const name of ['Atlas', 'Setup']) {
      let again = () => {};
      const askedAgain = new Promise<void>((resolve) => {
        again = resolve;
      });
      await page.unroute('**/api/review*');
      await page.route('**/api/review*', async (route) => {
        await askedAgain;
        await route.continue();
      });
      await page.reload();
      await expect(status).toBeInViewport({ ratio: 0.95 });
      const tab = tabs.getByRole('link', { name });
      await tab.focus();
      await expect(tab).toBeInViewport({ ratio: 0.95 });
      again();
      await expect(tabs.getByText(/to review/)).toHaveCount(1);
      // Two frames: a resize is reported within one.
      await page.evaluate(
        () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
      );
      await expect(tab).toBeFocused();
      await expect(tab, `${name} is in sight`).toBeInViewport({ ratio: 0.95 });
    }
  });

  test('a window made narrow brings the current tab into sight', async ({ page, world }) => {
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, world.alice, '/status');
    await page.setViewportSize({ width: 390, height: 844 });
    const tabs = page.getByRole('navigation', { name: 'Views' });
    await expect(tabs.getByRole('link', { name: 'Status' })).toBeInViewport({ ratio: 0.95 });
    await expect.poll(() => tabBarProblems(tabs)).toEqual([]);
    // The widest window that still has the bar: whether or not every tab fits there, the
    // bar fades on a side only if a tab is out of sight past it.
    await page.setViewportSize({ width: 767, height: 844 });
    await expect(tabs).toBeVisible();
    await expect.poll(() => tabBarProblems(tabs)).toEqual([]);
    const fits = await tabs.evaluate((bar) => bar.scrollWidth <= bar.clientWidth);
    if (fits) await expect(tabs).not.toHaveAttribute('data-more');
  });

  test('a scroll of the bar by hand moves the fade to the sides that go on', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/atlas');
    const tabs = page.getByRole('navigation', { name: 'Views' });
    // The Review count widens its tab when it arrives, and the bar then shows the current
    // tab again: only after that does a scroll by hand stay where it was put.
    await expect(tabs.getByText(/to review/)).toHaveCount(1);
    // Two frames: a resize is reported within one.
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
    await expect(tabs).toHaveAttribute('data-more', 'right');
    // The mark and the mask both follow; the current tab is wherever the hand left it.
    const follows = () => expect.poll(() => tabBarProblems(tabs, { current: false })).toEqual([]);
    await tabs.evaluate((bar) => {
      bar.scrollLeft = bar.scrollWidth;
    });
    await expect(tabs).toHaveAttribute('data-more', 'left');
    await follows();
    await tabs.evaluate((bar) => {
      bar.scrollLeft = 120;
    });
    await expect(tabs).toHaveAttribute('data-more', 'left right');
    await follows();
    // Only the bar's own padding scrolled away: every tab is still whole.
    await tabs.evaluate((bar) => {
      bar.scrollLeft = 6;
    });
    await expect(tabs).toHaveAttribute('data-more', 'right');
    await follows();
  });

  test('a drift reason with a long code:// address wraps inside its card', async ({ page }) => {
    const root = tempRoot('drift-reason');
    let server: UiServer | undefined;
    try {
      run(['init', '--root', root, '--name', 'alice', '--no-clients']);
      // An anchor into a repository the root does not mirror: unresolved, so in the queue.
      const vault = join(root, 'vaults', 'person', 'alice');
      mkdirSync(vault, { recursive: true });
      writeFileSync(
        join(vault, 'reconcile.md'),
        `---\ntitle: Reconcile\n---\n\n# Reconcile\n\n## Observations\n\n- [risk] Pending entries are settled by ${ANCHOR} #stated\n`,
      );
      sync(root);
      server = await startUi(root, 'person:alice');
      await open(page, server, '/review');
      await expect(heading(page, 'Review')).toBeVisible();
      const card = page.getByRole('article', { name: 'reconcile' });
      const reason = card.getByText(`unresolved ${ANCHOR}`, { exact: true });
      await expect(reason).toBeVisible();
      // Every line box of the reason, to its last character, is inside the card's padding.
      const out = await reason.evaluate((element) => {
        const card = element.closest('article');
        if (!card) return ['no card'];
        const box = card.getBoundingClientRect();
        const style = getComputedStyle(card);
        const left = box.left + parseFloat(style.borderLeftWidth) + parseFloat(style.paddingLeft);
        const right =
          box.right - parseFloat(style.borderRightWidth) - parseFloat(style.paddingRight);
        const range = document.createRange();
        range.selectNodeContents(element);
        const lines = [...range.getClientRects()];
        const outside = lines
          .filter((r) => r.left < left - 0.5 || r.right > right + 0.5)
          .map(
            (r) =>
              `${String(r.left)} to ${String(r.right)}, outside ${String(left)} to ${String(right)}`,
          );
        return lines.length > 1 ? outside : ['the reason is on one line'];
      });
      expect(out, 'parts of the reason outside its card').toEqual([]);
      await expect(reason).toBeInViewport({ ratio: 1 });
      // Neither the window nor the view scrolls sideways to show the rest.
      const spill = await page.evaluate(() => {
        const main = document.querySelector('#main');
        return [
          document.documentElement.scrollWidth - document.documentElement.clientWidth,
          (main?.scrollWidth ?? 0) - (main?.clientWidth ?? 0),
        ];
      });
      expect(spill).toEqual([0, 0]);
      await expect(
        page.getByRole('navigation', { name: 'Views' }).getByRole('link', { name: 'Review' }),
      ).toBeInViewport({ ratio: 0.95 });
      await expectAccessible(page, 'the Review inbox on a narrow display');
    } finally {
      await server?.stop();
      removeRoot(root);
    }
  });
});

test.describe('an empty root', () => {
  for (const width of [1280, 390]) {
    test(`by keyboard alone, from the first screen to Setup and back, at ${width}px`, async ({
      page,
    }) => {
      const root = tempRoot('first-setup');
      let server: UiServer | undefined;
      try {
        run(['init', '--root', root, '--name', 'alice', '--no-clients']);
        server = await startUi(root, 'person:alice');
        await page.setViewportSize({ width, height: 800 });
        await open(page, server, '/');
        await expect(heading(page, 'Welcome to Exograph')).toBeVisible();

        await tabTo(page, page.getByRole('button', { name: 'Connect a client' }));
        await page.keyboard.press('Enter');
        const connect = page.getByRole('dialog', { name: 'Connect a client' });
        await expect(connect).toBeVisible();
        await tabTo(page, connect.getByRole('button', { name: 'Open Setup' }));
        await expectAccessible(page, 'the way from first run to Setup');
        await page.keyboard.press('Enter');
        await expect(heading(page, 'Setup')).toBeFocused();
        expect(address(page)).toBe('/setup');

        // Still nothing to read, so Back is the first screen again, without the dialog.
        await page.goBack();
        await expect(heading(page, 'Welcome to Exograph')).toBeFocused();
        await expect(connect).toHaveCount(0);
        await page.keyboard.press('g');
        await page.keyboard.press('c');
        await expect(heading(page, 'Setup')).toBeFocused();
      } finally {
        await server?.stop();
        removeRoot(root);
      }
    });
  }
});
