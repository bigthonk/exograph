// The panel of the selected note says first what the note says (issue 827): its current
// sentence is in sight with nothing scrolled, also when the panel opens by itself on the
// note an assistant has just saved, and what was replaced comes after what replaced it.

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
import { expect, open, test } from './support/test.ts';

const AT = { vault: 'person/alice', note: 'kestrel.md' };
const STATED = { provenance: 'stated', unsourced: 'Alice said so' };
const THURSDAY = 'Kestrel launches on Thursday 2027-06-03.';
const FRIDAY = 'Kestrel launches on Friday 2027-06-04.';
/** The index looks at the files every few seconds, and the page reads for 15 after a write. */
const SHOWN = { timeout: 30_000 };

/** The windows of issue 827. */
const WINDOWS = [
  [1920, 1080],
  [1440, 900],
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

const beside = (page: Page) => page.getByRole('complementary', { name: 'Kestrel' });
const options = (page: Page) =>
  beside(page).getByRole('listbox', { name: 'Lines of Kestrel' }).getByRole('option');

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
      const first = await calls<Written>(agent, 'note_append', {
        ...AT,
        title: 'Kestrel',
        observations: [{ ...STATED, category: 'decision', text: THURSDAY }],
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
        });
      }
    } finally {
      await agent?.stop();
      await ui?.stop();
      removeRoot(root);
    }
  });
});
