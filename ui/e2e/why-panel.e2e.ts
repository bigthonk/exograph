// The Why panel (issue 373, design spec 8.3) against the real server: is a line a person's
// decision or an assistant's guess, what does it cite, was it replaced, and can its source
// still be opened? The lines are real writes: an agent over stdio that was served more
// than it cites, a person through `note_append`, and one line in a file whose source is gone.

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

import type { Locator, Page } from '@playwright/test';

import { noteLines } from './support/disk.ts';
import {
  StdioAgent,
  type UiServer,
  call,
  makeFixtureRoot,
  removeRoot,
  startUi,
  sync,
} from './support/exograph.ts';
import { expect, expectAccessible, newContext, open, test } from './support/test.ts';

const VAULT = 'person/alice';
const GUESS = 'The renewal can wait until March';
const KEPT = 'The vendor will hold its price for a quarter';
const DECISION = 'We renew for one year in January';
const LOST = 'The vendor promised a named contact';
const ROWS = ['The desk opens at nine', 'The desk opens at ten', 'The desk opens at noon'] as const;

const href = (note: string) => `/inspect?${new URLSearchParams({ vault: VAULT, note }).toString()}`;

/** Opens `note` and selects the line that says `text`; returns the panel. */
async function why(page: Page, server: UiServer, note: string, text: string) {
  await open(page, server, href(note));
  await page.getByRole('listbox').first().getByRole('option', { name: text }).click();
  const panel = page.getByRole('complementary', { name: 'Why this line' });
  await expect(panel.getByRole('blockquote')).toContainText(text);
  return panel;
}

test.describe('the Why panel', () => {
  let root = '';
  let alice: UiServer | null = null;
  const server = () => {
    if (!alice) throw new Error('no server');
    return alice;
  };

  test.beforeAll(async () => {
    root = makeFixtureRoot('why', { atlasNotes: 3 });
    const agent = await StdioAgent.start(root, 'agent:alice-assistant', 'person:alice');
    try {
      // Served in the session: the source it will cite, and a handbook note it will not.
      await agent.call('read', { vault: VAULT, note: 'sources/vendor-call.md' });
      await agent.call('read', { vault: 'org', note: 'handbook/deploy-policy.md' });
      const inferred = (text: string) => ({
        category: 'plan',
        text,
        provenance: 'inferred',
        sources: [{ title: 'Vendor call 2026-12-04' }],
        date: '2026-12-04',
      });
      await agent.call('note_append', {
        vault: VAULT,
        note: 'renewal.md',
        title: 'Renewal',
        observations: [inferred(GUESS), inferred(KEPT)],
      });
    } finally {
      await agent.stop();
    }
    sync(root);
    const asAlice = ['--as', 'person:alice'];
    const read = call(root, asAlice, 'read', {
      vault: VAULT,
      note: 'renewal.md',
      verbosity: 'detailed',
    }) as { lines: Array<{ loc: { line_id: string } }> };
    const guess = read.lines[0]?.loc.line_id ?? '';
    expect(guess).toMatch(/^[0-9a-f]{12}$/);
    call(root, asAlice, 'note_append', {
      vault: VAULT,
      note: 'renewal-decision.md',
      title: 'Renewal decision',
      observations: [
        {
          category: 'supersedes',
          text: `${DECISION}, replacing [[Renewal#^${guess}]]`,
          provenance: 'stated',
          sources: [{ title: 'Vendor call 2026-12-04' }],
          date: '2026-12-10',
        },
      ],
    });
    const lost = join(root, 'vaults', VAULT, 'lost.md');
    mkdirSync(dirname(lost), { recursive: true });
    writeFileSync(
      lost,
      `---\ntitle: Lost\ntype: note\n---\n# Lost\n\n- [fact] ${LOST} #stated src:[[Minutes that were deleted]] (2026-12-04)\n`,
    );
    writeFileSync(
      join(dirname(lost), 'rows.md'),
      `---\ntitle: Rows\ntype: note\n---\n# Rows\n\n${ROWS.map((row) => `- [fact] ${row} #stated (2026-12-04)\n`).join('')}`,
    );
    sync(root);
    alice = await startUi(root, 'person:alice');
  });

  test.afterAll(async () => {
    await alice?.stop();
    if (root) removeRoot(root);
  });

  test('a person’s decision reads as theirs, and its source opens and leads back', async ({
    page,
  }) => {
    const panel = await why(page, server(), 'renewal-decision.md', DECISION);
    await expect(panel.getByRole('heading', { level: 2, name: 'You stated this' })).toBeVisible();
    await expect(panel.getByRole('region', { name: 'Author' })).toContainText('alice, a person');
    await expect(panel.getByRole('button', { name: /^Correct/ })).toBeVisible();
    await panel.getByRole('link', { name: 'Open source Vendor call 2026-12-04' }).click();
    // The very note the server resolved the citation to.
    await expect(page).toHaveURL(/note=sources%2Fvendor-call\.md/);
    await expect(
      page.getByRole('heading', { level: 2, name: 'Vendor call 2026-12-04' }),
    ).toBeVisible();
    await page.goBack();
    await expect(panel.getByRole('blockquote')).toContainText(DECISION);
  });

  test('an assistant’s inference reads as its own, with what it cites apart from what it was served', async ({
    page,
  }) => {
    const panel = await why(page, server(), 'renewal.md', KEPT);
    await expect(
      panel.getByRole('heading', {
        level: 2,
        name: 'alice-assistant, an AI assistant, inferred this',
      }),
    ).toBeVisible();
    await expect(panel).toContainText('You did not write it.');
    await expect(panel).toContainText('Current since 2026-12-04.');
    const evidence = panel.getByRole('region', { name: 'Evidence' });
    await expect(evidence).toContainText('Vendor call 2026-12-04');
    await expect(evidence).not.toContainText('deploy-policy');
    const served = panel.getByRole('region', { name: 'Served to the session' });
    await expect(served.getByRole('link', { name: 'deploy-policy' })).toBeVisible();
    await expect(served.getByRole('link', { name: 'vendor-call' })).toHaveCount(0);
    await expect(served).toContainText('Nothing records whether they were read or used.');
    // Ids wait for a click.
    await expect(panel.getByText('Line id')).toBeHidden();
    await panel.getByText('Technical details').click();
    await expect(panel.getByText('Line id')).toBeVisible();
  });

  test('a replaced line says so, and leads to the line that replaced it', async ({ page }) => {
    const panel = await why(page, server(), 'renewal.md', GUESS);
    await expect(panel).toContainText(
      'Replaced on 2026-12-10. It was current from 2026-12-04 until then.',
    );
    await panel.getByRole('link', { name: 'Open the line that replaced it' }).click();
    await expect(page).toHaveURL(/note=renewal-decision\.md&line=[0-9a-f]{12}/);
    await expect(panel.getByRole('heading', { level: 2, name: 'You stated this' })).toBeVisible();
    await expect(
      panel.getByRole('list', { name: 'Replacement chain, oldest first' }),
    ).toContainText(GUESS);
  });

  test('a source that is gone is said to be unavailable, and an unsigned line has no author', async ({
    page,
  }) => {
    const panel = await why(page, server(), 'lost.md', LOST);
    await expect(
      panel.getByRole('heading', { level: 2, name: 'An unnamed writer recorded this as stated' }),
    ).toBeVisible();
    const evidence = panel.getByRole('region', { name: 'Evidence' });
    await expect(evidence).toContainText('Minutes that were deleted');
    await expect(evidence).toContainText('Source unavailable');
    await expect(evidence.getByRole('link')).toHaveCount(0);
    await expect(panel).toContainText('No write was recorded for this line');
  });

  test('an edit before the panel follows the keys is of the line they marked', async ({ page }) => {
    // The page's clock, stopped below: the panel then waits until something is done.
    await page.clock.install();
    // Chromium's own accessibility tree: Playwright's roles do not know `inert`.
    const cdp = await page.context().newCDPSession(page);
    const exposed = async (name: string) => {
      const { nodes } = await cdp.send('Accessibility.getFullAXTree');
      return nodes.filter(
        (n) => !n.ignored && n.role?.value === 'button' && String(n.name?.value).startsWith(name),
      ).length;
    };
    const ways = {
      Tab: async (correct: Locator) => {
        await page.keyboard.press('Tab');
        for (let i = 0; i < 20; i++) {
          if (await correct.evaluate((e) => e === document.activeElement)) break;
          await page.keyboard.press('Tab');
        }
        await expect(correct).toBeFocused();
        await page.keyboard.press('Enter');
      },
      mouse: async (correct: Locator, panel: Locator) => {
        const box = await panel.boundingBox();
        await page.mouse.move((box?.x ?? 0) + 40, (box?.y ?? 0) + 40);
        await correct.click();
      },
      shortcut: () => page.keyboard.press('c'),
    };
    for (const [way, edit] of Object.entries(ways))
      for (const [keys, text] of [
        [['j'], ROWS[1]],
        [['j', 'j'], ROWS[2]],
      ] as const)
        await test.step(`${keys.join(', ')}, then ${way}`, async () => {
          const panel = await why(page, server(), 'rows.md', ROWS[0]);
          const correct = panel.getByRole('button', { name: /^Correct/ });
          await expect(correct).toBeVisible();
          expect(await exposed('Correct')).toBe(1);
          await page.clock.pauseAt(await page.evaluate(() => Date.now() + 1000));
          const marked = page.getByRole('option', { selected: true });
          for (const [i, key] of keys.entries()) {
            await page.keyboard.press(key);
            await expect(marked).toContainText(ROWS[i + 1] ?? '');
          }
          // The line before is still drawn, for the eye only.
          await expect(panel).toContainText(ROWS[0]);
          expect(await exposed('Correct'), 'to a screen reader').toBe(0);
          await correct.evaluate((e) => {
            e.focus();
          });
          await expect(correct).not.toBeFocused();
          await edit(correct, panel);
          const replaced = page.getByRole('region', { name: 'The line you replace' });
          await expect(replaced).toContainText(text);
          await expect(marked).toContainText(text);
          await page.clock.resume();
        });
  });

  test('corrects a line by touch from Why this line on a phone', async ({ browser }) => {
    const context = await newContext(browser, {
      hasTouch: true,
      viewport: { width: 390, height: 844 },
    });
    try {
      const page = await context.newPage();
      await open(page, server(), href('rows.md'));
      const list = page.getByRole('listbox', { name: 'Lines of Rows' });
      await list.getByRole('option', { name: ROWS[0] }).tap();
      const drawer = page.getByRole('dialog', { name: 'Why this line' });
      await drawer.getByRole('button', { name: 'Close' }).tap();
      const whyButton = page.getByRole('button', { name: 'Why this line' });
      await whyButton.tap();
      const correct = drawer.getByRole('button', { name: /^Correct/ });
      await correct.tap();
      const dialog = page.getByRole('dialog', { name: /^Correct line / });
      const text = dialog.getByLabel('Text', { exact: true });
      await expect(text).toBeFocused();
      await page.keyboard.press('Escape');
      await expect(correct).toBeFocused();
      await page.keyboard.press('Escape');
      await expect(whyButton).toBeFocused();

      await whyButton.tap();
      const endorse = drawer.getByRole('button', { name: /^Endorse/ });
      await endorse.tap();
      const endorsement = page.getByRole('dialog', { name: /^Endorse line / });
      const words = endorsement.getByLabel('Text', { exact: true });
      await expect(words).toBeFocused();
      const draft = `Confirmed at the desk: ${await words.inputValue()}`;
      await words.fill(draft);
      await page.setViewportSize({ width: 1100, height: 800 });
      await expect(page.getByRole('complementary', { name: 'Why this line' })).toBeVisible();
      await expect(words).toHaveValue(draft);
      await page.setViewportSize({ width: 390, height: 844 });
      await expect(whyButton).toBeVisible();
      await expect(words).toHaveValue(draft);
      await expect(words).toBeFocused();
      await endorsement.getByRole('button', { name: 'Cancel' }).tap();
      await expect(endorse).toBeFocused();
      await page.keyboard.press('Escape');
      // The wide layout removed the original drawer opener. Fall back to the list.
      await expect(list).toBeFocused();

      await page.setViewportSize({ width: 1100, height: 800 });
      const sidebar = page.getByRole('complementary', { name: 'Why this line' });
      await sidebar.getByRole('button', { name: /^Correct/ }).tap();
      await expect(text).toBeFocused();
      await page.setViewportSize({ width: 390, height: 844 });
      await expect(whyButton).toBeVisible();
      await dialog.getByRole('button', { name: 'Cancel' }).tap();
      await expect(list).toBeFocused();

      await whyButton.tap();
      await correct.tap();
      await expect(text).toBeFocused();
      await text.tap();
      const corrected = (await text.inputValue()).replace('nine', 'eight');
      await text.fill(corrected);
      await dialog.getByText('Unsourced', { exact: true }).tap();
      await dialog.getByLabel('Where the owner stated it').fill('staff meeting');
      await dialog.getByRole('button', { name: 'Append' }).tap();
      await expect(list).toBeFocused();
      await expect(list.getByRole('option', { selected: true })).toContainText('opens at eight');
      expect(
        noteLines(root, VAULT, 'rows.md').filter((line) => line.includes('[supersedes]')),
      ).toEqual([expect.stringContaining(`[supersedes] ${corrected}`)]);
    } finally {
      await context.close();
    }
  });

  for (const theme of ['light', 'dark'] as const) {
    test(`passes axe beside the note and in the drawer, ${theme}, and Tab reaches every part`, async ({
      browser,
    }) => {
      const context = await newContext(browser, {
        colorScheme: theme,
        viewport: { width: 1440, height: 900 },
      });
      const page = await context.newPage();
      for (const [note, text] of [
        ['renewal.md', GUESS],
        ['lost.md', LOST],
      ] as const) {
        const panel = await why(page, server(), note, text);
        await panel.getByText('Technical details').click();
        await expectAccessible(page, `the Why panel of ${note} (${theme})`);
      }
      await page.setViewportSize({ width: 900, height: 900 });
      await open(page, server(), href('renewal.md'));
      await page.getByRole('listbox').first().getByRole('option', { name: KEPT }).click();
      const drawer = page.getByRole('dialog', { name: 'Why this line' });
      await expect(drawer.getByRole('link', { name: 'deploy-policy' })).toBeVisible();
      await expectAccessible(page, `the Why drawer (${theme})`);
      // The last stop is the disclosure at the end; one more Tab comes back to the first.
      const last = drawer.getByText('Technical details');
      const close = drawer.getByRole('button', { name: 'Close' });
      await close.focus();
      await page.keyboard.press('Shift+Tab');
      await expect(last).toBeFocused();
      await page.keyboard.press('Enter');
      await expect(drawer.getByText('Line id')).toBeVisible();
      await page.keyboard.press('Tab');
      await expect(close).toBeFocused();
      await context.close();
    });
  }
});
