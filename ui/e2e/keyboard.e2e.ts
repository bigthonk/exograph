// Keyboard only (design spec 4, 5, 6 and 7): the skip link, g-chords to every view with
// focus on its heading, the palette and the keyboard map with focus restored, the
// Character key shortcuts switch, and a visible focus ring on every stop.

import type { Page } from '@playwright/test';

import { expect, open, test } from './support/test.ts';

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
    // Some rows draw the ring on their first child (the atlas tree).
    const child = el.firstElementChild ? getComputedStyle(el.firstElementChild) : null;
    const pick =
      own.outlineStyle !== 'none' ? own : child && child.outlineStyle !== 'none' ? child : own;
    return { style: pick.outlineStyle, width: pick.outlineWidth, tag: el.tagName };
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
