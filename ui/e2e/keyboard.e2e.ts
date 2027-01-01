// Keyboard only (design spec 4, 5, 6 and 7): the skip link, g-chords to every view with
// focus on its heading, the palette and the keyboard map with focus restored, the
// Character key shortcuts switch, and a visible focus ring on every stop.

import type { Locator, Page } from '@playwright/test';

import { expect, open, test } from './support/classic.ts';

const VIEWS: Array<[string, string, string]> = [
  ['a', 'Atlas', '/atlas'],
  ['s', 'Search', '/search'],
  ['i', 'Inspector', '/inspect'],
  ['y', 'Activity', '/activity'],
  ['r', 'Review', '/review'],
  ['t', 'Status', '/status'],
];

/** The focused element's outline, as drawn. */
function ring(page: Page) {
  return page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    if (!el) return null;
    const own = getComputedStyle(el);
    // Some rows draw the ring on their first child (the atlas tree), and a search field
    // with a magnifier on the box around its input.
    const child = el.firstElementChild ? getComputedStyle(el.firstElementChild) : null;
    const box =
      el.tagName === 'INPUT' && el.parentElement ? getComputedStyle(el.parentElement) : null;
    const pick = [own, child, box].find((style) => style && style.outlineStyle !== 'none') ?? own;
    return { style: pick.outlineStyle, width: pick.outlineWidth, tag: el.tagName };
  });
}

const DRAWN = { style: 'solid', width: '2px' };

/**
 * The boxes in `form` that draw a ring, each with whether it has a border, holds the
 * magnifier and the input, and has room for the ring in every box that clips it.
 */
function boxesWithRing(form: Locator) {
  return form.evaluate((root) => {
    const inside = (a: DOMRect, b: DOMRect, by = 0) =>
      a.left - by >= b.left &&
      a.right + by <= b.right &&
      a.top - by >= b.top &&
      a.bottom + by <= b.bottom;
    const input = root.querySelector('input');
    const icon = root.querySelector('svg');
    if (!input || !icon) throw new Error('a magnifier and an input');
    return [root, ...root.querySelectorAll('*')].flatMap((el) => {
      const style = getComputedStyle(el);
      if (style.outlineStyle === 'none') return [];
      const rect = el.getBoundingClientRect();
      const reach = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
      let whole = inside(rect, new DOMRect(0, 0, innerWidth, innerHeight), reach);
      for (let up = el.parentElement; up; up = up.parentElement) {
        if (getComputedStyle(up).overflow === 'visible') continue;
        whole &&= inside(rect, up.getBoundingClientRect(), reach);
      }
      return [
        {
          style: style.outlineStyle,
          width: style.outlineWidth,
          offset: style.outlineOffset,
          bordered: style.borderStyle === 'solid' && parseFloat(style.borderWidth) > 0,
          holdsIcon: inside(icon.getBoundingClientRect(), rect),
          holdsInput: inside(input.getBoundingClientRect(), rect),
          whole,
        },
      ];
    });
  });
}

const ROUND_THE_FIELD = [
  { ...DRAWN, offset: '2px', bordered: true, holdsIcon: true, holdsInput: true, whole: true },
];

// Issue 646: the ring was drawn round the input alone, across the field's border.
for (const [device, viewport] of [
  ['a laptop', { width: 1440, height: 900 }],
  ['a phone', { width: 390, height: 844 }],
] as const) {
  test(`the ring of a search field goes round its whole box on ${device}`, async ({
    page,
    world,
  }) => {
    await page.setViewportSize(viewport);
    await open(page, world.alice, '/atlas');
    const main = page.getByRole('main');
    const onMap = main.getByRole('search', { name: 'Search notes on this map' });
    await expect(onMap).toBeVisible();
    expect(await boxesWithRing(onMap)).toEqual([]);
    await onMap.getByRole('textbox').click();
    await expect(onMap.getByRole('textbox')).toBeFocused();
    expect(await boxesWithRing(onMap)).toEqual(ROUND_THE_FIELD);

    // Search focuses its field as it opens, here from a click in the navigation.
    await page.getByRole('link', { name: 'Search', exact: true }).click();
    const field = page.getByRole('textbox', { name: 'Search notes, code and history' });
    await expect(field).toBeFocused();
    const form = main.getByRole('search').filter({ has: field });
    expect(await boxesWithRing(form)).toEqual(ROUND_THE_FIELD);
  });
}

test.describe('keyboard only', () => {
  test('the skip link is the first stop and lands on the content', async ({ page, world }) => {
    await open(page, world.alice, '/status');
    await page.locator('body').focus();
    await page.keyboard.press('Tab');
    const skip = page.getByRole('link', { name: 'Skip to content' });
    await expect(skip).toBeFocused();
    await expect(skip).toBeVisible();
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(/#main$/);
    await page.keyboard.press('Tab');
    const inMain = await page.evaluate(
      () => document.getElementById('main')?.contains(document.activeElement) ?? false,
    );
    expect(inMain).toBe(true);
  });

  test('g then a letter reaches every view and focuses its heading (Search: its field)', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/status');
    for (const [key, title, path] of VIEWS) {
      await page.locator('body').click({ position: { x: 1, y: 1 } });
      await page.keyboard.press('g');
      await page.keyboard.press(key);
      await expect(page).toHaveURL(new RegExp(`${path}(\\?|$)`));
      await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible();
      // Section 7: a route change focuses the view's h1. Section 8.2: Search, with no
      // query, focuses its field instead.
      const focused = page.locator(':focus');
      if (title === 'Search') {
        await expect(focused).toHaveAttribute('id', /.+/);
        expect(await focused.evaluate((el) => el.tagName)).toBe('INPUT');
        expect(await page.getByRole('main').locator(':focus').count()).toBe(1);
      } else {
        await expect(page.getByRole('heading', { level: 1, name: title })).toBeFocused();
        expect(await ring(page), `${title}: ring on its heading`).toMatchObject(DRAWN);
      }
      await expect(
        page.getByRole('navigation', { name: 'Views' }).getByRole('link', { name: title }),
      ).toHaveAttribute('aria-current', 'page');
    }
  });

  test('Cmd+K opens the palette over a text field, runs a command, and Escape restores focus', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/review');
    const opener = page.getByRole('link', { name: /^Defects/ });
    await opener.focus();
    await page.keyboard.press('ControlOrMeta+k');
    const input = page.getByRole('combobox', { name: 'Search commands, views and notes' });
    await expect(input).toBeFocused();
    await expect(page.getByRole('dialog', { name: 'Command palette' })).toBeVisible();
    // Tab stays in the dialog.
    await page.keyboard.press('Tab');
    await expect(input).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog', { name: 'Command palette' })).toHaveCount(0);
    await expect(opener).toBeFocused();
    // Run "Status" from the palette.
    await page.keyboard.press('ControlOrMeta+k');
    await input.fill('status');
    await expect(page.getByRole('option', { name: /Status/ }).first()).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await page.keyboard.press('Enter');
    await expect(page.getByRole('heading', { level: 1, name: 'Status' })).toBeFocused();
    // The same chord toggles the palette from inside the palette's own field.
    await page.keyboard.press('ControlOrMeta+k');
    await expect(input).toBeFocused();
    await page.keyboard.press('ControlOrMeta+k');
    await expect(input).toHaveCount(0);
    // And from a view's text field, while typing in it: the palette opens over it, and
    // Escape gives the field its focus and its text back.
    await open(page, world.alice, '/search');
    const field = page.getByRole('textbox', { name: 'Search notes, code and history' });
    await field.focus();
    await page.keyboard.type('kestrel');
    await page.keyboard.press('ControlOrMeta+k');
    await expect(input).toBeFocused();
    await page.keyboard.press('Escape');
    await expect(input).toHaveCount(0);
    await expect(field).toBeFocused();
    await expect(field).toHaveValue('kestrel');
  });

  test('? opens the keyboard map; its switch turns single-key shortcuts off and on', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/status');
    await page.getByRole('heading', { level: 1, name: 'Status' }).focus();
    await page.keyboard.press('?');
    const map = page.getByRole('dialog', { name: 'Keyboard map' });
    await expect(map).toBeVisible();
    const shortcuts = map.getByRole('switch', { name: 'Character key shortcuts' });
    await expect(shortcuts).toHaveAttribute('aria-checked', 'true');
    await shortcuts.press('Space');
    await expect(shortcuts).toHaveAttribute('aria-checked', 'false');
    await page.keyboard.press('Escape');
    await expect(map).toHaveCount(0);
    await expect
      .poll(() => page.evaluate(() => localStorage.getItem('exograph.shortcuts')))
      .toBe('off');
    // Off: g then a does nothing; ? does nothing; Cmd+K still works. The palette opening
    // is a key handled after them, so by then a chord that fired would have navigated.
    await page.getByRole('heading', { level: 1, name: 'Status' }).focus();
    await page.keyboard.press('g');
    await page.keyboard.press('a');
    await page.keyboard.press('?');
    await page.keyboard.press('ControlOrMeta+k');
    await expect(page.getByRole('dialog', { name: 'Command palette' })).toBeVisible();
    await expect(page).toHaveURL(/\/status/);
    await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toHaveCount(0);
    await expect(map).toHaveCount(0);
    await page.getByRole('combobox', { name: 'Search commands, views and notes' }).fill('keyboard');
    await page.keyboard.press('Enter');
    await expect(map).toBeVisible();
    await map.getByRole('switch', { name: 'Character key shortcuts' }).press('Space');
    await page.keyboard.press('Escape');
    await expect
      .poll(() => page.evaluate(() => localStorage.getItem('exograph.shortcuts')))
      .not.toBe('off');
    // On again: g then a goes to the Atlas.
    await page.getByRole('heading', { level: 1, name: 'Status' }).focus();
    await page.keyboard.press('g');
    await page.keyboard.press('a');
    await expect(page).toHaveURL(/\/atlas/);
  });

  test('every Tab stop in the frame and on each view shows the 2px focus ring', async ({
    page,
    world,
  }) => {
    for (const [, title, path] of VIEWS) {
      await open(page, world.alice, path);
      await expect(page.getByRole('heading', { level: 1, name: title })).toBeVisible();
      await page.locator('body').focus();
      // Every stop until Tab comes back round to one already seen (each element is marked
      // with its own number, so two buttons with one name are two stops).
      const seen = new Set<string>();
      for (let i = 0; i < 400; i++) {
        await page.keyboard.press('Tab');
        const r = await ring(page);
        if (!r || r.tag === 'BODY') break;
        const { id, key } = await page.evaluate(() => {
          const el = document.activeElement as HTMLElement | null;
          if (!el) return { id: '', key: '' };
          el.dataset['e2eTab'] ??= String(document.querySelectorAll('[data-e2e-tab]').length);
          return {
            id: el.dataset['e2eTab'],
            key: `${el.tagName}:${el.getAttribute('aria-label') ?? el.textContent.slice(0, 30)}`,
          };
        });
        if (seen.has(id)) break;
        seen.add(id);
        expect(r.style, `${title}: focus ring on ${key}`).not.toBe('none');
        expect(r.width, `${title}: focus ring width on ${key}`).toBe('2px');
      }
      expect(seen.size, `${title} has tab stops`).toBeGreaterThan(3);
    }
  });
});
