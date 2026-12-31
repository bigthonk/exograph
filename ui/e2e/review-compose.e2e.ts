// Human editing and curation (issue 34 M3; design spec 8.4 and 8.5): Review triage, and
// writes from the browser that land on disk as `#stated` lines under the person's own
// human author record, through `note_append` only.
//
// Issue 34: "Every UI write flows exclusively through `note_append` with verified human
// provenance (`kind: human`, `#stated`)."

import { createHash } from 'node:crypto';
import { writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Locator, Page } from '@playwright/test';

import { authorRecord, noteLines, stampOf, vaultDigest, writeLog } from './support/disk.ts';
import {
  call,
  identityTrust,
  issue,
  makeFixtureRoot,
  removeRoot,
  startForAgent,
  startUi,
} from './support/exograph.ts';
import type { UiServer } from './support/exograph.ts';
import { AI_LINES, DEFECT, HANDBOOK } from './support/vaults.ts';
import { expect, open, test } from './support/test.ts';

/** Picks a kind of evidence by its label, as a person clicks it. */
async function evidence(dialog: Locator, kind: string) {
  await dialog
    .getByRole('radiogroup', { name: 'Kind of evidence' })
    .locator('label')
    .filter({ hasText: new RegExp(`^${kind}$`) })
    .click();
  await expect(dialog.getByRole('radio', { name: kind })).toBeChecked();
}

/** The inbox card that holds `text`. */
function card(page: Page, text: string) {
  return page
    .getByRole('list', { name: 'Review inbox' })
    .getByRole('listitem')
    .filter({ hasText: text });
}

/**
 * The routes a page writes through. The composer calls `note_append`; the Review inbox
 * calls the triage routes, which append through `note_append` on the server (design spec
 * 8.4 and 8.5). Each answers a written line, under the same write rule.
 */
const WRITE_ROUTES = [
  '/api/note_append',
  '/api/review/accept',
  '/api/review/correct',
  '/api/review/dismiss',
];

/** What the page sent to open write sessions and to write, as the server saw it. */
interface Sessions {
  /** Ids `POST /api/session/new` answered. */
  opened: string[];
  /** Each write the page sent: its route and its `Exograph-Session` header. */
  writes: Array<{ route: string; session: string | undefined }>;
}

/** Watches the page's write sessions (design spec 8.4) from here on. */
function watchSessions(page: Page): Sessions {
  const seen: Sessions = { opened: [], writes: [] };
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (url.pathname !== '/api/session/new' || !response.ok()) return;
    response.json().then(
      (body: { session?: string }) => {
        if (body.session !== undefined) seen.opened.push(body.session);
      },
      () => undefined,
    );
  });
  page.on('request', (request) => {
    const route = new URL(request.url()).pathname;
    if (WRITE_ROUTES.includes(route)) {
      seen.writes.push({ route, session: request.headers()['exograph-session'] });
    }
  });
  return seen;
}

/**
 * Checks that the page sent the expected attempts through `route` in a session it opened for
 * the write, and that the session ended with the write: its id is now unknown to the
 * server.
 */
async function expectWriteSession(server: UiServer, seen: Sessions, route: string, attempts = 1) {
  const id = seen.writes[0]?.session ?? '';
  expect(id, 'the write was sent in a write session').toMatch(/^[0-9a-f]{32}$/);
  expect(seen.writes, 'the attempts the page sent, all in one session').toEqual(
    Array.from({ length: attempts }, () => ({ route, session: id })),
  );
  await expect
    .poll(() => seen.opened, { message: 'the session the page opened (POST /api/session/new)' })
    .toContain(id);
  const after = await server.api('status', {}, id);
  expect(after.status, 'the session ends with its write').toBe(404);
}

/** The marker of a line without a source, which names where its owner stated it. */
const unsourced = (where: string) => `(unsourced - owner fiat, ${where})`;

/**
 * Checks the one line the UI appended to a note's observations: what the person `wrote`,
 * `#stated`, stamped with alice's author id, whose record says a human wrote it through the
 * UI, and whose write log entry is a `note_append` of that line after the UI read the note.
 */
function expectHumanLine(
  root: string,
  vault: string,
  path: string,
  before: string[],
  wrote: { category: string; text: string; evidence: string; stale?: string[] },
  browsed: string[] = [],
  made = false,
) {
  const after = noteLines(root, vault, path);
  const added = after.filter((line) => !before.includes(line));
  expect(added, 'exactly one new line, and no line edited').toHaveLength(1);
  const line = added[0] ?? '';
  if (!made) {
    // Without its one occurrence, the note is as it was, line for line.
    const rest = [...after];
    rest.splice(rest.indexOf(line), 1);
    expect(rest, 'the rest of the note as it was').toEqual(before);
    const section = after.slice(after.indexOf('## Observations') + 1);
    const next = section.findIndex((l) => l.startsWith('## '));
    const own = section.slice(0, next < 0 ? undefined : next).filter((l) => l.startsWith('- ['));
    expect(own.at(-1), 'the last of the note’s observations').toBe(line);
  }
  const stamp = stampOf(line);
  expect(stamp?.name).toBe('alice');
  expect(line, 'the line holds what the person wrote').toBe(
    `- [${wrote.category}] ${wrote.text} #stated (by:alice@${stamp?.id ?? ''} ${stamp?.date ?? ''}) ${wrote.evidence} (${stamp?.date ?? ''})`,
  );
  const record = authorRecord(root, vault, stamp?.id ?? '');
  expect(record).toMatchObject({
    type: 'author',
    kind: 'human',
    actor: 'person:alice',
    chain: 'person:alice',
    identity_trust: identityTrust(),
  });
  expect(record['harness']).toMatch(/^exograph-ui /);
  expect(record['model']).toBeUndefined();
  const entry = writeLog(root, vault).find((e) => e.lines.includes(line));
  expect(entry, 'the write log holds the write').toBeDefined();
  expect(entry?.author).toBe(stamp?.id);
  expect(entry?.note).toBe(path);
  if (made) {
    // A note made by the write: the session looked it up, found nothing, and read nothing.
    expect(entry?.served.notes ?? [], 'the write session served no note').toEqual([]);
  } else {
    // A stale correction reads both versions in one session, in first-served order.
    const versions = wrote.stale ? [wrote.stale, before] : [before];
    const checksums = versions.map(
      (lines) => `sha256:${createHash('sha256').update(lines.join('\n')).digest('hex')}`,
    );
    expect(
      entry?.served.notes.filter((n) => n.path === path),
      'the write session read the note as it was before the write',
    ).toEqual(checksums.map((checksum) => ({ vault, path, checksum })));
  }
  for (const other of browsed) {
    expect(
      entry?.served.notes.map((n) => n.path),
      `the write session's read-set is its own, without ${other} the tab browsed`,
    ).not.toContain(other);
  }
  return line;
}

test.describe('Review triage', () => {
  const expectWithinBox = (
    outer: { x: number; y: number; width: number; height: number },
    inner: { x: number; y: number; width: number; height: number },
    label: string,
  ) => {
    expect(inner.width, `${label} has width`).toBeGreaterThan(0);
    expect(inner.height, `${label} has height`).toBeGreaterThan(0);
    expect(inner.y, `${label} top`).toBeGreaterThanOrEqual(outer.y - 1);
    expect(inner.y + inner.height, `${label} bottom`).toBeLessThanOrEqual(
      outer.y + outer.height + 1,
    );
    expect(inner.x, `${label} left`).toBeGreaterThanOrEqual(outer.x - 1);
    expect(inner.x + inner.width, `${label} right`).toBeLessThanOrEqual(outer.x + outer.width + 1);
  };

  const insideDialogAndViewport = async (page: Page, dialog: Locator, target: Locator) => {
    const vp = page.viewportSize();
    expect(vp).not.toBeNull();
    const d = await dialog.boundingBox();
    const b = await target.boundingBox();
    expect(d, 'dialog has layout bounds').not.toBeNull();
    expect(b, 'target has layout bounds').not.toBeNull();
    if (!vp || !d || !b) return;
    expectWithinBox(d, b, 'inside dialog');
    expectWithinBox({ x: 0, y: 0, width: vp.width, height: vp.height }, b, 'inside viewport');
    await expect(target).toBeInViewport({ ratio: 1 });
  };

  const insideContainerAndViewport = async (
    page: Page,
    container: Locator,
    dialog: Locator,
    target: Locator,
  ) => {
    const c = await container.boundingBox();
    const b = await target.boundingBox();
    expect(c, 'scroll container has layout bounds').not.toBeNull();
    expect(b, 'target has layout bounds').not.toBeNull();
    if (c && b) expectWithinBox(c, b, 'inside scroll container');
    await insideDialogAndViewport(page, dialog, target);
  };

  const wheelUntilWithin = async (page: Page, container: Locator, target: Locator) => {
    const box = await container.boundingBox();
    expect(box, 'scroll container has layout bounds').not.toBeNull();
    if (!box) return;
    const step = Math.max(24, Math.min(180, Math.floor(box.height * 0.4)));
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    for (let i = 0; i < 40; i += 1) {
      const vp = page.viewportSize();
      const c = await container.boundingBox();
      const b = await target.boundingBox();
      if (!vp || !c || !b || b.width <= 0 || b.height <= 0) return;
      const above = b.y < Math.max(c.y - 1, 0);
      const below = b.y + b.height > Math.min(c.y + c.height + 1, vp.height + 1);
      if (!above && !below) return;
      await page.mouse.wheel(0, above ? -step : step);
      await page.evaluate(() => new Promise((resolve) => requestAnimationFrame(resolve)));
    }
  };

  const waitForDialogSettled = async (dialog: Locator) => {
    await expect
      .poll(() =>
        dialog.evaluate((el) => el.getAnimations().every((a) => a.playState === 'finished')),
      )
      .toBe(true);
  };

  test('lists defects and unreviewed inferences of readable vaults, by queue, with j/k and Enter', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/review');
    const inbox = page.getByRole('list', { name: 'Review inbox' });
    await expect(card(page, DEFECT.line)).toBeVisible();
    await expect(card(page, AI_LINES.vendor)).toBeVisible();
    await expect(card(page, AI_LINES.train)).toBeVisible();
    // The label rule: Correct on a line with no provenance tag, Supersede on an AI guess.
    await expect(card(page, DEFECT.line).getByRole('button', { name: 'Correct' })).toBeVisible();
    await expect(
      card(page, AI_LINES.train).getByRole('button', { name: 'Supersede' }),
    ).toBeVisible();

    const queues = page.getByRole('navigation', { name: 'Review queues' });
    await queues.getByRole('link', { name: /^Defects/ }).click();
    await expect(page).toHaveURL(/\/review\?kind=defect/);
    await expect(inbox.getByRole('listitem')).toHaveCount(1);
    await expect(card(page, DEFECT.line)).toBeVisible();
    await queues.getByRole('link', { name: /^Unreviewed inferences/ }).click();
    await expect(page).toHaveURL(/kind=inference/);
    await expect(card(page, DEFECT.line)).toHaveCount(0);
    await expect(card(page, AI_LINES.train)).toBeVisible();

    // j and k move between items; Enter opens the focused item in the Inspector, on its line.
    await page.getByRole('heading', { level: 1, name: 'Review' }).focus();
    await page.keyboard.press('j');
    const focused = page.locator(':focus');
    await expect(focused).toHaveAttribute('href', /^\/inspect\?vault=.+&note=.+&line=[0-9a-f]+$/);
    const first = await focused.getAttribute('href');
    await page.keyboard.press('j');
    await expect(page.locator(':focus')).not.toHaveAttribute('href', first ?? '');
    await page.keyboard.press('k');
    await expect(page.locator(':focus')).toHaveAttribute('href', first ?? '');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(`${world.alice.origin}${first ?? ''}`);
    await expect(page.getByRole('heading', { level: 1, name: 'Inspector' })).toBeVisible();
  });

  test('triage dialogs align margins with the title, scroll in short windows, and keep Append in sight', async ({
    page,
    world,
  }) => {
    const expectMarginsMatchTitle = async (dialog: Locator, targets: Locator[]) => {
      await waitForDialogSettled(dialog);
      const d = await dialog.boundingBox();
      const titleInset = await dialog.getByRole('heading', { level: 2 }).evaluate((h2) => {
        const dialogRect = h2.closest('[role="dialog"]')?.getBoundingClientRect();
        const rect = h2.getBoundingClientRect();
        const padLeft = Number.parseFloat(getComputedStyle(h2).paddingLeft);
        return dialogRect ? rect.left + padLeft - dialogRect.left : 0;
      });
      expect(d).not.toBeNull();
      if (!d) return;
      expect(titleInset, 'title text has inner left margin').toBeGreaterThanOrEqual(20);
      for (const target of targets) {
        const b = await target.boundingBox();
        expect(b).not.toBeNull();
        if (!b) continue;
        expect(Math.abs(b.x - d.x - titleInset), 'left margin matches title').toBeLessThanOrEqual(
          1,
        );
        expect(d.x + d.width - (b.x + b.width), 'right margin is not flush').toBeGreaterThanOrEqual(
          16,
        );
      }
      const append = await dialog.getByRole('button', { name: 'Append' }).boundingBox();
      expect(append).not.toBeNull();
      if (!append) return;
      expect(
        d.x + d.width - (append.x + append.width),
        'Append right margin matches padding',
      ).toBeGreaterThanOrEqual(20);
      expect(
        d.y + d.height - (append.y + append.height),
        'Append bottom margin is not flush',
      ).toBeGreaterThanOrEqual(12);
    };

    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, world.alice, '/review');
    await expect(card(page, AI_LINES.vendor)).toBeVisible();

    // Desktop: inner margins match the title on all sides (not 1px from the border).
    await card(page, AI_LINES.vendor).getByRole('button', { name: 'Supersede' }).click();
    const dialog = page.getByRole('dialog');
    const text = dialog.getByRole('textbox', { name: /^Text/ });
    await expect(text).toBeVisible();
    await expectMarginsMatchTitle(dialog, [
      dialog.getByText(/Writing as/),
      text,
      dialog.getByRole('group', { name: 'Evidence' }),
    ]);
    await insideDialogAndViewport(page, dialog, dialog.getByRole('button', { name: 'Append' }));
    await insideDialogAndViewport(page, dialog, dialog.getByRole('button', { name: 'Cancel' }));
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog).toHaveCount(0);

    // Every reported short window (laptop, portrait phones, landscape phone): Endorse,
    // Supersede, Correct and Dismiss keep Append and Cancel completely in sight, and the
    // form body scrolls by wheel to reveal its bottom field inside the scroll container.
    const cases: Array<{
      viewport: { width: number; height: number };
      line: string;
      action: 'Endorse' | 'Supersede' | 'Correct' | 'Dismiss';
    }> = [
      { viewport: { width: 1366, height: 650 }, line: AI_LINES.vendor, action: 'Supersede' },
      { viewport: { width: 1280, height: 600 }, line: AI_LINES.train, action: 'Endorse' },
      { viewport: { width: 390, height: 664 }, line: AI_LINES.train, action: 'Endorse' },
      { viewport: { width: 375, height: 667 }, line: DEFECT.line, action: 'Correct' },
      { viewport: { width: 844, height: 390 }, line: AI_LINES.rollbacks, action: 'Dismiss' },
    ];

    for (const c of cases) {
      await page.setViewportSize(c.viewport);
      const actionButton = card(page, c.line).getByRole('button', { name: c.action });
      await actionButton.scrollIntoViewIfNeeded();
      await actionButton.click();
      await expect(text).toBeVisible();

      const append = dialog.getByRole('button', { name: 'Append' });
      const cancel = dialog.getByRole('button', { name: 'Cancel' });
      await insideDialogAndViewport(page, dialog, append);
      await insideDialogAndViewport(page, dialog, cancel);
      await expectMarginsMatchTitle(dialog, [dialog.getByText(/Writing as/), text]);

      const scroller = dialog.locator('.overflow-y-auto').first();
      const before = await scroller.evaluate((el) => ({
        scrollHeight: el.scrollHeight,
        clientHeight: el.clientHeight,
        scrollTop: el.scrollTop,
      }));
      expect(before.scrollHeight, `${c.action} body overflows and scrolls`).toBeGreaterThan(
        before.clientHeight,
      );
      const where = dialog.getByRole('textbox', { name: 'Where the owner stated it' });
      await wheelUntilWithin(page, scroller, where);
      await expect
        .poll(() => scroller.evaluate((el) => el.scrollTop), {
          message: `${c.action} body scrolled past initial scrollTop`,
        })
        .toBeGreaterThan(before.scrollTop);
      await insideContainerAndViewport(page, scroller, dialog, where);
      // Append stays pinned in sight even after scrolling the body.
      await insideDialogAndViewport(page, dialog, append);

      await cancel.click();
      await expect(dialog).toHaveCount(0);
    }

    // At 844x390, submitting by Ctrl+Enter from the Text field on a stale checksum moves
    // keyboard focus to the save error and brings it inside the scroll container's bounds.
    await page.setViewportSize({ width: 844, height: 390 });
    await page.route('**/api/review/accept', async (route) => {
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        body: JSON.stringify({
          error: { code: 'stale_checksum', message: 'the note changed' },
        }),
      });
    });
    try {
      const endorseBtn = card(page, AI_LINES.train).getByRole('button', { name: 'Endorse' });
      await endorseBtn.scrollIntoViewIfNeeded();
      await endorseBtn.click();
      await expect(text).toBeVisible();
      await waitForDialogSettled(dialog);
      const scroller = dialog.locator('.overflow-y-auto').first();
      const where = dialog.getByRole('textbox', { name: 'Where the owner stated it' });
      await wheelUntilWithin(page, scroller, where);
      await where.fill('release planning');
      await text.focus();
      await text.press('ControlOrMeta+Enter');
      const alert = dialog.getByRole('alert');
      await expect(alert).toContainText('Your text is kept; submit again.');
      await expect(alert.locator('..')).toBeFocused();
      await insideContainerAndViewport(page, scroller, dialog, alert);
      await dialog.getByRole('button', { name: 'Cancel' }).click();
      await expect(dialog).toHaveCount(0);
    } finally {
      await page.unroute('**/api/review/accept');
    }

    // At 844x390, a long draft failure error stays scrollable by keyboard alone (Tab + PageDown)
    // without trapping focus on Cancel.
    await page.route('**/api/review/draft', async (route) => {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({
          error: {
            code: 'internal',
            message: Array.from(
              { length: 24 },
              (_, i) => `Diagnostic detail line ${String(i + 1)} about the failed review draft.`,
            ).join(' '),
          },
        }),
      });
    });
    try {
      const endorseErr = card(page, AI_LINES.train).getByRole('button', { name: 'Endorse' });
      await endorseErr.scrollIntoViewIfNeeded();
      await endorseErr.click();
      const alert = dialog.getByRole('alert');
      await expect(alert).toContainText('Diagnostic detail line 24');
      await waitForDialogSettled(dialog);
      const body = dialog.getByRole('region', { name: 'Review draft' });
      await expect(body).toBeFocused();
      const errBefore = await body.evaluate((el) => ({
        scrollHeight: el.scrollHeight,
        clientHeight: el.clientHeight,
        scrollTop: el.scrollTop,
      }));
      expect(errBefore.scrollHeight, 'long draft error overflows body').toBeGreaterThan(
        errBefore.clientHeight,
      );
      await page.keyboard.press('PageDown');
      await expect
        .poll(() => body.evaluate((el) => el.scrollTop), {
          message: 'keyboard PageDown scrolls the draft error body',
        })
        .toBeGreaterThan(errBefore.scrollTop);
      await page.keyboard.press('Tab');
      const errCancel = dialog.getByRole('button', { name: 'Cancel' });
      await expect(errCancel).toBeFocused();
      await insideDialogAndViewport(page, dialog, errCancel);
      await page.keyboard.press('Enter');
      await expect(dialog).toHaveCount(0);
    } finally {
      await page.unroute('**/api/review/draft');
    }

    // At high zoom (e.g. 1280x600 at 400% -> 320x150 CSS px), the entire dialog scrolls
    // as one container so both form fields and Append stay reachable by wheel.
    await page.setViewportSize({ width: 320, height: 150 });
    const endorseZoom = card(page, AI_LINES.train).getByRole('button', { name: 'Endorse' });
    await endorseZoom.scrollIntoViewIfNeeded();
    await endorseZoom.click();
    await expect(text).toBeVisible();
    await waitForDialogSettled(dialog);
    const zoomBefore = await dialog.evaluate((el) => ({
      scrollHeight: el.scrollHeight,
      clientHeight: el.clientHeight,
      scrollTop: el.scrollTop,
    }));
    expect(zoomBefore.scrollHeight, 'zoomed dialog overflows and scrolls').toBeGreaterThan(
      zoomBefore.clientHeight,
    );
    const zoomWhere = dialog.getByRole('textbox', { name: 'Where the owner stated it' });
    await wheelUntilWithin(page, dialog, zoomWhere);
    await insideDialogAndViewport(page, dialog, zoomWhere);
    const zoomAppend = dialog.getByRole('button', { name: 'Append' });
    await wheelUntilWithin(page, dialog, zoomAppend);
    await expect
      .poll(() => dialog.evaluate((el) => el.scrollTop), {
        message: 'zoomed dialog scrolled past initial scrollTop',
      })
      .toBeGreaterThan(zoomBefore.scrollTop);
    await insideDialogAndViewport(page, dialog, zoomAppend);
    await dialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(dialog).toHaveCount(0);
  });

  test('dialogs stay reachable by sight or wheel in a short window', async ({ page, world }) => {
    await page.setViewportSize({ width: 844, height: 390 });

    const reachButton = async (dialog: Locator, button: Locator) => {
      await waitForDialogSettled(dialog);
      const scroller = button.locator(
        'xpath=ancestor::*[contains(concat(" ", normalize-space(@class), " "), " overflow-y-auto ") and not(@role="dialog")][1]',
      );
      if ((await scroller.count()) > 0) {
        const before = await scroller.evaluate((el) => ({
          scrollTop: el.scrollTop,
        }));
        const vp = page.viewportSize();
        const c = await scroller.boundingBox();
        const b = await button.boundingBox();
        const alreadyVisible =
          vp !== null &&
          c !== null &&
          b !== null &&
          b.width > 0 &&
          b.height > 0 &&
          b.y >= Math.max(c.y - 1, 0) &&
          b.y + b.height <= Math.min(c.y + c.height + 1, vp.height + 1);
        if (!alreadyVisible) {
          await wheelUntilWithin(page, scroller, button);
          await expect
            .poll(() => scroller.evaluate((el) => el.scrollTop), {
              message: 'overflowing dialog scrolled past initial scrollTop',
            })
            .not.toBe(before.scrollTop);
        }
        await insideContainerAndViewport(page, scroller, dialog, button);
        return;
      }
      await insideDialogAndViewport(page, dialog, button);
    };

    // Add a memory (QuickCapture): Save stays in sight.
    await open(page, world.alice, '/review');
    await page.getByRole('banner').getByRole('button', { name: 'Add a memory' }).click();
    const addDialog = page.getByRole('dialog', { name: 'Add a memory' });
    await expect(addDialog).toBeVisible();
    await reachButton(addDialog, addDialog.getByRole('button', { name: 'Save' }));
    await addDialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(addDialog).toHaveCount(0);

    // Keyboard map: Close is reachable by wheel inside its scroll container.
    await page.getByRole('banner').getByRole('button', { name: 'Keyboard map' }).click();
    const mapDialog = page.getByRole('dialog', { name: 'Keyboard map' });
    await expect(mapDialog).toBeVisible();
    await reachButton(mapDialog, mapDialog.getByRole('button', { name: 'Close' }));
    await mapDialog.getByRole('button', { name: 'Close' }).click();
    await expect(mapDialog).toHaveCount(0);

    // New observation (Composer) from Inspector: Append stays in sight.
    await open(page, world.alice, `/inspect?vault=org&note=${encodeURIComponent(DEFECT.path)}`);
    await expect(page.getByRole('listbox').first()).toBeVisible();
    await page.getByRole('heading', { level: 1, name: 'Inspector' }).focus();
    await page.keyboard.press('n');
    const composeDialog = page.getByRole('dialog', { name: 'New observation' });
    await expect(composeDialog).toBeVisible();
    await reachButton(composeDialog, composeDialog.getByRole('button', { name: 'Append' }));
    await composeDialog.getByRole('button', { name: 'Cancel' }).click();
    await expect(composeDialog).toHaveCount(0);
  });
});

/**
 * A root of its own for each writing test, with alice's `exograph ui`: the writes change
 * the review queues and the notes, which the other journeys read from the shared root.
 */
const writes = test.extend<{ desk: { root: string; alice: UiServer } }>({
  // eslint-disable-next-line no-empty-pattern -- Playwright requires the object pattern.
  desk: async ({}, use, testInfo) => {
    const root = makeFixtureRoot(`write${testInfo.workerIndex}`, { atlasNotes: 3 });
    try {
      const alice = await startUi(root, 'person:alice');
      try {
        await use({ root, alice });
      } finally {
        await alice.stop();
      }
    } finally {
      removeRoot(root);
    }
  },
});

test.describe('human writes from the browser', () => {
  for (const [action, line, vault, path, route] of [
    ['Supersede', AI_LINES.vendor, 'person/alice', 'vendor-shortlist.md', 'correct'],
    ['Correct', DEFECT.line, DEFECT.vault, DEFECT.path, 'correct'],
    ['Endorse', AI_LINES.train, 'org', 'handbook/release-train.md', 'accept'],
    ['Dismiss', AI_LINES.rollbacks, 'org', 'handbook/release-train.md', 'dismiss'],
  ] as const) {
    for (const when of ['before editing', 'on restart'] as const) {
      writes(
        `Review reports the lost ${action} draft when root identity is missing ${when}`,
        async ({ page, desk }) => {
          const marker = join(desk.root, '.exograph-root-id');
          if (when === 'before editing') writeFileSync(marker, '');
          await open(page, desk.alice, '/review');
          await card(page, line).getByRole('button', { name: action }).click();
          const dialog = page.getByRole('dialog');
          const text = dialog.getByRole('textbox', { name: /^Text/ });
          const words = `${await text.inputValue()} Private edit.`;
          await text.fill(words);
          await dialog.getByLabel('Where the owner stated it').fill('Private evidence');
          await desk.alice.stop();
          await dialog.getByRole('button', { name: 'Append' }).click();
          const alert = dialog.getByRole('alert');
          await expect(alert).toBeVisible();
          if (when === 'before editing') {
            await expect(alert).not.toContainText('Your draft is kept');
            await expect(alert).toContainText('Copy your text');
          } else {
            await expect(alert).toContainText('Your draft is kept');
            writeFileSync(marker, '');
          }
          await expect(text).toHaveValue(words);
          const sessions = watchSessions(page);
          const next = await startUi(desk.root, 'person:alice', new URL(desk.alice.origin).port);
          try {
            if (identityTrust() === 'local') {
              await expect(page.getByLabel('Token')).toBeVisible();
              await expect(page.getByText(/Private edit|Private evidence/)).toHaveCount(0);
              if (when === 'before editing') {
                await expect(page.getByText(/To recover your draft/)).toHaveCount(0);
                await expect(page.getByText(/Your draft was discarded/)).toBeVisible();
              } else {
                await expect(page.getByText(/To recover your draft/)).toContainText(
                  'cannot verify the memory root',
                );
              }
              await page.getByLabel('Token').fill(next.link());
              await page.getByRole('button', { name: 'Sign in' }).click();
            } else {
              await page.evaluate((hash) => {
                window.location.replace(hash);
              }, new URL(next.link()).hash);
            }
            await expect(page.getByRole('list', { name: 'Review inbox' })).toBeVisible();
            await expect(page.getByText(/Your draft was discarded/)).toBeVisible();
            await expect(page.getByText(/Private edit|Private evidence/)).toHaveCount(0);
            await expect(dialog).toHaveCount(0);
            expect(sessions.opened).toHaveLength(0);
            expect(sessions.writes).toHaveLength(0);
          } finally {
            await next.stop();
          }
        },
      );
    }

    writes(`Review keeps the ${action} draft through a server restart`, async ({ page, desk }) => {
      const before = noteLines(desk.root, vault, path);
      await open(page, desk.alice, '/status');
      await page
        .getByRole('link', { name: /^Review/ })
        .first()
        .click();
      await card(page, line).getByRole('button', { name: action }).click();
      const dialog = page.getByRole('dialog', { name: new RegExp(`^${action} line`) });
      const text = dialog.getByRole('textbox', { name: /^Text/ });
      const where = dialog.getByLabel('Where the owner stated it');
      const append = dialog.getByRole('button', { name: 'Append' });
      const correction = `${await text.inputValue()} Discussed on Friday.`;
      await text.fill(correction);
      const source = dialog.getByRole('checkbox', { name: /Vendor call 2026-12-04/ });
      if (action === 'Supersede') {
        await source.check();
        await dialog.getByRole('radio', { name: 'Unsourced' }).check();
      }
      await where.fill('planning call');
      await desk.alice.stop();
      await append.click();
      await expect(dialog.getByRole('alert')).toContainText('Your draft is kept');
      const sessions = watchSessions(page);
      const next = await startUi(desk.root, 'person:alice', new URL(desk.alice.origin).port);
      try {
        if (identityTrust() === 'local') {
          await expect(page.getByText(/To recover your draft/)).toBeVisible();
          await page.getByLabel('Token').fill(next.link());
          await page.getByRole('button', { name: 'Sign in' }).click();
        } else {
          // The old hosted credential still works. Change only the sign-in fragment.
          await page.evaluate((hash) => {
            window.location.replace(hash);
          }, new URL(next.link()).hash);
        }
        await expect(dialog.getByText(/Draft restored/)).toBeVisible();
        await expect(text).toHaveValue(correction);
        await expect(where).toHaveValue('planning call');
        if (action === 'Supersede') {
          await expect(source).not.toBeChecked();
          await expect(dialog.getByText(/Draft restored/)).toContainText('Vendor call 2026-12-04');
        }
        await page.goBack();
        await expect(page).toHaveURL(/\/status$/);
        await expect(text).toHaveValue(correction);
        await page.goForward();
        await expect(page).toHaveURL(/\/review$/);
        await expect(where).toHaveValue('planning call');
        if (action === 'Dismiss') {
          // Finish away from Review. Returning must fetch a fresh inbox even before sync.
          await page.goBack();
          await expect(page).toHaveURL(/\/status$/);
        }
        expect(sessions.writes).toHaveLength(0);
        await append.click();
        if (action === 'Dismiss') {
          await expect(dialog).toHaveCount(0);
          await page.goForward();
          await expect(page.getByRole('list', { name: 'Review inbox' })).toBeVisible();
          await expect(card(page, line)).toHaveCount(0);
        } else {
          await expect(page.getByText(/^Appended 1 line to /)).toBeAttached();
        }
        if (route === 'correct') await expect(page).toHaveURL(/[?&]correction=[0-9a-f]+/);
        await expectWriteSession(next, sessions, `/api/review/${route}`);
        expectHumanLine(desk.root, vault, path, before, {
          category: route === 'correct' ? 'supersedes' : 'endorsed',
          text: correction,
          evidence: unsourced('planning call'),
        });
        await expect(card(page, line)).toHaveCount(0, { timeout: 20_000 });
      } finally {
        await next.stop();
      }
    });
  }

  writes(
    'Supersede on an AI #inferred line appends one #stated [supersedes] line under alice',
    async ({ page, desk }) => {
      const vault = 'person/alice';
      const path = 'vendor-shortlist.md';
      const before = noteLines(desk.root, vault, path);
      const original = before.find((l) => l.includes(AI_LINES.vendor)) ?? '';
      expect(original).toContain('#inferred');

      const sessions = watchSessions(page);
      await open(page, desk.alice, '/review?kind=inference');
      await card(page, AI_LINES.vendor).getByRole('button', { name: 'Supersede' }).click();
      const dialog = page.getByRole('dialog');
      await expect(dialog).toBeVisible();
      await expect(dialog).toContainText('Writing as person:alice');
      // The draft names the line it replaces, and the original's source is offered unchecked.
      const text = dialog.getByRole('textbox', { name: /^Text/ });
      await expect(text).toHaveValue(/\[\[Vendor shortlist#\^[0-9a-f]{12}\]\]/);
      const pointer =
        /\[\[Vendor shortlist#\^[0-9a-f]{12}\]\]/.exec(await text.inputValue())?.[0] ?? '';
      const source = dialog.getByRole('checkbox', { name: /Vendor call 2026-12-04/ });
      await expect(source).not.toBeChecked();
      await source.check();
      const correction = `Kestrelquill is the second cheapest, per the call ${pointer}`;
      await text.fill(correction);
      await text.press('ControlOrMeta+Enter');
      await expect(dialog).toHaveCount(0);
      await expect(page.getByText('Appended 1 line to Vendor shortlist.')).toBeAttached();

      expectHumanLine(desk.root, vault, path, before, {
        category: 'supersedes',
        text: correction,
        evidence: 'src:[[Vendor call 2026-12-04]]',
      });
      await expectWriteSession(desk.alice, sessions, '/api/review/correct');
      // The original stays, and leaves the queue once the index has the pointer.
      expect(noteLines(desk.root, vault, path)).toContain(original);
      await expect(card(page, AI_LINES.vendor)).toHaveCount(0, { timeout: 20_000 });
    },
  );

  writes(
    'Correct on a line with no provenance tag, with an unsourced marker, by keyboard',
    async ({ page, desk }) => {
      const before = noteLines(desk.root, DEFECT.vault, DEFECT.path);
      const sessions = watchSessions(page);
      await open(page, desk.alice, '/review?kind=defect');
      await card(page, DEFECT.line).getByRole('button', { name: 'Correct' }).focus();
      await page.keyboard.press('Enter');
      const dialog = page.getByRole('dialog');
      await expect(dialog).toBeVisible();
      const append = dialog.getByRole('button', { name: 'Append' });
      const draft = await dialog.getByRole('textbox', { name: /^Text/ }).inputValue();
      expect(draft).toMatch(/\[\[On-call rota#\^[0-9a-f]{12}\]\]$/);
      // No evidence yet: Append stays aria-disabled, with its reason, and in the tab order.
      await expect(append).toHaveAttribute('aria-disabled', 'true');
      await dialog.getByRole('radio', { name: 'Unsourced' }).focus();
      await page.keyboard.press('Space');
      await expect(dialog.getByRole('radio', { name: 'Unsourced' })).toBeChecked();
      await page.keyboard.press('Tab');
      await expect(
        dialog.getByRole('textbox', { name: 'Where the owner stated it' }),
      ).toBeFocused();
      await page.keyboard.type('on-call handover, 2026-12-21');
      await page.keyboard.press('ControlOrMeta+Enter');
      await expect(dialog).toHaveCount(0);
      expectHumanLine(desk.root, DEFECT.vault, DEFECT.path, before, {
        category: 'supersedes',
        text: draft,
        evidence: unsourced('on-call handover, 2026-12-21'),
      });
      // It was that line: it leaves the queue.
      await expect(card(page, DEFECT.line)).toHaveCount(0, { timeout: 20_000 });
      await expectWriteSession(desk.alice, sessions, '/api/review/correct');
    },
  );

  writes(
    'a stale Review correction keeps the draft and waits for confirmation before writing',
    async ({ page, desk }) => {
      const { root, alice } = desk;
      const { vault, path: note } = DEFECT;
      const sessions = watchSessions(page);
      await open(page, alice, '/review?kind=defect');
      await card(page, DEFECT.line).getByRole('button', { name: 'Correct' }).click();
      const dialog = page.getByRole('dialog');
      const text = dialog.getByRole('textbox', { name: /^Text/ });
      await expect(text).toHaveValue(/\[\[On-call rota#\^[0-9a-f]{12}\]\]$/);
      const draft = (await text.inputValue()).replace(
        DEFECT.line,
        'The staging cluster restarts weekly',
      );
      expect(draft).toContain('weekly');
      await text.fill(draft);
      await expect(dialog.getByRole('radio', { name: 'Unsourced' })).toBeChecked();
      const where = 'on-call handover';
      await dialog.getByRole('textbox', { name: 'Where the owner stated it' }).fill(where);
      const append = dialog.getByRole('button', { name: 'Append' });
      await expect(append).toBeEnabled();

      // Another process appends to the note without touching the line under review.
      const stale = noteLines(root, vault, note);
      const who = ['--as', 'person:alice'];
      const read = call(root, who, 'read', { vault, note }) as { loc: { checksum: string } };
      const change = 'The new rota starts on Monday';
      call(root, who, 'note_append', {
        vault,
        note,
        expected_checksum: read.loc.checksum,
        observations: [{ category: 'fact', text: change, provenance: 'stated', unsourced: where }],
      });
      const before = noteLines(root, vault, note);
      expect(before.join('\n')).toContain(change);
      const files = vaultDigest(root);
      const refused = page.waitForResponse(
        (r) => new URL(r.url()).pathname === '/api/review/correct',
      );
      const refreshed = page.waitForResponse(
        (r) => new URL(r.url()).pathname === '/api/review/draft',
      );
      const [response, next] = await Promise.all([refused, refreshed, append.click()]);
      expect(response.status()).toBe(409);
      expect(await response.json()).toMatchObject({ error: { code: 'stale_checksum' } });
      expect(next.request().headers()['exograph-session']).toBe(sessions.writes[0]?.session);
      expect(await next.json()).toMatchObject({
        expected_checksum: `sha256:${createHash('sha256').update(before.join('\n')).digest('hex')}`,
      });
      await expect(dialog.getByRole('alert')).toContainText(
        'The note changed since this draft. Your text is kept; submit again.',
      );
      await expect(text).toHaveValue(draft);
      expect(vaultDigest(root)).toEqual(files);
      expect(sessions.writes).toHaveLength(1);

      await append.click();
      await expect(dialog).toHaveCount(0);
      expectHumanLine(root, vault, note, before, {
        category: 'supersedes',
        text: draft,
        evidence: unsourced(where),
        stale,
      });
      await expectWriteSession(alice, sessions, '/api/review/correct', 2);
    },
  );

  writes(
    'Endorse on an AI #hunch line appends a #stated [endorsed] line',
    async ({ page, desk }) => {
      const path = 'handbook/release-train.md';
      const before = noteLines(desk.root, 'org', path);
      const sessions = watchSessions(page);
      await open(page, desk.alice, '/review?kind=inference');
      await card(page, AI_LINES.train).getByRole('button', { name: 'Endorse' }).click();
      const dialog = page.getByRole('dialog', { name: /^Endorse line [0-9a-f]{12}$/ });
      await expect(dialog).toContainText('Writing as person:alice');
      const text = dialog.getByRole('textbox', { name: 'Text' });
      await expect(text).toHaveValue(/^Accepted \[\[Release train#\^[0-9a-f]{12}\]\]/);
      const draft = await text.inputValue();
      await expect(dialog.getByRole('radio', { name: 'Unsourced' })).toBeChecked();
      await dialog
        .getByRole('textbox', { name: 'Where the owner stated it' })
        .fill('release planning, 2026-12-21');
      await dialog.getByRole('button', { name: 'Append' }).click();
      await expect(dialog).toHaveCount(0);
      expectHumanLine(desk.root, 'org', path, before, {
        category: 'endorsed',
        text: draft,
        evidence: unsourced('release planning, 2026-12-21'),
      });
      // It was that line: it leaves the queue, and the note's other guess stays in it.
      await expect(card(page, AI_LINES.train)).toHaveCount(0, { timeout: 20_000 });
      await expect(card(page, AI_LINES.rollbacks)).toBeVisible();
      await expectWriteSession(desk.alice, sessions, '/api/review/accept');
    },
  );

  writes(
    'Dismiss on an AI #inferred line appends a #stated [endorsed] line that records it',
    async ({ page, desk }) => {
      const path = 'handbook/release-train.md';
      const before = noteLines(desk.root, 'org', path);
      const sessions = watchSessions(page);
      await open(page, desk.alice, '/review?kind=inference');
      await card(page, AI_LINES.rollbacks).getByRole('button', { name: 'Dismiss' }).click();
      const dialog = page.getByRole('dialog', { name: /^Dismiss line [0-9a-f]{12}$/ });
      const text = dialog.getByRole('textbox', { name: 'Text' });
      await expect(text).toHaveValue(/^Dismissed \[\[Release train#\^[0-9a-f]{12}\]\]/);
      const draft = await text.inputValue();
      await dialog
        .getByRole('textbox', { name: 'Where the owner stated it' })
        .fill('release review, 2026-12-21');
      await dialog
        .getByRole('textbox', { name: 'Where the owner stated it' })
        .press('ControlOrMeta+Enter');
      await expect(dialog).toHaveCount(0);
      expectHumanLine(desk.root, 'org', path, before, {
        category: 'endorsed',
        text: draft,
        evidence: unsourced('release review, 2026-12-21'),
      });
      await expectWriteSession(desk.alice, sessions, '/api/review/dismiss');
      await expect(card(page, AI_LINES.rollbacks)).toHaveCount(0, { timeout: 20_000 });
    },
  );

  writes(
    'New observation from the Inspector, by keyboard: one #stated line on disk under alice',
    async ({ page, desk }) => {
      const before = noteLines(desk.root, DEFECT.vault, DEFECT.path);
      const sessions = watchSessions(page);
      // The tab reads another note first, in its browse session; the write's read-set
      // must not hold it.
      await open(page, desk.alice, `/inspect?vault=org&note=${encodeURIComponent(HANDBOOK.path)}`);
      await expect(page.getByRole('listbox').first()).toContainText(HANDBOOK.line);
      await page.goto(
        desk.alice.link(`/inspect?vault=org&note=${encodeURIComponent(DEFECT.path)}`),
      );
      await expect(page.getByRole('listbox').first()).toBeVisible();
      await page.getByRole('heading', { level: 1, name: 'Inspector' }).focus();
      await page.keyboard.press('n');
      const dialog = page.getByRole('dialog', { name: 'New observation' });
      await expect(dialog).toBeVisible();
      await expect(dialog).toContainText('Writing as person:alice');
      await dialog.getByRole('combobox', { name: 'Category' }).fill('fact');
      await dialog.getByRole('textbox', { name: /^Text/ }).fill('The rota handover is at nine');
      await evidence(dialog, 'Unsourced');
      await dialog
        .getByRole('textbox', { name: 'Where the owner stated it' })
        .fill('on-call handover, 2026-12-21');
      await page.keyboard.press('ControlOrMeta+Enter');
      await expect(dialog).toHaveCount(0);
      const wrote = {
        category: 'fact',
        text: 'The rota handover is at nine',
        evidence: unsourced('on-call handover, 2026-12-21'),
      };
      expectHumanLine(desk.root, DEFECT.vault, DEFECT.path, before, wrote, [HANDBOOK.path]);
      await expectWriteSession(desk.alice, sessions, '/api/note_append');
      // The page shows the new line, provisionally, until the index has it.
      await expect(page.getByRole('listbox').first()).toContainText('The rota handover is at nine');
    },
  );

  writes(
    'New note from the palette, by keyboard: a note made on disk under alice, opened on its line',
    async ({ page, desk }) => {
      const path = 'decisions/palette-notes.md';
      const sessions = watchSessions(page);
      await open(page, desk.alice, '/atlas');
      await page.keyboard.press('ControlOrMeta+k');
      await page.keyboard.type('New note');
      await page.keyboard.press('Enter');
      const dialog = page.getByRole('dialog', { name: 'New observation' });
      await expect(dialog).toBeVisible();
      await expect(dialog).toContainText('Writing as person:alice');
      // The person's own vault first; a path that does not exist yet makes a new note.
      await expect(dialog.getByRole('combobox', { name: 'Vault' })).toHaveValue('person/alice');
      // Focus moved into the dialog across the change of view, on the note's path
      // (spec 7): typed there by keyboard.
      const noteField = dialog.getByRole('textbox', { name: 'Note' });
      await expect(noteField).toBeFocused();
      await page.keyboard.type(path);
      await expect(noteField).toHaveValue(path);
      const title = dialog.getByRole('textbox', { name: 'Title' });
      await expect(title).toBeEnabled();
      await title.fill('Palette notes');
      await dialog.getByRole('combobox', { name: 'Category' }).fill('decision');
      await dialog.getByRole('textbox', { name: /^Text/ }).fill('New notes start from the palette');
      await evidence(dialog, 'Unsourced');
      await dialog
        .getByRole('textbox', { name: 'Where the owner stated it' })
        .fill('design review, 2026-12-21');
      await page.keyboard.press('ControlOrMeta+Enter');
      await expect(dialog).toHaveCount(0);
      // The Inspector opens the new note on its line.
      await expect(page).toHaveURL(
        /\/inspect\?vault=person%2Falice&note=decisions%2Fpalette-notes\.md/,
      );
      const lines = page.getByRole('listbox').first();
      await expect(lines).toContainText('New notes start from the palette');
      await expect(lines).toBeFocused();
      const made = noteLines(desk.root, 'person/alice', path);
      expect(made).toContain('title: Palette notes');
      // A new note: its frontmatter and headings, and one observation line.
      const frame = made.filter((l) => !l.startsWith('- ['));
      const wrote = {
        category: 'decision',
        text: 'New notes start from the palette',
        evidence: unsourced('design review, 2026-12-21'),
      };
      expectHumanLine(desk.root, 'person/alice', path, frame, wrote, [], true);
      await expectWriteSession(desk.alice, sessions, '/api/note_append');
    },
  );
});

test.describe('the write rule on the server', () => {
  test('refuses a write the UI must never make: another provenance, or an agent', async () => {
    const root = makeFixtureRoot('refuse', { atlasNotes: 3 });
    const before = vaultDigest(root);
    const servers: { stop(): Promise<void> }[] = [];
    try {
      const alice = await startUi(root, 'person:alice');
      servers.push(alice);
      const hosted = await startForAgent(root, alice);
      servers.push(hosted);
      const guess = {
        vault: 'person/alice',
        note: 'guess.md',
        title: 'Guess',
        observations: [
          { category: 'fact', text: 'A guess', provenance: 'inferred', unsourced: 'nowhere' },
        ],
      };
      const asPerson = await alice.api('note_append', guess);
      expect(asPerson.status).toBe(400);
      expect(JSON.stringify(asPerson.body)).toContain('observations[0].provenance');
      // An agent for alice: a chain MCP lets write in her vault, which the UI's rule refuses.
      const agentToken = issue(root, 'agent:alice-assistant', 'person:alice');
      const asAgent = await fetch(`${hosted.origin}/api/note_append`, {
        method: 'POST',
        headers: { authorization: `Bearer ${agentToken}`, 'content-type': 'application/json' },
        body: JSON.stringify({
          ...guess,
          observations: [{ ...guess.observations[0], provenance: 'stated' }],
        }),
      });
      expect(asAgent.status).toBe(403);
      expect(await asAgent.text()).toContain('the UI writes only as a person');
      expect(vaultDigest(root), 'nothing was written').toEqual(before);
    } finally {
      await Promise.all(servers.map((server) => server.stop()));
      removeRoot(root);
    }
  });
});
