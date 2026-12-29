// Choosing a line leaves it where it is (issue 1518). The status of the chosen line used to
// be put above the note, so the list moved down under the pointer by the height of the
// status: 188 px for a plain line at 1440x900, 486 px for a line with two replacements,
// which left it behind the date bar. Here the top of the line is read at every frame from
// before the choice until its status and its lineage are drawn, in the windows of that
// report, and the status has to be in sight wherever the note is scrolled to.

import type { Locator, Page } from '@playwright/test';

import { type UiServer, call, removeRoot, run, startUi, tempRoot } from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/test.ts';

const VAULT = 'person/alice';
const AS = ['--as', 'person:alice'];
const SHOWN = { timeout: 30_000 };

const PLAIN = [
  'The desk opens at nine.',
  'The desk closes at five.',
  'Visitors sign in at the door.',
  'Parcels go to the back room.',
] as const;
const MONDAY = 'Lunch is on Monday.';
const TUESDAY = 'Lunch is on Tuesday.';
const FRIDAY = 'Lunch is on Friday.';
const ORIGINAL = 'Keep audit logs for 30 days.';
const LATEST = 'Keep audit logs for 180 days.';
const rule = (n: number) => `Rule ${String(n)} of the house holds.`;

const WIDE = [
  { width: 1440, height: 900 },
  { width: 1366, height: 768 },
] as const;
const NARROW = [
  { width: 800, height: 900 },
  { width: 390, height: 844 },
] as const;

interface Written {
  checksum: string;
  written: { line_id: string }[];
}

const href = (note: string, line?: string) =>
  `/inspect?${new URLSearchParams({ vault: VAULT, note, ...(line ? { line } : {}) }).toString()}`;

const lines = (page: Page) => page.getByRole('listbox').first();
const line = (page: Page, text: string) => lines(page).getByRole('option', { name: text });
const statuses = (page: Page) => page.getByRole('region', { name: 'Line status' });
const panel = (page: Page) => page.getByRole('complementary', { name: 'Why this line' });
const drawer = (page: Page) => page.getByRole('dialog', { name: 'Why this line' });

/** The top of `row` in the window once two consecutive polls agree. */
async function topOf(row: Locator): Promise<number> {
  let last = Number.NaN;
  await expect(async () => {
    const top = (await row.boundingBox())?.y ?? Number.NaN;
    const same = top === last;
    last = top;
    expect(same, 'the line has come to rest').toBe(true);
  }).toPass(SHOWN);
  return last;
}

/**
 * Reads the top of `row` at every frame from now on. The function it answers stops the
 * reading, two frames later, and gives every top seen.
 */
async function watchTop(row: Locator): Promise<() => Promise<number[]>> {
  await row.evaluate((el) => {
    const seen = { tops: [] as number[], on: true };
    (window as unknown as { seen1518: typeof seen }).seen1518 = seen;
    const frame = () => {
      seen.tops.push(el.isConnected ? el.getBoundingClientRect().top : Number.NaN);
      if (seen.on) requestAnimationFrame(frame);
    };
    frame();
  });
  return () =>
    row.page().evaluate(
      () =>
        new Promise<number[]>((resolve) => {
          const { seen1518: seen } = window as unknown as {
            seen1518: { tops: number[]; on: boolean };
          };
          requestAnimationFrame(() => {
            requestAnimationFrame(() => {
              seen.on = false;
              resolve(seen.tops);
            });
          });
        }),
    );
}

/** Every top seen is the one before the choice: the line never moved, not for a frame. */
function expectUnmoved(tops: number[], before: number, what: string) {
  expect(tops.length, `${what}: frames were read`).toBeGreaterThan(2);
  const moved = [...new Set(tops)].filter((top) => top !== before);
  expect(moved, `${what}: tops other than ${String(before)} px`).toEqual([]);
  test.info().annotations.push({
    type: 'line top',
    description: `${what}: ${String(before)} px in ${String(tops.length)} frames`,
  });
}

/** What is drawn at the middle of `part` is `part`: in the window, with nothing over it. */
async function expectInSight(part: Locator, what: string) {
  await expect(part, what).toBeInViewport({ ratio: 1 });
  const uncovered = await part.evaluate((el) => {
    const box = el.getBoundingClientRect();
    const at = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
    return at !== null && (at === el || el.contains(at));
  });
  expect(uncovered, `${what}: nothing lies over it`).toBe(true);
}

/** Waits for the one status on the page to be `state`, wherever it is shown. */
async function statusIs(page: Page, state: string, what: string) {
  await expect(statuses(page), what).toHaveCount(1, SHOWN);
  await expect(statuses(page), what).toHaveAttribute('data-current-state', state, SHOWN);
}

/** The one status on the page is in `holder`, in `state`, with its badge in sight. */
async function expectStatus(page: Page, holder: Locator, state: string, what: string) {
  await statusIs(page, state, what);
  const status = holder.getByRole('region', { name: 'Line status' });
  await expect(status, `${what}: where the status is`).toHaveAttribute('data-current-state', state);
  await expectInSight(status.locator('[data-status-badge]'), `${what}: the status badge`);
}

/** A short banner takes only its own space, including the gap before the note. */
async function expectFittedStatus(page: Page) {
  const extra = await statuses(page).evaluate((status) => {
    const box = status.parentElement;
    if (!box) throw new Error('missing status container');
    return (
      box.getBoundingClientRect().height -
      status.getBoundingClientRect().height -
      parseFloat(getComputedStyle(status).marginBottom)
    );
  });
  expect(Math.abs(extra), 'no clipping or empty area below the status').toBeLessThan(1);
}

test.describe('choosing a line leaves it where it is', () => {
  let root = '';
  let alice: UiServer | null = null;
  let monday = '';
  let original = '';
  let rule35 = '';
  let rule38 = '';
  let sameNoteReplaced = '';
  let disputed = '';
  const server = () => {
    if (!alice) throw new Error('no server');
    return alice;
  };

  test.beforeAll(async () => {
    root = tempRoot('chosen-line-place');
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    const said = { category: 'decision', provenance: 'stated', unsourced: 'Alice said so' };
    /** Appends `texts` to `note`; answers what was written, or fails with the refusal. */
    const append = (note: string, texts: readonly string[], more = {}, effective_from?: string) => {
      const answer = call(root, AS, 'note_append', {
        vault: VAULT,
        note,
        observations: texts.map((text) => ({ ...said, text, effective_from })),
        ...more,
      }) as Partial<Written>;
      expect(answer.written, JSON.stringify(answer)).toHaveLength(texts.length);
      return answer as Written;
    };
    append('plain.md', PLAIN, { title: 'Plain' });
    const policy = append('retention.md', [ORIGINAL], { title: 'Retention' }, '2026-11-01');
    original = policy.written[0]?.line_id ?? '';
    const longNote = append(
      'long.md',
      Array.from({ length: 41 }, (_, i) => rule(i + 1)),
      { title: 'Long' },
    );
    rule35 = longNote.written[34]?.line_id ?? '';
    rule38 = longNote.written[37]?.line_id ?? '';
    expect(rule35).toMatch(/^[0-9a-f]{12}$/);
    expect(rule38).toMatch(/^[0-9a-f]{12}$/);
    const longSame = append(
      'long-same.md',
      Array.from({ length: 40 }, (_, i) => `Clause ${String(i + 1)} applies to all rooms.`),
      { title: 'Long same' },
    );
    sameNoteReplaced = longSame.written[9]?.line_id ?? '';
    expect(sameNoteReplaced).toMatch(/^[0-9a-f]{12}$/);
    const fork = append('fork.md', [MONDAY], { title: 'Fork' });
    monday = fork.written[0]?.line_id ?? '';
    expect(monday).toMatch(/^[0-9a-f]{12}$/);
    const hours = append('hours.md', [PLAIN[0]], { title: 'Hours' });
    disputed = hours.written[0]?.line_id ?? '';
    said.category = 'contradiction';
    append('hours.md', [`It opens at ten. Contradicts [[Hours#^${disputed}]]`], {
      expected_checksum: hours.checksum,
    });
    // The two replacement branches in the reproduction for issue 1518.
    said.category = 'supersedes';
    append('long-update.md', [`Rule 38 now holds on Fridays. Replaces [[Long#^${rule38}]]`], {
      title: 'Long update',
    });
    append(
      'long-same.md',
      [`Clause 10 now applies to floor two. Replaces [[Long same#^${sameNoteReplaced}]]`],
      { expected_checksum: longSame.checksum },
    );
    append(
      'fork.md',
      [TUESDAY, FRIDAY].map((text) => `${text} Replaces [[Fork#^${monday}]]`),
      { expected_checksum: fork.checksum },
    );
    // A two-hop replacement crosses notes. Only the first hop applies on November 20.
    const revised = append(
      'retention.md',
      [`Keep audit logs for 90 days. Replaces [[Retention#^${original}]]`],
      { expected_checksum: policy.checksum },
      '2026-11-15',
    );
    append(
      'retention-v3.md',
      [`${LATEST} Replaces [[Retention#^${revised.written[0]?.line_id ?? ''}]]`],
      { title: 'Retention v3' },
      '2026-12-01',
    );
    run(['sync', '--root', root, '--no-fetch']);
    alice = await startUi(root, 'person:alice');
  });

  test.afterAll(async () => {
    await alice?.stop();
    if (root) removeRoot(root);
  });

  test('a phone bookmark shows the warning actions with only the page to scroll', async ({
    page,
  }) => {
    await page.setViewportSize(NARROW[1]);
    const action = (name: string) => statuses(page).getByRole('link', { name });
    await open(page, server(), href('retention.md', original));
    await statusIs(page, 'replaced', 'one successor');
    await expectInSight(action('Follow applicable successor'), 'one successor');

    await open(page, server(), href('hours.md', disputed));
    await statusIs(page, 'disputed', 'disputed hours');
    await expectInSight(action('Inspect conflicting line'), 'disputed hours');

    // At this height both branches do not fit on screen. Scroll only the page,
    // since clicking the link or scrollIntoView would also scroll a clipped banner.
    await page.setViewportSize({ width: 360, height: 640 });
    await open(page, server(), href('fork.md', monday));
    await statusIs(page, 'replaced', 'two branches');
    for (const name of ['Follow branch 1', 'Follow branch 2']) {
      await action(name).evaluate((link) => {
        const main = link.closest('main');
        if (!main) throw new Error('missing page');
        main.scrollTop += link.getBoundingClientRect().top - window.innerHeight / 2;
      });
      await expectInSight(action(name), name);
    }

    // Step from a short bookmark to the fork and away. Back must open the
    // whole warning again, even though the step used the shorter height.
    const tuesday = await line(page, TUESDAY).getAttribute('data-line-id');
    if (!tuesday) throw new Error('missing Tuesday');
    await page.setViewportSize(NARROW[1]);
    await open(page, server(), href('fork.md', tuesday));
    await statusIs(page, 'current', 'short bookmark');
    await expectFittedStatus(page);
    await lines(page).focus();
    await page.keyboard.press('ArrowUp');
    await statusIs(page, 'replaced', 'stepping to the fork');
    await page.keyboard.press('ArrowDown');
    await statusIs(page, 'current', 'leaving the fork');
    await page.goBack();
    await statusIs(page, 'replaced', 'returning to the fork');
    await page.getByRole('main').evaluate((main) => {
      main.scrollTop = 0;
    });
    await expectInSight(action('Follow branch 2'), 'after Back');

    // A sticky refusal must not leave a transparent overlay the height of the fork.
    await page.route('**/api/links', async (route) => {
      const args = route.request().postDataJSON() as Record<string, unknown>;
      if (args['line_id'] !== tuesday) return route.continue();
      await route.fulfill({
        status: 403,
        json: { error: { code: 'refused', message: 'Forbidden' } },
      });
    });
    await lines(page).focus();
    await page.keyboard.press('ArrowDown');
    await statusIs(page, 'unverifiable', 'refusal after the fork');
    await expectFittedStatus(page);
  });

  test('Back from a successor in another note restores the warning and its link on a phone', async ({
    page,
  }) => {
    await page.setViewportSize(NARROW[1]);
    await open(page, server(), href('retention.md'));
    const first = line(page, ORIGINAL);
    await first.click();
    const follow = statuses(page).getByRole('link', { name: 'Follow applicable successor' });
    await follow.click();
    await expect(line(page, LATEST)).toHaveAttribute('aria-selected', 'true');
    await page.goBack();
    await expect(first).toHaveAttribute('aria-selected', 'true');
    await expectInSight(statuses(page).getByText('Replaced', { exact: true }), 'after Back');
    await follow.click();
    await expect(line(page, LATEST)).toHaveAttribute('aria-selected', 'true');
  });

  for (const height of [380, 360]) {
    test(`the historical badge clears the date bar at 1280x${String(height)}`, async ({ page }) => {
      await page.setViewportSize({ width: 1280, height });
      await open(page, server(), href('retention.md', original) + '&as_of=2026-11-20');
      await statusIs(page, 'replaced', 'historical bookmark');
      if (height === 360) {
        await page.getByRole('main').evaluate((el) => {
          el.scrollTop = el.scrollHeight;
        });
      }
      const badge = panel(page).locator('[data-status-badge]');
      await expect(badge).toBeInViewport({ ratio: 1 });
      await expect
        .poll(() =>
          badge.evaluate((el) => {
            const { left, right, top, bottom } = el.getBoundingClientRect();
            return [top + 1, bottom - 1].every((y) =>
              [left + 4, right - 4].every((x) => el.contains(document.elementFromPoint(x, y))),
            );
          }),
        )
        .toBe(true);
    });
  }

  test('from 1100px, a clicked line stays under the pointer while its status is checked and shown beside the note', async ({
    page,
  }) => {
    test.slow();
    const cases = [
      { note: 'plain.md', text: PLAIN[0], state: 'current' },
      { note: 'fork.md', text: MONDAY, state: 'replaced' },
    ] as const;
    for (const viewport of WIDE) {
      for (const { note, text, state } of cases) {
        const what = `${note} at ${String(viewport.width)}x${String(viewport.height)}`;
        await test.step(what, async () => {
          await page.setViewportSize(viewport);
          await open(page, server(), href(note));
          const row = line(page, text);
          await expect(row).toBeVisible(SHOWN);
          const before = await topOf(row);
          const box = await row.boundingBox();
          if (!box) throw new Error('no line');
          const at = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
          const stop = await watchTop(row);
          await page.mouse.click(at.x, at.y);
          await expect(row).toHaveAttribute('aria-selected', 'true');
          // Checked, and the lineage under it drawn: all that a choice puts on the page.
          await statusIs(page, state, what);
          await expect(panel(page).getByRole('blockquote')).toContainText(text, SHOWN);
          await expect(panel(page).getByRole('heading', { name: 'Evidence' })).toBeVisible(SHOWN);
          expectUnmoved(await stop(), before, what);
          await expectStatus(page, panel(page), state, what);
          // The next click at the same place is on the same line.
          const under = await row.evaluate(
            (el, point) => el.contains(document.elementFromPoint(point.x, point.y)),
            at,
          );
          expect(under, `${what}: the line is still under the pointer`).toBe(true);
          await expectInSight(row, `${what}: the chosen line`);
        });
      }
    }
    await expectAccessible(page, 'the status of a chosen line beside the note');
  });

  test('from 1100px, a bookmarked line has its status in sight beside the note, and the next line chosen does not move', async ({
    page,
  }) => {
    for (const viewport of WIDE) {
      const what = `fork.md by its address at ${String(viewport.width)}x${String(viewport.height)}`;
      await test.step(what, async () => {
        await page.setViewportSize(viewport);
        await open(page, server(), href('fork.md', monday));
        await expect(line(page, MONDAY)).toHaveAttribute('aria-selected', 'true', SHOWN);
        await expectStatus(page, panel(page), 'replaced', what);
        await expect(panel(page).getByRole('heading', { name: 'Evidence' })).toBeVisible(SHOWN);
        // Both branches are named, and none is picked.
        const status = panel(page).getByRole('region', { name: 'Line status' });
        await expect(status.getByRole('link', { name: 'Follow branch 1' })).toBeVisible();
        await expect(status.getByRole('link', { name: 'Follow branch 2' })).toBeVisible();
        await status.getByRole('button', { name: 'Inspect historical citation' }).click();
        await expect(panel(page).getByRole('heading', { name: 'Evidence' })).toBeFocused();
        await line(page, MONDAY).click();
        await expectStatus(page, panel(page), 'replaced', `${what}, reselected`);
        await status.getByRole('button', { name: 'Inspect historical citation' }).click();
        await expect(panel(page).getByRole('heading', { name: 'Evidence' })).toBeFocused();
        const row = line(page, TUESDAY);
        const before = await topOf(row);
        const stop = await watchTop(row);
        await row.click();
        await expect(row).toHaveAttribute('aria-selected', 'true');
        await statusIs(page, 'current', what);
        await expect(panel(page).getByRole('blockquote')).toContainText(TUESDAY, SHOWN);
        expectUnmoved(await stop(), before, what);
        await expectStatus(page, panel(page), 'current', what);
        // Back is the bookmark again, as it was.
        await page.goBack();
        await expect(line(page, MONDAY)).toHaveAttribute('aria-selected', 'true');
        await expectStatus(page, panel(page), 'replaced', `${what}, after Back`);
      });
    }
  });

  test('the arrow keys move the mark and never the list, beside the note and below 1100px', async ({
    page,
  }) => {
    test.slow();
    for (const viewport of [WIDE[0], ...NARROW]) {
      const what = `plain.md at ${String(viewport.width)}x${String(viewport.height)}`;
      const wide = viewport.width >= 1100;
      await test.step(what, async () => {
        await page.setViewportSize(viewport);
        await open(page, server(), href('plain.md'));
        const first = line(page, PLAIN[0]);
        const last = line(page, PLAIN[3]);
        await expect(last).toBeVisible(SHOWN);
        // The focus first: it may scroll the list into the window, which is no choice.
        await lines(page).focus();
        const before = { first: await topOf(first), last: await topOf(last) };
        const stops = { first: await watchTop(first) };
        for (const text of PLAIN.slice(0, 3)) {
          const id = await line(page, text).getAttribute('data-line-id');
          const verified = wide
            ? undefined
            : page.waitForResponse((response) => {
                if (!response.url().endsWith('/api/links')) return false;
                const args = response.request().postDataJSON() as Record<string, unknown>;
                return args['line_id'] === id && args['direction'] === 'in';
              });
          await page.keyboard.press('ArrowDown');
          await expect(line(page, text)).toHaveAttribute('aria-selected', 'true');
          if (wide) {
            await expect(panel(page).getByRole('blockquote')).toContainText(text, SHOWN);
            await statusIs(page, 'current', `${what}, on “${text}”`);
          } else if (verified) {
            const answer = await verified;
            expect(answer.ok()).toBe(true);
            await answer.finished();
          }
        }
        expectUnmoved(await stops.first(), before.first, what);
        expect(await topOf(last), `${what}: the last line`).toBe(before.last);
        if (wide) await expectStatus(page, panel(page), 'current', what);
        else await expect(statuses(page), `${what}: no status above the note`).toHaveCount(0);
        if (!wide) {
          // Enter opens the drawer of the marked line, with its status first.
          await page.keyboard.press('Enter');
          await expectStatus(page, drawer(page), 'current', `${what}, in the drawer`);
          await expect(drawer(page).getByRole('blockquote')).toContainText(PLAIN[2], SHOWN);
          await page.keyboard.press('Escape');
          await expect(drawer(page)).toHaveCount(0);
          expect(await topOf(first), `${what}: after the drawer`).toBe(before.first);
        }
      });
    }
  });

  test('a line far down a long note stays in place when clicked, with its status in sight', async ({
    page,
  }) => {
    for (const viewport of [WIDE[0], NARROW[1]]) {
      const what = `line 32 of 41 at ${String(viewport.width)}x${String(viewport.height)}`;
      const holder = viewport.width >= 1100 ? panel(page) : drawer(page);
      await test.step(what, async () => {
        await page.setViewportSize(viewport);
        await open(page, server(), href('long.md'));
        const row = line(page, rule(32));
        await expect(line(page, rule(41))).toBeAttached(SHOWN);
        await row.evaluate((el) => {
          el.scrollIntoView({ block: 'center' });
        });
        const before = await topOf(row);
        const stop = await watchTop(row);
        await row.click();
        await expect(row).toHaveAttribute('aria-selected', 'true');
        // In sight: beside the note, or in the drawer, and not far above the window.
        await expectStatus(page, holder, 'current', what);
        await expect(holder.getByRole('blockquote')).toContainText(rule(32), SHOWN);
        await expect(holder.getByRole('heading', { name: 'Evidence' })).toBeVisible(SHOWN);
        if (viewport.width < 1100) {
          await page.keyboard.press('Escape');
          await expect(drawer(page)).toHaveCount(0);
        }
        expectUnmoved(await stop(), before, what);
      });
    }
  });

  test('below 1100px, a clicked line has its status in its drawer and is where it was when the drawer closes', async ({
    page,
  }) => {
    for (const viewport of NARROW) {
      const what = `fork.md at ${String(viewport.width)}x${String(viewport.height)}`;
      await test.step(what, async () => {
        await page.setViewportSize(viewport);
        await open(page, server(), href('fork.md'));
        const row = line(page, MONDAY);
        await expect(row).toBeVisible(SHOWN);
        const before = await topOf(row);
        const stop = await watchTop(row);
        await row.click();
        await expectStatus(page, drawer(page), 'replaced', what);
        const status = drawer(page).getByRole('region', { name: 'Line status' });
        await expect(status.getByRole('link', { name: 'Follow branch 2' })).toBeVisible();
        await expect(drawer(page).getByRole('heading', { name: 'Evidence' })).toBeVisible(SHOWN);
        if (viewport.width === 390) await expectAccessible(page, 'the status in the drawer');
        // Its citation is in the same drawer.
        await status.getByRole('button', { name: 'Inspect historical citation' }).click();
        await expect(drawer(page).getByRole('heading', { name: 'Evidence' })).toBeFocused();
        await page.keyboard.press('Escape');
        await expect(drawer(page)).toHaveCount(0);
        await expect(statuses(page)).toHaveCount(0);
        expectUnmoved(await stop(), before, what);
        await expect(row).toHaveAttribute('aria-selected', 'true');
      });
    }
  });

  test('below 1100px, a bookmarked line still has its status above the note, in sight with no drawer open', async ({
    page,
  }) => {
    for (const viewport of NARROW) {
      const what = `fork.md by its address at ${String(viewport.width)}x${String(viewport.height)}`;
      await test.step(what, async () => {
        await page.setViewportSize(viewport);
        await open(page, server(), href('fork.md', monday));
        await expect(line(page, MONDAY)).toHaveAttribute('aria-selected', 'true', SHOWN);
        await expectStatus(page, page.getByRole('main'), 'replaced', what);
        for (const name of ['Follow branch 1', 'Follow branch 2']) {
          await expectInSight(statuses(page).getByRole('link', { name }), name);
        }
        await expect(drawer(page)).toHaveCount(0);
        const above = await statuses(page).evaluate(
          (status) =>
            (status.compareDocumentPosition(
              document.getElementById('inspector-note-title') ?? status,
            ) &
              Node.DOCUMENT_POSITION_FOLLOWING) !==
            0,
        );
        expect(above, `${what}: the status comes before the note`).toBe(true);
        // After scrolling past the bookmark, choosing a different line and closing its
        // drawer should still leave that line in view.
        const row = line(page, TUESDAY);
        await row.evaluate((el) => {
          el.scrollIntoView({ block: 'center' });
        });
        const before = await topOf(row);
        const stop = await watchTop(row);
        await row.click();
        await expectStatus(page, drawer(page), 'current', what);
        await page.keyboard.press('Escape');
        await expect(drawer(page)).toHaveCount(0);
        await expectInSight(row, what);
        expectUnmoved(await stop(), before, what);
        const space = () => statuses(page).evaluate((el) => el.parentElement?.clientHeight);
        const reserved = await space();
        await page.keyboard.press('n');
        const composer = page.getByRole('dialog', { name: 'New observation' });
        await composer.getByRole('button', { name: 'Cancel' }).click();
        await expect(composer).toHaveCount(0);
        expect(await space(), 'space above the note after cancelling').toBe(reserved);
        expect(await topOf(row), 'after cancelling the composer').toBe(before);
      });
    }
    await page.setViewportSize({ width: 800, height: 1400 });
    const first = line(page, PLAIN[0]);
    await open(page, server(), href('plain.md'));
    const id = await first.getAttribute('data-line-id');
    if (!id) throw new Error('missing first line');
    await open(page, server(), href('plain.md', id));
    await expectStatus(page, page.getByRole('main'), 'current', 'plain bookmark');
    await lines(page).focus();
    const before = await topOf(first);
    const stop = await watchTop(first);
    await page.keyboard.press('ArrowDown');
    await expect(line(page, PLAIN[1])).toHaveAttribute('aria-selected', 'true');
    await statusIs(page, 'current', 'after ArrowDown');
    expectUnmoved(await stop(), before, 'leaving a narrow bookmark');
    await open(page, server(), href('plain.md', 'ffffffffffff'));
    await expect(statuses(page)).toHaveAttribute('data-bookmark', 'unavailable');
    await lines(page).focus();
    const missingTop = await topOf(first);
    const stopMissing = await watchTop(first);
    await page.keyboard.press('ArrowDown');
    await expect(first).toHaveAttribute('aria-selected', 'true');
    await statusIs(page, 'current', 'after leaving a missing bookmark');
    expectUnmoved(await stopMissing(), missingTop, 'leaving a missing bookmark');

    // Refuse the second line during verification. The first row remains in place
    // even when the second is withdrawn, and the explanation stays in sight.
    await open(page, server(), href('plain.md'));
    await lines(page).focus();
    await page.keyboard.press('ArrowDown');
    await expect(first).toHaveAttribute('aria-selected', 'true');
    const second = line(page, PLAIN[1]);
    const secondId = await second.getAttribute('data-line-id');
    await page.route('**/api/links', async (route) => {
      const args = route.request().postDataJSON() as Record<string, unknown>;
      if (args['line_id'] !== secondId) return route.continue();
      await route.fulfill({
        status: 403,
        json: { error: { code: 'refused', message: 'Forbidden' } },
      });
    });
    const refusalTop = await topOf(first);
    const stopRefusal = await watchTop(first);
    await page.keyboard.press('ArrowDown');
    await expect(second).toHaveCount(0);
    await expectStatus(page, page.getByRole('main'), 'unverifiable', 'refused selection');
    expectUnmoved(await stopRefusal(), refusalTop, 'refused selection');
    await first.click();
    await expectStatus(page, drawer(page), 'current', 'readable line after refusal');
    await page.keyboard.press('Escape');
    await page.unroute('**/api/links');

    await page.setViewportSize(NARROW[1]);
    await open(page, server(), href('long.md'));
    const bookmark = await line(page, rule(1)).getAttribute('data-line-id');
    if (!bookmark) throw new Error('missing bookmark');
    const deniedIds = [
      await line(page, rule(2)).getAttribute('data-line-id'),
      await line(page, rule(32)).getAttribute('data-line-id'),
    ];
    await page.route('**/api/links', async (route) => {
      const args = route.request().postDataJSON() as Record<string, unknown>;
      if (!deniedIds.some((id) => args['line_id'] === id)) return route.continue();
      await route.fulfill({
        status: 403,
        json: { error: { code: 'refused', message: 'Forbidden' } },
      });
    });
    await lines(page).focus();
    await page.keyboard.press('ArrowDown');
    await expect(line(page, rule(1))).toHaveAttribute('aria-selected', 'true');
    await page.keyboard.press('ArrowDown');
    await expect(line(page, rule(2))).toHaveCount(0);
    const last = line(page, rule(41));
    await page.getByRole('main').evaluate((el) => {
      el.scrollTop = el.scrollHeight;
    });
    await expectStatus(page, page.getByRole('main'), 'unverifiable', 'refused at bottom');
    const lastTop = await topOf(last);
    const stopLast = await watchTop(last);
    await page.keyboard.press('ArrowUp');
    await expect(last).toHaveAttribute('aria-selected', 'true');
    await expect(statuses(page)).toHaveCount(0);
    expectUnmoved(await stopLast(), lastTop, 'leaving a refusal at the scroll limit');
    await expectInSight(last, 'last row');

    await open(page, server(), href('long.md', bookmark));
    await expectStatus(page, page.getByRole('main'), 'current', 'long bookmark');
    const far = line(page, rule(32));
    await far.evaluate((el) => {
      el.scrollIntoView({ block: 'center' });
    });
    await far.click();
    await expect(far).toHaveCount(0);
    await expect(drawer(page)).toHaveCount(0);
    await expectStatus(
      page,
      page.getByRole('main'),
      'unverifiable',
      'refused far below a bookmark',
    );
  });

  test('opening a search hit or link far down a long note brings it into view from 1100px, and below that quotes it next to its status with Show in note', async ({
    page,
  }) => {
    test.slow();
    const target = rule(35);
    for (const viewport of [
      { width: 390, height: 844 },
      { width: 768, height: 1024 },
      { width: 1024, height: 768 },
      { width: 1440, height: 900 },
    ] as const) {
      const what = `search hit at ${String(viewport.width)}x${String(viewport.height)}`;
      await test.step(what, async () => {
        await page.setViewportSize(viewport);
        await open(page, server(), '/search');
        await page.getByLabel('Search notes, code and history').fill('Rule 35');
        const hit = page
          .getByRole('main')
          .getByRole('link', { name: new RegExp(target) })
          .first();
        await expect(hit).toBeVisible(SHOWN);
        await hit.click();
        await expect(page).toHaveURL(new RegExp(`note=long\\.md.*line=${rule35}`), SHOWN);
        const row = line(page, target);
        await expect(row).toHaveAttribute('aria-selected', 'true', SHOWN);

        if (viewport.width >= 1100) {
          await expectStatus(page, panel(page), 'current', what);
          await expectInSight(row, `${what}: selected line in sight`);
          await expect(panel(page).getByRole('blockquote')).toContainText(target, SHOWN);
          // Clicking a fully visible row positioned only 8px below the scroll container's top edge
          // must still leave it under the pointer (issue 1518). Use a mid-note row so scrolling is
          // not clamped by the bottom of the note, and assert the measured offset first.
          const nearTop = line(page, rule(20));
          const offset = await nearTop.evaluate((el) => {
            const main = document.getElementById('main');
            if (!main) return Number.NaN;
            main.scrollTop += el.getBoundingClientRect().top - main.getBoundingClientRect().top - 8;
            return Math.round(el.getBoundingClientRect().top - main.getBoundingClientRect().top);
          });
          expect(offset, `${what}: row positioned 8px below top edge`).toBeGreaterThanOrEqual(6);
          expect(offset, `${what}: row positioned 8px below top edge`).toBeLessThanOrEqual(10);
          const before = await topOf(nearTop);
          const stop = await watchTop(nearTop);
          await nearTop.click();
          await expect(nearTop).toHaveAttribute('aria-selected', 'true');
          await statusIs(page, 'current', `${what}: row near top edge`);
          expectUnmoved(await stop(), before, `${what}: row near top edge`);
        } else {
          await expectStatus(page, page.getByRole('main'), 'current', what);
          const banner = statuses(page);
          const quote = banner.getByRole('blockquote');
          await expect(quote).toContainText(target, SHOWN);
          await expectInSight(quote, `${what}: quoted line in status banner`);
          const show = banner.getByRole('button', { name: 'Show in note' });
          await expectInSight(show, `${what}: Show in note button`);
          if (viewport.width === 390) {
            await expectAccessible(page, 'narrow search hit with quoted line in status banner');
          }
          await show.click();
          await expectInSight(row, `${what}: selected line after Show in note`);
          await expect(lines(page)).toBeFocused();
        }
      });
    }

    // A replaced decision far down the note keeps its warning in sight on a phone while
    // quoting the replaced line and offering Show in note, and scrolls directly at 1440px.
    await test.step('replaced line far down a long note at 390x844', async () => {
      await page.setViewportSize({ width: 390, height: 844 });
      await open(page, server(), href('long.md', rule38));
      const row = line(page, rule(38));
      await expect(row).toHaveAttribute('aria-selected', 'true', SHOWN);
      await expectStatus(page, page.getByRole('main'), 'replaced', 'replaced far line on phone');
      const banner = statuses(page);
      const quote = banner.getByRole('blockquote');
      await expect(quote).toContainText(rule(38), SHOWN);
      await expectInSight(quote, 'quoted replaced line on phone');
      await expect(
        banner.getByRole('link', { name: 'Follow applicable successor' }),
      ).toBeAttached();
      await banner.getByRole('button', { name: 'Show in note' }).click();
      await expectInSight(row, 'replaced line after Show in note');
    });

    await test.step('replaced line far down a long note at 1440x900', async () => {
      await page.setViewportSize({ width: 1440, height: 900 });
      await open(page, server(), href('long.md', rule38));
      const row = line(page, rule(38));
      await expect(row).toHaveAttribute('aria-selected', 'true', SHOWN);
      await expectStatus(page, panel(page), 'replaced', 'replaced far line on desktop');
      await expectInSight(row, 'replaced line in sight on desktop');
    });

    // Following a same-note successor inside a drawer opened from a narrow bookmark leaves the
    // successor in sight and the list focused once the drawer closes.
    await test.step('bookmark-origin drawer follows same-note successor at 390x844', async () => {
      await page.setViewportSize({ width: 390, height: 844 });
      await open(page, server(), href('long-same.md', sameNoteReplaced));
      const replaced = line(page, 'Clause 10 applies to all rooms.');
      await expect(replaced).toHaveAttribute('aria-selected', 'true', SHOWN);
      await expectStatus(page, page.getByRole('main'), 'replaced', 'same-note replaced bookmark');
      await statuses(page).getByRole('button', { name: 'Show in note' }).click();
      await expectInSight(replaced, 'same-note replaced line after Show in note');
      await page.keyboard.press('Enter');
      const dialog = drawer(page);
      await expectStatus(page, dialog, 'replaced', 'same-note replaced in drawer');
      await dialog.getByRole('link', { name: 'Follow applicable successor' }).click();
      const successor = line(page, 'Clause 10 now applies to floor two.');
      await expect(successor).toHaveAttribute('aria-selected', 'true', SHOWN);
      await expectStatus(page, dialog, 'current', 'same-note successor in drawer');
      await page.keyboard.press('Escape');
      await expect(dialog).toHaveCount(0);
      await expectInSight(successor, 'same-note successor in sight after closing drawer');
      await expect(lines(page)).toBeFocused();

      // Browser Back returns to the original replaced bookmark with its warning and quote in sight.
      await page.goBack();
      await expect(replaced).toHaveAttribute('aria-selected', 'true', SHOWN);
      await expectStatus(page, page.getByRole('main'), 'replaced', 'original bookmark after Back');
      const backQuote = statuses(page).getByRole('blockquote');
      await expect(backQuote).toContainText('Clause 10 applies to all rooms.', SHOWN);
      await expectInSight(backQuote, 'original bookmark quote in sight after Back');

      await page.goForward();
      await expect(successor).toHaveAttribute('aria-selected', 'true', SHOWN);
      await expectStatus(page, page.getByRole('main'), 'current', 'successor after Forward');
      await expect(backQuote).toContainText('Clause 10 now applies to floor two.', SHOWN);
      await expectInSight(backQuote, 'successor quote in sight after Forward');
      await page.setViewportSize({ width: 1280, height: 360 });
      await statusIs(page, 'current', 'successor after widening');
      await expectInSight(successor, 'successor row after widening');
    });

    // Focusing Show in note while verification is in flight keeps the button focused and in sight
    // without overriding deliberate scrolling of the main page.
    await test.step('focused Show in note stays in sight across loading -> tall replaced transition and preserves main scroll at 390x844', async () => {
      await page.setViewportSize({ width: 390, height: 844 });
      let releaseLinks: (() => void) | undefined;
      let linksHold = new Promise<void>((resolve) => {
        releaseLinks = resolve;
      });
      await page.route('**/api/links', async (route) => {
        await linksHold;
        await route.continue();
      });
      try {
        await open(page, server(), href('fork.md', monday));
        const banner = statuses(page);
        await expect(banner).toHaveAttribute('data-current-state', 'loading', SHOWN);
        const showBtn = banner.getByRole('button', { name: 'Show in note' });
        await expectInSight(showBtn, 'Show in note while loading');
        await showBtn.focus();
        await expect(showBtn).toBeFocused();

        releaseLinks?.();
        await expect(banner).toHaveAttribute('data-current-state', 'replaced', SHOWN);
        await expect(banner.getByRole('link', { name: 'Follow branch 2' })).toBeAttached();
        await expect(showBtn).toBeFocused();
        await expectInSight(showBtn, 'focused Show in note after tall replaced result');
        await page.keyboard.press('Enter');
        await expectInSight(line(page, MONDAY), 'selected line after Enter on Show in note');
        await expect(lines(page)).toBeFocused();

        // Deliberate scrolling of `#main` while `Show in note` holds focus during delayed
        // verification must not be overridden when verification finishes.
        linksHold = new Promise<void>((resolve) => {
          releaseLinks = resolve;
        });
        await open(page, server(), href('long.md', rule38));
        await expect(banner).toHaveAttribute('data-current-state', 'loading', SHOWN);
        const longShowBtn = banner.getByRole('button', { name: 'Show in note' });
        await longShowBtn.focus();
        await expect(longShowBtn).toBeFocused();
        const reading = line(page, rule(5));
        await reading.evaluate((row) => {
          row.scrollIntoView({ block: 'center' });
        });
        await expectInSight(reading, 'manually scrolled to Rule 5');
        const before = await topOf(reading);
        const stop = await watchTop(reading);

        releaseLinks?.();
        await expect(banner).toHaveAttribute('data-current-state', 'replaced', SHOWN);
        await expect(longShowBtn).toBeFocused();
        expectUnmoved(await stop(), before, 'reading Rule 5 while the warning grows');
      } finally {
        releaseLinks?.();
        await page.unroute('**/api/links');
      }
    });
  });
});
