// Search results by recorded origin (issue 885, design spec 8.2), on a real server: ten notes
// copy one decision from one source, and other sources speak of it as well. Invented content.

import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

import type { Page } from '@playwright/test';

import { call, removeRoot, startUi, sync, tempRoot, type UiServer } from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/test.ts';

const VAULT = 'org';
const COPIES = Array.from({ length: 10 }, (_, i) => `copy-${String(i + 1).padStart(2, '0')}`);
const DECISION = 'The ferry moves to the east quay';
const AGAINST =
  'After the soundings of the spring tide the ferry cannot use the east quay, which is too shallow for it at low water';
/** Two desks that wrote down the same words, each from a source of its own. */
const TWICE =
  'Everybody who spoke at the open evening in the hall wants the ferry to keep its old times when it uses the east quay';
/** What the source says that mira may not open. */
const CLOSED_WORDS = 'The lantern budget pays for the quay';
/** The note each of these files is, by the source its line cites. */
const ORIGIN: Record<string, string> = {
  ...Object.fromEntries(COPIES.map((name) => [name, 'harbour-minutes'])),
  survey: 'tide-survey',
  'north-desk': 'north-letter',
  'south-desk': 'south-letter',
};

function writeRoot(root: string): void {
  const write = (path: string, body: string) => {
    const file = join(root, 'vaults', VAULT, path);
    mkdirSync(dirname(file), { recursive: true });
    writeFileSync(file, body);
  };
  const note = (name: string, line: string) => {
    write(`${name}.md`, `---\ntitle: ${name}\n---\n\n- ${line}\n`);
  };
  mkdirSync(root, { recursive: true });
  writeFileSync(
    join(root, 'exograph.toml'),
    'schema = 2\norganisation = "harbor"\n\n[people.mira]\n\n[people.oda]\n',
  );
  for (const [name, text] of [
    ['harbour-minutes', 'The meeting agreed on the east side.'],
    ['tide-survey', 'Two metres at low water.'],
    ['north-letter', 'Please keep the old times.'],
    ['south-letter', 'Please keep the old times.'],
  ] as const)
    write(`sources/${name}.md`, `# ${name}\n\n${text}\n`);
  for (const name of COPIES) note(name, `[decision] ${DECISION} #stated src:[[harbour-minutes]]`);
  note('north-desk', `[fact] ${TWICE} #stated src:[[north-letter]]`);
  note('south-desk', `[fact] ${TWICE} #stated src:[[south-letter]]`);
  // Its source is in the vault of another person, which mira may not open.
  const plan = join(root, 'vaults', 'person', 'oda', 'sources', 'closed-plan.md');
  mkdirSync(dirname(plan), { recursive: true });
  writeFileSync(plan, `# closed-plan\n\n${CLOSED_WORDS}\n`);
  note(
    'closed',
    '[fact] A plan nobody here can open says that the ferry stays at the east quay for ten more years #stated src:[[closed-plan]]',
  );
}

/** The results that are whole in sight, by the note each is of. */
const inSight = (page: Page) =>
  page
    .getByRole('list', { name: 'Search results' })
    .locator(':scope > li > a')
    .evaluateAll((rows) =>
      rows.flatMap((row) => {
        const { top, bottom, left, right } = row.getBoundingClientRect();
        // Nothing lies over either end of it, such as a bar the list scrolls under.
        const seen =
          top >= 0 &&
          bottom <= window.innerHeight &&
          [top + 4, bottom - 4].every((y) =>
            row.contains(document.elementFromPoint((left + right) / 2, y)),
          );
        return seen
          ? [new URL((row as HTMLAnchorElement).href).searchParams.get('note') ?? '']
          : [];
      }),
    );
const sourcesOf = (notes: string[]) =>
  new Set(notes.flatMap((note) => ORIGIN[note.replace('.md', '')] ?? [])).size;

test.describe('search results by recorded origin', () => {
  let root = '';
  let server: UiServer;

  test.beforeAll(async ({ mode }) => {
    root = tempRoot(`origins-${mode}`);
    writeRoot(root);
    sync(root);
    server = await startUi(root, 'person:mira');
    // The line it contradicts is known by the id the server gives it.
    const { body } = await server.api('read', {
      vault: VAULT,
      note: 'copy-03.md',
      verbosity: 'detailed',
    });
    const id = (body as { lines: { loc: { line_id: string } }[] }).lines[0]?.loc.line_id ?? '';
    await server.stop();
    writeFileSync(
      join(root, 'vaults', VAULT, 'survey.md'),
      `---\ntitle: survey\n---\n\n- [contradiction] ${AGAINST} [[copy-03#^${id}]] #stated src:[[tide-survey]]\n`,
    );
    sync(root);
    server = await startUi(root, 'person:mira');
  });
  test.afterAll(async () => {
    await server.stop();
    removeRoot(root);
  });

  for (const [width, height] of [
    [1440, 900],
    [390, 844],
  ] as const)
    test(`fold ten copies under one and show the other sources, ${String(width)} pixels wide`, async ({
      page,
    }, info) => {
      await page.setViewportSize({ width, height });
      await open(page, server, '/search?q=ferry%20quay&scope=notes');
      const list = page.getByRole('list', { name: 'Search results' });
      const rows = list.locator(':scope > li > a');
      const group = page.getByRole('button', { name: 'Group by origin' });
      await expect(rows).toHaveCount(14);
      const ranked = await rows.evaluateAll((all) => all.map((row) => row.textContent));
      // The first screen as it opens, and with the list scrolled to the top of it.
      const counts = async () => {
        const opened = sourcesOf(await inSight(page));
        await list.evaluate((all) => {
          all.scrollIntoView({ block: 'start' });
        });
        const atList = sourcesOf(await inSight(page));
        await page.getByRole('main').evaluate((main) => {
          main.scrollTop = 0;
        });
        return { opened, atList };
      };
      const before = await counts();

      await group.click();
      await expect(
        page.getByText('4 recorded origins among 13 of them, 1 not fully known'),
      ).toBeVisible();
      await expect(rows).toHaveCount(5);
      const after = await counts();
      info.annotations.push({
        type: 'measurement',
        description: `${String(width)}x${String(height)}, recorded origins in sight: by rank ${JSON.stringify(before)}, grouped ${JSON.stringify(after)}`,
      });
      expect(before.atList).toBe(1);
      // A phone shows three rows of such lines, and one of them is of no known origin.
      expect(after.atList).toBeGreaterThanOrEqual(width > 1000 ? 4 : 2);
      expect(after.opened).toBeGreaterThanOrEqual(before.opened);
      const first = list.getByRole('listitem').first();
      await expect(first).toContainText(
        /Disagreement: survey \(hit \d+\) contradicts 1 of these 10 hits: “After the soundings/,
      );
      // The same words from two sources stay two hits, and a source nobody can open joins none.
      await expect(rows.filter({ hasText: TWICE })).toHaveCount(2);
      await expect(list.getByRole('listitem').filter({ hasText: 'A plan nobody' })).toContainText(
        'Origin not fully known: it cites something that is missing or not yours to open.',
      );
      const plan = { vault: 'person/oda', note: 'sources/closed-plan.md' };
      expect(JSON.stringify(call(root, ['--as', 'person:oda'], 'read', plan))).toContain(
        CLOSED_WORDS,
      );
      expect((await server.api('read', plan)).status).toBe(404);
      expect(await page.content()).not.toMatch(/lantern budget|person\/oda/);
      await expectAccessible(page, `/search grouped by origin (${String(width)})`);

      // Unfolded, a copy opened from the group, and Back to where it was.
      await first.getByRole('button', { name: 'Show 9 more hits with this origin' }).click();
      await expect(rows).toHaveCount(14);
      const copy = rows.filter({ hasText: 'copy-07' });
      await copy.click();
      await expect(page).toHaveURL(/\/inspect\?.*note=copy-07\.md/);
      await page.goBack();
      await expect(rows).toHaveCount(14);
      await expect(copy).toHaveAttribute('aria-current', 'true');
      await expect(copy).toBeFocused();
      await expect(copy).toBeInViewport();
      await expect(group).toHaveAttribute('aria-pressed', 'true');

      await group.click();
      await expect(page).toHaveURL(/\/search\?q=ferry(\+|%20)quay&scope=notes$/);
      // The address changes first, and the rows with the next render.
      await expect
        .poll(() => rows.evaluateAll((all) => all.map((row) => row.textContent)))
        .toEqual(ranked);
    });
});
