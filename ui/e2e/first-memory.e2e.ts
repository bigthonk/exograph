// From an empty root to a decision, its evidence and its history, in one sitting (issue
// 387): the first-run screen, Setup, quick capture, the Why panel and the Atlas, each
// reached from the one before. Then quick capture's own promises on the files on disk
// (issue 375): the earlier line survives, a stale edit keeps the draft, Cancel writes
// nothing.

import type { Locator, Page } from '@playwright/test';

import { noteLines, vaultDigest } from './support/disk.ts';
import { call, removeRoot, run, startUi, tempRoot, type UiServer } from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/test.ts';

const VAULT = 'person/alice';
const NOTE = 'notes/launch-date.md';
const PALETTE = 'Search commands, views and notes';

function heading(page: Page, name: string) {
  return page.getByRole('heading', { level: 1, name });
}

/** The note's observation lines, as they are on disk. */
function observations(root: string) {
  return noteLines(root, VAULT, NOTE).filter((line) => line.startsWith('- ['));
}

/** A new local root of alice's, with nothing in it, and its UI. */
async function withFreshRoot(run_: (root: string, ui: UiServer) => Promise<void>) {
  const root = tempRoot('first-memory');
  let ui: UiServer | undefined;
  try {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    ui = await startUi(root, 'person:alice');
    await run_(root, ui);
  } finally {
    await ui?.stop();
    removeRoot(root);
  }
}

test('quick capture on an empty root keeps the draft across a local restart', async ({ page }) => {
  await withFreshRoot(async (root, ui) => {
    await open(page, ui, '/status');
    await page.getByRole('button', { name: 'Add a memory' }).click();
    const add = page.getByRole('dialog', { name: 'Add a memory' });
    const words = add.getByLabel('What should be remembered?');
    const topic = add.getByLabel('Topic');
    const where = add.getByLabel('Where or when was this said?');
    const save = add.getByRole('button', { name: 'Save' });
    await words.fill('The launch is\non Friday');
    await topic.fill('Launch date');
    await where.fill('planning call');
    await expect(save).toBeEnabled();
    await ui.stop();
    await save.click();
    await expect(add.getByRole('alert')).toContainText('Your draft is kept');

    const next = await startUi(root, 'person:alice', new URL(ui.origin).port);
    try {
      await expect(heading(page, 'Sign in to the inspector')).toBeVisible();
      await expect(page.getByText(/To recover your draft/)).toBeVisible();
      await expect(page.locator('body')).not.toContainText('planning call');
      await page.getByLabel('Token').fill(next.link());
      await page.getByRole('button', { name: 'Sign in' }).click();
      await expect(words).toHaveValue('The launch is\non Friday');
      await expect(words).toBeFocused();
      await expect(add.getByText(/Draft restored/)).toBeVisible();
      await expect(topic).toHaveValue('Launch date');
      await expect(where).toHaveValue('planning call');
      await expect(save).toBeEnabled();
      await expect(add.getByRole('region', { name: 'Preview' })).toContainText(
        'New topic: Launch date',
      );
      await save.click();
      await expect(page.getByRole('dialog', { name: 'Memory saved' })).toBeVisible();
      expect(observations(root)).toEqual([expect.stringContaining('The launch is on Friday')]);
      // Another sign-in in this document must not resurrect the saved draft.
      await page.goto(next.link('/status'));
      await page.getByRole('banner').getByRole('button', { name: 'Add a memory' }).click();
      await expect(words).toHaveValue('');
    } finally {
      await next.stop();
    }
  });
});

for (const same of [false, true]) {
  test(`quick capture after a restart with ${same ? 'the same' : 'a different'} root at the same address`, async ({
    page,
  }) => {
    await withFreshRoot(async (root, ui) => {
      await open(page, ui, '/status');
      await page.getByRole('button', { name: 'Add a memory' }).click();
      const add = page.getByRole('dialog', { name: 'Add a memory' });
      const words = add.getByLabel('What should be remembered?');
      const topic = add.getByLabel('Topic');
      await words.fill('Privatewords');
      await topic.fill('Privatetopic');
      await add.getByLabel('Where or when was this said?').fill('Privatecall');
      await expect(add.getByRole('button', { name: 'Save' })).toBeEnabled();
      await ui.stop();

      const requests: string[] = [];
      page.on('request', (request) => {
        const sent = request.url() + (request.postData() ?? '');
        if (/private(words|topic|call)/i.test(sent)) requests.push(new URL(request.url()).pathname);
      });
      const target = same ? root : tempRoot('second');
      let next: UiServer | undefined;
      try {
        if (!same) run(['init', '--root', target, '--name', 'alice', '--no-clients']);
        next = await startUi(target, 'person:alice', new URL(ui.origin).port);
        expect(next.origin).toBe(ui.origin);
        // A hosted credential can survive a restart. Follow the new link in this tab.
        await page.goto(next.link('/status'));
        if (same) {
          await expect(words).toHaveValue('Privatewords');
          await expect(topic).toHaveValue('Privatetopic');
          await expect(add.getByRole('button', { name: 'Save' })).toBeEnabled();
          expect(requests).toContain('/api/read');
          await add.getByText('Correct a memory', { exact: true }).click();
          const query = page.getByLabel('Which memory is wrong?');
          await expect(query).toHaveValue('Privatewords');
          await page.getByRole('dialog').getByText('Add a memory', { exact: true }).click();
          await expect(topic).toHaveValue('Privatetopic');
          await add.getByRole('button', { name: 'Save' }).click();
          await page.getByRole('button', { name: 'Add another' }).click();
          await expect(words).toHaveValue('');
          await expect(topic).toHaveValue('');
          await add.getByText('Correct a memory', { exact: true }).click();
          await expect(query).toHaveValue('', { timeout: 1500 });
        } else {
          await expect(heading(page, 'Status')).toBeVisible();
          await expect.soft(add).toHaveCount(0, { timeout: 1500 });
          expect(requests).toEqual([]);
          await page.getByRole('button', { name: 'Add a memory' }).click();
          await expect(words).toHaveValue('');
          await expect(topic).toHaveValue('');
          await expect(add.getByLabel('Where or when was this said?')).toHaveValue('');
          expect(requests).toEqual([]);
        }
      } finally {
        await next?.stop();
        if (!same) removeRoot(target);
      }
    });
  });
}

test('the hidden Add form never sends its restored topic after another root takes over', async ({
  page,
}) => {
  await withFreshRoot(async (root, ui) => {
    await open(page, ui, '/status');
    await page.getByRole('button', { name: 'Add a memory' }).click();
    const add = page.getByRole('dialog', { name: 'Add a memory' });
    const preview = add.getByRole('region', { name: 'Preview' });
    await add.getByLabel('Topic').fill('Privatetopic');
    await expect(preview).toContainText('New topic: Privatetopic');
    const port = new URL(ui.origin).port;
    await ui.stop();
    const other = tempRoot('takeover');
    let next: UiServer | undefined;
    try {
      next = await startUi(root, 'person:alice', port);
      await page.goto(next.link('/status'));
      await expect(add.getByText(/Draft restored/)).toBeVisible();
      await expect(preview).toContainText('New topic: Privatetopic');
      // Hold off live sign-out so switching modes always wins the race.
      await page.route('**/api/events**', (route) => route.abort());
      await next.stop();
      run(['init', '--root', other, '--name', 'alice', '--no-clients']);
      next = await startUi(other, 'person:alice', port);
      expect(next.origin).toBe(ui.origin);
      const leaks: string[] = [];
      page.on('request', (request) => {
        if (/privatetopic/i.test(request.url() + (request.postData() ?? ''))) {
          leaks.push(new URL(request.url()).pathname);
        }
      });
      await add.getByText('Correct a memory', { exact: true }).click();
      await expect(page.getByLabel('Which memory is wrong?')).toBeVisible();
      // A lookup scheduled by the hidden form would run after 250 ms.
      await page.waitForTimeout(600);
      expect(leaks).toEqual([]);
      await page.getByRole('dialog').getByText('Add a memory', { exact: true }).click();
      await add.getByLabel('Topic').fill('Privatetopic edited');
      await expect(heading(page, 'Sign in to the inspector')).toBeVisible();
      expect(leaks).toEqual([]);
    } finally {
      await next?.stop();
      removeRoot(other);
    }
  });
});

for (const action of ['Show more', 'Save', 'Cancel']) {
  test(`a delayed check for a restored draft cannot outlive the dialog or sign-in (${action})`, async ({
    page,
  }) => {
    await withFreshRoot(async (root, ui) => {
      if (action !== 'Save') {
        const seeded = await ui.api('note_append', {
          vault: VAULT,
          note: 'meetings.md',
          title: 'Meetings',
          observations: Array.from({ length: 21 }, (_, n) => ({
            category: 'fact',
            text: `Privatewords meeting number ${n}`,
            provenance: 'stated',
            unsourced: 'minutes',
          })),
        });
        expect(seeded.status).toBe(200);
      }
      await open(page, ui, '/status');
      await page.getByRole('button', { name: 'Add a memory' }).click();
      const dialog = page.getByRole('dialog');
      const save = dialog.getByRole('button', { name: 'Save' });
      await dialog.getByLabel('What should be remembered?').fill('Privatewords');
      await dialog.getByLabel('Topic').fill('Privatetopic');
      await dialog.getByLabel('Where or when was this said?').fill('Privatecall');
      await expect(save).toBeEnabled();
      const port = new URL(ui.origin).port;
      await ui.stop();
      const other = tempRoot('delayed');
      let next: UiServer | undefined;
      try {
        next = await startUi(root, 'person:alice', port);
        await page.goto(next.link('/status'));
        await expect(dialog.getByText(/Draft restored/)).toBeVisible();
        await expect(save).toBeEnabled();
        if (action !== 'Save') {
          await dialog.getByText('Correct a memory', { exact: true }).click();
          await expect(dialog.getByRole('button', { name: 'Show more' })).toBeVisible();
        }
        // Keep a successful answer from the original server until the dialog is gone.
        let release: (() => Promise<void>) | undefined;
        await page.route(
          '**/api/session',
          async (route) => {
            const response = await route.fetch();
            expect(response.status()).toBe(200);
            release = () => route.fulfill({ response });
          },
          { times: 1 },
        );
        await dialog
          .getByRole('button', { name: action === 'Save' ? 'Save' : 'Show more' })
          .click();
        await expect.poll(() => !!release).toBe(true);
        const leaks: string[] = [];
        page.on('request', (request) => {
          if (/private(words|topic|call)/i.test(request.url() + (request.postData() ?? ''))) {
            leaks.push(new URL(request.url()).pathname);
          }
        });
        if (action === 'Cancel') {
          await dialog.getByRole('button', { name: 'Cancel' }).click();
        } else {
          await page.route('**/api/events**', (route) => route.abort());
          await next.stop();
          run(['init', '--root', other, '--name', 'alice', '--no-clients']);
          next = await startUi(other, 'person:alice', port);
          expect(next.origin).toBe(ui.origin);
          await page.goto(next.link('/status'));
        }
        await expect(dialog).toHaveCount(0);
        await expect(heading(page, 'Status')).toBeVisible();
        if (!release) throw new Error('The session check did not start');
        await release();
        await page.waitForTimeout(500);
        expect(leaks).toEqual([]);
        await expect(heading(page, 'Status')).toBeVisible();
      } finally {
        await next?.stop();
        removeRoot(other);
      }
    });
  });
}

/** Fills the open Add dialog and saves it, by keyboard. */
async function addLaunchDate(page: Page) {
  const add = page.getByRole('dialog', { name: 'Add a memory' });
  await expect(add.getByLabel('What should be remembered?')).toBeFocused();
  await page.keyboard.type('The launch is on Thursday');
  await add.getByLabel('Topic').fill('Launch date');
  await add.getByLabel('Where or when was this said?').fill('planning call, 17 December');
  await expect(add.getByRole('region', { name: 'Preview' })).toContainText(
    'New topic: Launch date',
  );
  const save = add.getByRole('button', { name: 'Save' });
  await expect(save).toBeEnabled();
  await page.keyboard.press('ControlOrMeta+Enter');
  await expect(page.getByRole('dialog', { name: 'Memory saved' })).toBeVisible();
}

test('a first-time user goes from an empty root to a decision, why it holds and what it replaced', async ({
  page,
}) => {
  await withFreshRoot(async (root, ui) => {
    await open(page, ui, '/');
    await expect(heading(page, 'Welcome to Exograph')).toBeVisible();
    await page.getByRole('button', { name: 'Connect a client' }).click();
    await page.getByRole('button', { name: 'Open Setup' }).click();
    await expect(heading(page, 'Setup')).toBeFocused();
    // Nothing there yet to select, so Back is the first-run screen again.
    await page.goBack();
    await expect(heading(page, 'Welcome to Exograph')).toBeVisible();

    await page.getByRole('banner').getByRole('button', { name: 'Add a memory' }).click();
    await expectAccessible(page, 'quick capture over the first-run screen');
    await addLaunchDate(page);
    const [thursday] = observations(root);
    expect(thursday).toContain('The launch is on Thursday #stated');
    await page.getByRole('link', { name: 'Open this memory' }).click();

    // Why it holds, in the Why panel.
    const why = page.getByRole('complementary', { name: 'Why this line' });
    await expect(page).toHaveURL(/\/inspect\?vault=person%2Falice&note=.*&line=/);
    await expect(why).toContainText('You stated this');
    await expect(why).toContainText('planning call, 17 December');

    // Corrected from the palette, without leaving the page.
    await fromPalette(page, 'correct a memory');
    const correct = page.getByRole('dialog', { name: 'Correct a memory' });
    await expect(correct).toBeVisible();
    await page.keyboard.type('launch');
    await correct
      .getByRole('list', { name: 'Memories' })
      .getByRole('button', { name: /The launch is on Thursday/ })
      .click();
    const text = correct.getByLabel('What should it say instead?');
    await expect(text).toHaveValue('The launch is on Thursday');
    await text.fill('The launch is on Friday');
    await correct.getByLabel('Where or when was this said?').fill('release review');
    await expect(correct.getByRole('button', { name: 'Save' })).toBeEnabled();
    await page.keyboard.press('ControlOrMeta+Enter');
    const saved = page.getByRole('dialog', { name: 'Memory saved' });
    await expect(saved).toBeVisible();
    // The previous line survives, byte for byte.
    const lines = observations(root);
    expect(lines).toHaveLength(2);
    expect(lines[0]).toBe(thursday);
    // And the new one says which line it replaces.
    const replaced = new URL(page.url()).searchParams.get('line');
    expect(lines[1]).toContain(
      `[supersedes] The launch is on Friday, replacing [[Launch date#^${replaced}]]`,
    );
    await saved.getByRole('link', { name: 'Open this memory' }).click();
    await expect(page.locator('[role="option"][aria-selected="true"]')).toContainText('Friday');

    // And on the map, with the line still the one selected. The index may still be
    // catching up with the write, so ask again until the Atlas has it.
    const inspected = new URL(page.url());
    await expect(async () => {
      await page.goto(ui.link(`/inspect${inspected.search}`));
      await page.getByRole('link', { name: 'Atlas' }).click();
      await expect(page.getByRole('region', { name: 'Decision focus' })).toContainText(
        'The launch is on Friday',
        { timeout: 3000 },
      );
    }).toPass({ timeout: 45_000 });
    expect(new URL(page.url()).search).toBe(inspected.search);
    await page.goBack();
    await expect(page.locator('[role="option"][aria-selected="true"]')).toContainText('Friday');
    // The panel tells its history: what this decision replaced.
    await expect(why).toContainText('The launch is on Thursday');
  });
});

/** Presses Escape and expects the open quick capture gone and focus on `control`. */
async function escapeTo(page: Page, control: Locator) {
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(control).toBeFocused();
}

/** Runs the command `name` from the palette, by keyboard. */
async function fromPalette(page: Page, name: string) {
  await page.keyboard.press('ControlOrMeta+k');
  await expect(page.getByRole('combobox', { name: PALETTE })).toBeFocused();
  await page.keyboard.type(name);
  await page.keyboard.press('Enter');
}

/** Presses `key` and expects the focus still in the open dialog. */
async function staysInDialog(page: Page, key: string) {
  await page.keyboard.press(key);
  await expect(page.locator('[role="dialog"]:focus-within'), `${key} stays inside`).toHaveCount(1);
}

test('quick capture holds the keyboard while it loads and while it is open, and gives it back', async ({
  page,
}) => {
  await withFreshRoot(async (_root, ui) => {
    // Its code comes only when the test lets it.
    let arrive = () => {};
    const arrived = new Promise<void>((resolve) => {
      arrive = resolve;
    });
    await page.route(/QuickCapture-.*\.js$/, async (route) => {
      await arrived;
      await route.continue();
    });
    await open(page, ui, '/status');
    const add = page.getByRole('banner').getByRole('button', { name: 'Add a memory' });
    await add.focus();
    const asked = page.waitForRequest(/QuickCapture-.*\.js$/);
    await page.keyboard.press('Enter');
    await asked;
    // However long it takes, there is a way out.
    const opening = page.getByRole('dialog', { name: 'Opening quick capture' });
    await expect(opening.getByRole('button', { name: 'Cancel' })).toBeVisible();
    await expectAccessible(page, 'quick capture while it loads');
    await escapeTo(page, add);
    await page.keyboard.press('Enter');
    await expect(opening).toBeFocused();
    await expect(page.locator('[inert] #main')).toHaveCount(1);
    for (const key of ['Tab', 'Tab', 'Shift+Tab', 'Shift+Tab']) await staysInDialog(page, key);
    const cancel = opening.getByRole('button', { name: 'Cancel' });
    await expect(cancel).toBeVisible();
    await page.keyboard.press('Tab');
    await expect(cancel).toBeFocused();
    await page.keyboard.press('Enter');
    await expect(opening).toHaveCount(0);
    await expect(add).toBeFocused();

    // A click beside it closes it, as with any dialog.
    await page.keyboard.press('Enter');
    await expect(cancel).toBeVisible();
    await page.mouse.click(5, 5);
    await expect(opening).toHaveCount(0);
    await expect(add).toBeFocused();

    // The view changes behind it, and the control it was opened from goes: the focus lands
    // on the new view's heading.
    await page.getByRole('main').getByRole('button', { name: 'Refresh' }).focus();
    await fromPalette(page, 'Add a memory');
    await expect(opening).toBeFocused();
    await fromPalette(page, 'Setup');
    await expect(page).toHaveURL(/\/setup$/);
    await expect(page.locator('#main h1')).toHaveText('Setup');
    await expect(opening).toBeFocused();
    await escapeTo(page, heading(page, 'Setup'));

    // The same when the control is still there but hidden, as the sidebar is once narrow.
    await page
      .getByRole('navigation', { name: 'Views' })
      .getByRole('link', { name: 'Setup' })
      .focus();
    await fromPalette(page, 'Add a memory');
    await expect(opening).toBeFocused();
    const wide = page.viewportSize() ?? { width: 1280, height: 800 };
    await page.setViewportSize({ width: 390, height: 800 });
    await escapeTo(page, heading(page, 'Setup'));
    await page.setViewportSize(wide);
    await page.goBack();
    await expect(heading(page, 'Status')).toBeFocused();

    await add.focus();
    await page.keyboard.press('Enter');
    await expect(opening).toBeFocused();
    arrive();
    const dialog = page.getByRole('dialog', { name: 'Add a memory' });
    await expect(dialog.getByLabel('What should be remembered?')).toBeFocused();
    await escapeTo(page, add);

    // From the palette it returns to what had focus before the palette, each time.
    const refresh = page.getByRole('main').getByRole('button', { name: 'Refresh' });
    await refresh.focus();
    for (const name of ['Correct a memory', 'Add a memory', 'Correct a memory']) {
      await fromPalette(page, name);
      await expect(page.getByRole('dialog', { name })).toBeVisible();
      await expect(page.getByRole('dialog').locator(':focus')).toHaveCount(1);
      await escapeTo(page, refresh);
    }

    // While the line to correct loads, no key leads out to the page behind.
    await add.click();
    await addLaunchDate(page);
    await page.getByRole('button', { name: 'Done' }).click();
    await expect(add).toBeFocused();
    await fromPalette(page, 'Correct a memory');
    const correct = page.getByRole('dialog', { name: 'Correct a memory' });
    await expect(correct).toBeVisible();
    await page.keyboard.type('launch');
    const line = correct
      .getByRole('list', { name: 'Memories' })
      .getByRole('button', { name: /The launch is on Thursday/ });
    await expect(line).toBeVisible();
    let answer = () => {};
    const answered = new Promise<void>((resolve) => {
      answer = resolve;
    });
    await page.route('**/api/read**', async (route) => {
      await answered;
      await route.continue();
    });
    await line.focus();
    await page.keyboard.press('Enter');
    await expect(line).toHaveCount(0);
    for (const key of ['Shift+Tab', 'Shift+Tab', 'Tab']) {
      await page.keyboard.press(key);
      // The browser's own controls may have it (then it is on the body), never the page.
      await expect(page.locator('[inert] #main')).toHaveCount(1);
      const at = await page.evaluate(() => {
        const active = document.activeElement;
        if (active === document.body) return 'nothing';
        return active?.closest('[role="dialog"]') ? 'the dialog' : (active?.outerHTML ?? '');
      });
      expect(['nothing', 'the dialog'], `after ${key}`).toContain(at);
    }
    await correct.getByRole('button', { name: 'Cancel' }).focus();
    await staysInDialog(page, 'Tab');

    // The line arrives while the palette is open over it: closing the palette leads to it.
    await page.keyboard.press('ControlOrMeta+k');
    await expect(page.getByRole('combobox', { name: PALETTE })).toBeFocused();
    answer();
    await expect(correct.getByLabel('What should it say instead?')).toBeAttached();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('dialog')).toHaveCount(1);
    await expect(correct).toBeFocused();
    await escapeTo(page, add);
  });
});

test('quick capture: Cancel writes nothing, and a stale edit keeps the draft beside what changed', async ({
  page,
}) => {
  await withFreshRoot(async (root, ui) => {
    // On a narrow display, where the button is its icon alone.
    await page.setViewportSize({ width: 390, height: 800 });
    await open(page, ui, '/status');
    const before = vaultDigest(root);
    await page.getByRole('button', { name: 'Add a memory' }).click();
    const add = page.getByRole('dialog', { name: 'Add a memory' });
    await add.getByLabel('What should be remembered?').fill('The launch is on Monday');
    await add.getByRole('button', { name: 'Cancel' }).click();
    await expect(add).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Add a memory' })).toBeFocused();
    expect(vaultDigest(root)).toEqual(before);

    await page.keyboard.press('Enter');
    await addLaunchDate(page);
    const link = page.getByRole('link', { name: 'Open this memory' });
    const first = new URL((await link.getAttribute('href')) ?? '', ui.origin).searchParams.get(
      'line',
    );
    expect(first).toBeTruthy();
    await page.getByRole('button', { name: 'Correct it' }).click();
    const correct = page.getByRole('dialog', { name: 'Correct a memory' });
    const text = correct.getByLabel('What should it say instead?');
    await expect(text).toHaveValue('The launch is on Thursday');
    await text.fill('The launch is on Friday');
    await correct.getByLabel('Where or when was this said?').fill('release review');
    await expect(correct.getByRole('button', { name: 'Save' })).toBeEnabled();
    // Another process writes to the same note meanwhile.
    const read = call(root, ['--as', 'person:alice'], 'read', {
      vault: VAULT,
      note: NOTE,
    }) as { loc: { checksum: string } };
    call(root, ['--as', 'person:alice'], 'note_append', {
      vault: VAULT,
      note: NOTE,
      expected_checksum: read.loc.checksum,
      observations: [
        {
          category: 'fact',
          text: 'The venue is booked',
          provenance: 'stated',
          unsourced: 'said so',
        },
      ],
    });
    const stale = observations(root);
    expect(stale).toHaveLength(2);
    const files = vaultDigest(root);
    await page.keyboard.press('ControlOrMeta+Enter');
    await expect(correct.getByRole('region', { name: 'What changed' })).toContainText(
      'The venue is booked',
    );
    await expect(text).toHaveValue('The launch is on Friday');
    // Nothing was written, to this note or any other file.
    expect(vaultDigest(root)).toEqual(files);
    await expectAccessible(page, 'the comparison after a stale edit');

    // Saved again, now that the change was shown: the correction is there once.
    await expect(correct.getByRole('button', { name: /^Save/ })).toBeEnabled();
    await page.keyboard.press('ControlOrMeta+Enter');
    await expect(page.getByRole('dialog', { name: 'Memory saved' })).toBeVisible();
    const after = observations(root);
    expect(after.slice(0, 2)).toEqual(stale);
    expect(after).toHaveLength(3);
    expect(after[2]).toContain(
      `[supersedes] The launch is on Friday, replacing [[Launch date#^${first}]]`,
    );
  });
});
