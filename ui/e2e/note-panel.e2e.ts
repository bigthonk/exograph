// The panel of the selected note says first what the note says (issue 827): its current
// sentence is in sight with nothing scrolled, also when the panel opens by itself on the
// note an assistant has just saved, and what was replaced comes after what replaced it.
// Choosing a line brings the start of its evidence into sight as well (issue 834).

import type { Locator, Page } from '@playwright/test';

import {
  StdioAgent,
  answered,
  removeRoot,
  run,
  startUi,
  tempRoot,
  type UiServer,
} from './support/exograph.ts';
import { expect, open, test } from './support/classic.ts';

const AT = { vault: 'person/alice', note: 'kestrel.md' };
const STATED = { provenance: 'stated', unsourced: 'Alice said so' };
const THURSDAY = 'Kestrel launches on Thursday 2027-06-03.';
const FRIDAY = 'Kestrel launches on Friday 2027-06-04.';
/** The index looks at the files every few seconds, and the page reads for 15 after a write. */
const SHOWN = { timeout: 30_000 };

/** The windows of issues 827 and 834. */
const WINDOWS = [
  [1920, 1080],
  [1600, 900],
  [1440, 900],
  [1536, 864],
  [1366, 768],
  [1280, 720],
  [390, 844],
  [360, 640],
] as const;

interface Written {
  written: Array<{ line_id: string }>;
}

/** A tool call in the assistant's place; its answer. */
async function calls<T>(agent: StdioAgent, tool: string, args: object): Promise<T> {
  const message = await agent.call(tool, args);
  expect(answered(message), JSON.stringify(message)).toBe(true);
  return (message as { result: { structuredContent: T } }).result.structuredContent;
}

const beside = (page: Page, title = 'Kestrel') => page.getByRole('complementary', { name: title });
const options = (page: Page, title = 'Kestrel') =>
  beside(page, title)
    .getByRole('listbox', { name: `Lines of ${title}` })
    .getByRole('option');

/** Whether all of the words are in sight: in the window, with nothing over them or cutting them. */
const inSight = (words: Locator) =>
  words.evaluate((node) => {
    const range = document.createRange();
    range.selectNodeContents(node);
    // One box for each line the words take.
    const boxes = [...range.getClientRects()];
    return (
      boxes.length > 0 &&
      boxes.every(({ left, right, top, bottom }) =>
        [top + 1, (top + bottom) / 2, bottom - 1].every((y) =>
          [left + 1, (left + right) / 2, right - 1].every((x) => {
            const at = document.elementFromPoint(x, y);
            return at !== null && node.contains(at);
          }),
        ),
      )
    );
  });

/** Whether the panel and everything in it is at its top. */
const unscrolled = (page: Page) =>
  beside(page).evaluate((panel) =>
    [panel, ...panel.querySelectorAll('*')].every((node) => node.scrollTop === 0),
  );

test.describe('the panel of a note on the Atlas', () => {
  test('its current sentence is in sight in windows of many sizes, with nothing scrolled', async ({
    page,
  }) => {
    const root = tempRoot('note-panel');
    let ui: UiServer | undefined;
    let agent: StdioAgent | undefined;
    try {
      run(['init', '--root', root, '--name', 'alice', '--no-clients']);
      ui = await startUi(root, 'person:alice');
      await page.setViewportSize({ width: 1280, height: 720 });
      const listening = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/events');
      await open(page, ui, '/');
      await listening;
      await page.getByRole('button', { name: 'Open Atlas' }).click();
      await expect(page.getByRole('heading', { name: 'No notes on the map yet' })).toBeVisible();

      // Beside the first steps left open, the first note opens its panel by itself, and the
      // panel says what was saved.
      agent = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
      // Keep the correction on the first day even if the run crosses midnight.
      const date = '2026-11-28';
      const first = await calls<Written>(agent, 'note_append', {
        ...AT,
        title: 'Kestrel',
        observations: [{ ...STATED, category: 'decision', text: THURSDAY, date }],
      });
      await expect(options(page)).toHaveCount(1, SHOWN);
      await expect.poll(() => inSight(options(page).getByText(THURSDAY))).toBe(true);
      expect(await unscrolled(page)).toBe(true);

      let checksum = '';
      await expect(async () => {
        ({
          loc: { checksum },
        } = await calls<{ loc: { checksum: string } }>(agent as StdioAgent, 'read', AT));
      }).toPass(SHOWN);
      await calls(agent, 'note_append', {
        ...AT,
        expected_checksum: checksum,
        observations: [
          {
            ...STATED,
            category: 'supersedes',
            date,
            text: `${FRIDAY} Replaces [[Kestrel#^${first.written[0]?.line_id ?? ''}]]`,
          },
        ],
      });
      // The correction takes the first place, with no reload.
      await expect(options(page)).toHaveCount(2, SHOWN);
      await expect(options(page).first()).toContainText(FRIDAY, SHOWN);
      await expect(options(page).last()).toContainText('superseded');
      await expect.poll(() => inSight(options(page).getByText(FRIDAY))).toBe(true);
      expect(await unscrolled(page)).toBe(true);

      for (const [width, height] of WINDOWS) {
        await test.step(`${String(width)}x${String(height)}`, async () => {
          await page.setViewportSize({ width, height });
          if (ui) await open(page, ui, '/atlas?vault=person%2Falice&folder=%2F&note=kestrel.md');
          await expect(options(page)).toHaveCount(2, SHOWN);
          await expect.poll(() => inSight(options(page).getByText(FRIDAY))).toBe(true);
          expect(await unscrolled(page)).toBe(true);
          // What it holds is counted below its lines.
          const counts = beside(page).locator('dl');
          await expect(counts).toContainText('2 stated');
          await counts.scrollIntoViewIfNeeded();
          await expect(counts).toBeInViewport();

          await options(page).getByText(THURSDAY).click();
          const card = beside(page).getByRole('region', { name: 'Decision focus' });
          const when = card.getByText(
            `Current on ${date} only: a newer line replaces it that day`,
            {
              exact: true,
            },
          );
          await expect.poll(() => inSight(when)).toBe(true);
        });
      }
    } finally {
      await agent?.stop();
      await ui?.stop();
      removeRoot(root);
    }
  });

  test('choosing a line brings into sight from when it holds and when it was written', async ({
    page,
  }) => {
    const root = tempRoot('note-line');
    let ui: UiServer | undefined;
    let agent: StdioAgent | undefined;
    try {
      run(['init', '--root', root, '--name', 'alice', '--no-clients']);
      agent = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
      const facts = Array.from({ length: 12 }, (_, i) => ({
        ...STATED,
        category: 'fact',
        text: `Part ${String(i + 1)} of the cargo is on board.`,
      }));
      // A short note, and one whose list is longer than its box.
      const notes = [
        ['Kestrel', 'kestrel.md', []],
        ['Osprey', 'osprey.md', facts],
      ] as const;
      for (const [title, note, more] of notes)
        await calls(agent, 'note_append', {
          vault: AT.vault,
          note,
          title,
          observations: [
            { ...STATED, category: 'decision', text: THURSDAY },
            ...more,
            { ...STATED, category: 'decision', text: FRIDAY },
          ],
        });
      ui = await startUi(root, 'person:alice');

      for (const [width, height] of WINDOWS)
        for (const [title, note, more] of notes)
          await test.step(`${note} at ${String(width)}x${String(height)}`, async () => {
            await page.setViewportSize({ width, height });
            if (ui) await open(page, ui, `/atlas?vault=person%2Falice&folder=%2F&note=${note}`);
            await expect(options(page, title)).toHaveCount(more.length + 2, SHOWN);
            const hint = beside(page, title).getByText('Select a line to see its evidence');
            await expect(hint).toBeVisible();
            const card = beside(page, title).getByRole('region', { name: 'Decision focus' });
            const row = (words: string) => options(page, title).filter({ hasText: words });
            const startsInSight = async (words: string) => {
              await expect(row(words)).toHaveAttribute('aria-selected', 'true');
              await expect(hint).toHaveCount(0);
              await expect(card).toContainText(words);
              for (const when of [
                /^Current from \d{4}-\d{2}-\d{2}, with no end$/,
                /^Written \d{4}-/,
              ])
                await expect.poll(() => inSight(card.getByText(when))).toBe(true);
              // The chips of the line chosen stay beside them, so it is plain whose they are.
              const chip = row(words).getByText('stated', { exact: true });
              await expect.poll(() => inSight(chip)).toBe(true);
            };
            await row(FRIDAY).click();
            await startsInSight(FRIDAY);
            if (more.length === 0) {
              // The other row, now that a line is selected.
              await row(THURSDAY).click();
              await startsInSight(THURSDAY);
            } else {
              // In the long note that row was far down until the list shrank. The page also
              // opens at it.
              await page.reload();
              await startsInSight(FRIDAY);
            }
          });
    } finally {
      await agent?.stop();
      await ui?.stop();
      removeRoot(root);
    }
  });
});
