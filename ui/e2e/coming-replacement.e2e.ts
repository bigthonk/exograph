// A decision whose correction starts on a later day still holds today, and every view says so
// (issue 850): none calls it superseded, and those that name the correction give its day.

import { answered, removeRoot, run, startUi, tempRoot, StdioAgent } from './support/exograph.ts';
import type { UiServer } from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/classic.ts';

const VAULT = 'person/alice';
const PHONE = 'Support answers by phone.';
const EMAIL = 'Support answers by email.';
const CHAT = 'Billing answers by chat.';
const LETTER = 'Billing answers by letter.';
const SHOWN = { timeout: 30_000 };

/** The day `days` from now, by the clock the server and the page share. */
function dayIn(days: number): string {
  const now = new Date();
  const at = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
  const two = (n: number) => String(n).padStart(2, '0');
  return `${String(at.getFullYear())}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
}

test('a decision that still holds is not called superseded in any view, and the day it is replaced is given', async ({
  page,
}) => {
  const root = tempRoot('coming-replacement');
  let ui: UiServer | undefined;
  let agent: StdioAgent | undefined;
  try {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    const server = (ui = await startUi(root, 'person:alice'));
    const writer = (agent = await StdioAgent.start(root, 'agent:claude-code', 'person:alice'));
    const at = { vault: VAULT, note: 'policy.md' };
    const said = { provenance: 'stated', unsourced: 'Alice said so' };
    const lines = async () => {
      const { body } = await server.api('read', { ...at, verbosity: 'detailed' });
      return body as {
        loc: { checksum: string };
        text: string;
        lines: { loc: { line_id: string; lines: [number, number] }; superseded_by?: unknown[] }[];
      };
    };
    const find = ({ text, lines: all }: Awaited<ReturnType<typeof lines>>, words: string) => {
      const number = text.split('\n').findIndex((raw) => raw.includes(words)) + 1;
      return all.find(({ loc }) => loc.lines[0] === number);
    };
    const append = async (args: Record<string, unknown>) => {
      const answer = await writer.call('note_append', { ...at, ...args });
      expect(answered(answer), JSON.stringify(answer)).toBe(true);
    };
    await append({
      title: 'Policy',
      observations: [
        { ...said, category: 'decision', text: PHONE },
        { ...said, category: 'decision', text: CHAT },
      ],
    });
    const ids = { phone: '', chat: '' };
    await expect(async () => {
      const note = await lines();
      ids.phone = find(note, PHONE)?.loc.line_id ?? '';
      ids.chat = find(note, CHAT)?.loc.line_id ?? '';
      expect(ids.phone && ids.chat).toBeTruthy();
    }).toPass(SHOWN);
    // One line is replaced in 20 days, and the other today.
    const later = dayIn(20);
    await append({
      expected_checksum: (await lines()).loc.checksum,
      observations: [
        {
          ...said,
          category: 'supersedes',
          text: `${EMAIL} Replaces [[Policy#^${ids.phone}]]`,
          effective_from: later,
        },
        { ...said, category: 'supersedes', text: `${LETTER} Replaces [[Policy#^${ids.chat}]]` },
      ],
    });
    await expect(async () => {
      const note = await lines();
      for (const words of [PHONE, CHAT])
        expect(find(note, words)?.superseded_by, words).toHaveLength(1);
    }).toPass(SHOWN);
    const coming = `Will be replaced from ${later}`;

    for (const [width, height] of [
      [1440, 900],
      [390, 844],
    ] as const)
      await test.step(`${String(width)}x${String(height)}`, async () => {
        await page.setViewportSize({ width, height });
        const panel = page.getByRole('complementary', { name: 'Policy' });
        const row = (words: string) =>
          panel.getByRole('listbox', { name: 'Lines of Policy' }).getByRole('option', {
            name: words,
          });
        const mark = '[data-mark="superseded"]';

        // The panel of the note on the Atlas, and the card of the line.
        await open(page, server, '/atlas?vault=person%2Falice&folder=%2F&note=policy.md');
        await expect(row(CHAT).locator(mark)).toBeVisible();
        await expect(row(CHAT).locator('.line-through')).toHaveCount(1);
        await expect(row(PHONE)).toBeVisible();
        await expect(row(PHONE).locator(`${mark}, .line-through`)).toHaveCount(0);
        await expect(panel.getByText('1 superseded line', { exact: true })).toBeAttached();
        await row(PHONE).click();
        const card = panel.getByRole('region', { name: 'Decision focus' });
        await expect(card.getByText(new RegExp(`^Current .* until ${later}$`))).toBeVisible();
        await expect(card.getByText(`${coming} by`)).toBeVisible();
        await expect(card.getByText(EMAIL)).toBeVisible();
        await expect(card.locator(mark)).toHaveCount(0);
        await expectAccessible(page, `/atlas with a line replaced later (${String(width)})`);

        // The search on the map.
        const matches = page.getByRole('list', { name: 'Matching lines' });
        await open(page, server, '/atlas?q=phone&vault=person%2Falice&note=policy.md');
        await expect(matches.getByText(coming)).toBeVisible();
        await expect(matches.locator(mark)).toHaveCount(0);
        await expect(matches.getByRole('link', { name: /^Open replacement/ })).toHaveCount(0);
        await open(page, server, '/atlas?q=chat&vault=person%2Falice&note=policy.md');
        await expect(matches.locator(mark)).toBeVisible();

        // Search and the command palette.
        await open(page, server, '/search?q=answers');
        const results = page.getByRole('list', { name: 'Search results' }).getByRole('listitem');
        const hit = (words: string) => results.filter({ hasText: words });
        await expect(hit(CHAT).getByText('superseded', { exact: true })).toBeVisible();
        await expect(hit(PHONE).getByText(coming)).toBeVisible();
        await expect(hit(PHONE).getByText('superseded', { exact: true })).toHaveCount(0);
        await page.keyboard.press('ControlOrMeta+k');
        await page.keyboard.type('answers');
        const offered = page.getByRole('dialog').getByRole('option');
        await expect(offered.filter({ hasText: CHAT }).locator(mark)).toBeVisible();
        await expect(offered.filter({ hasText: PHONE })).toContainText(coming);
        await expect(offered.filter({ hasText: PHONE }).locator(mark)).toHaveCount(0);
        await page.keyboard.press('Escape');

        // The Inspector and the briefing say the same.
        await open(page, server, `/inspect?vault=person%2Falice&note=policy.md&line=${ids.phone}`);
        const inspected = (words: string) => page.getByRole('option', { name: words });
        await expect(inspected(CHAT).locator(mark)).toBeVisible();
        await expect(inspected(PHONE)).toBeVisible();
        await expect(inspected(PHONE).locator(mark)).toHaveCount(0);
        await open(page, server, '/briefing');
        await expect(page.getByRole('main').getByText(`${coming} by`).first()).toBeVisible();
      });
  } finally {
    await agent?.stop();
    await ui?.stop();
    removeRoot(root);
  }
});
