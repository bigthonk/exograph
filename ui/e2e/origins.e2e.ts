// The origins behind a line (issue 879) against the real server: five citations that rest
// on two reports, one report cited three ways, and a trace that cannot reach every end.
// The notes are those of examples/source-lineage, and so are the counts expected of them.

import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Locator, Page } from '@playwright/test';

import {
  type UiServer,
  makeFixtureRoot,
  removeRoot,
  startUi,
  syncWithRepositories,
} from './support/exograph.ts';
import { KNOWN, TIDEPOOL, addRepository } from './support/tidepool.ts';
import { expect, expectAccessible, newContext, open, test } from './support/test.ts';

const says = (words: string, by: string, ...cited: string[]) =>
  `- [status] ${words} #stated (by:${by} 2026-03-20) ${cited.map((t) => `src:[[${t}]]`).join(' ')} (2026-03-20)`;

const REPEATED = 'The lift is closed, by three reports';
const FIVE = 'The lift is closed, by five reports';
const PARTIAL = 'The lift is closed, by what was heard';
const NAMESAKE = 'The desk opens at nine';
const HIDDEN = 'The desk closes at noon';
const BY_NAME = 'The desk moved upstairs';
const PINNED = 'Ten items earn the bulk price';

const NOTES: Record<string, [title: string, text: string]> = {
  'sources/notice': ['Notice', 'City Lifts announced the closure.'],
  'sources/visit': ['Visit', 'Priya saw the doors taped over.'],
  digest: ['Digest', says('Lift closed.', 'editor', 'Notice')],
  scout: ['Scout', says('Lift closed.', 'scout', 'Digest')],
  paper: ['Paper', says('Lift closed.', 'press', 'Notice')],
  loop: ['Loop', says('Lift closed.', 'echo', 'Loop back')],
  back: ['Loop back', says('Lift closed.', 'relay', 'Loop')],
  // Two sources of one title.
  'sources/walk-east': ['Walk', 'The desk was open at nine.'],
  'sources/walk-west': ['Walk', 'The desk was shut.'],
  // Two more, beside a note of that name, which `Round.md` and not `Round` means.
  'sources/round-one': ['Round', 'The desk was shut at noon.'],
  'sources/round-two': ['Round', 'The desk was open at noon.'],
  Round: ['Round', says('Doors seen.', 'scout', 'Visit')],
  desk: [
    'Desk',
    [
      says(NAMESAKE, 'alice', 'Walk'),
      says(HIDDEN, 'alice', 'Round', 'Round.md'),
      says(BY_NAME, 'alice', 'walk-east', 'Notice#Closure'),
    ].join('\n'),
  ],
  claims: [
    'Claims',
    [
      says(REPEATED, 'alice', 'Notice', 'Digest', 'Scout'),
      says(FIVE, 'alice', 'Notice', 'Digest', 'Scout', 'Paper', 'Visit'),
      says(PARTIAL, 'alice', 'Loop', 'Missing', 'Visit'),
    ].join('\n'),
  ],
};

const TRACE = 'Trace to recorded origins';

async function select(page: Page, server: UiServer, text: string, note = 'claims.md') {
  await open(page, server, `/inspect?vault=org&note=${note}`);
  await page.getByRole('listbox').first().getByRole('option', { name: text }).click();
  await expect(page.getByRole('blockquote')).toContainText(text);
}

/** Nothing in `part` is wider than it, so nothing is cut off or needs a sideways scroll. */
async function expectFits(part: Locator) {
  const over = await part.evaluate((el) => {
    const { left, right } = el.getBoundingClientRect();
    return [...el.querySelectorAll('*')].flatMap((child) => {
      const box = child.getBoundingClientRect();
      return box.width > 1 && (box.right > right + 1 || box.left < left - 1)
        ? [`${child.tagName} ${child.textContent.slice(0, 40)}`]
        : [];
    });
  });
  expect(over).toEqual([]);
}

test.describe('the origins behind a line', () => {
  let root = '';
  let commit = '';
  let alice: UiServer | null = null;
  const server = () => {
    if (!alice) throw new Error('no server');
    return alice;
  };

  test.beforeAll(async () => {
    root = makeFixtureRoot('origins', { atlasNotes: 3 });
    const org = join(root, 'vaults', 'org');
    mkdirSync(join(org, 'sources'), { recursive: true });
    for (const [name, [title, text]] of Object.entries(NOTES)) {
      writeFileSync(join(org, `${name}.md`), `# ${title}\n\n${text}\n`);
    }
    // Two notes pin one file, one by its lines and one by its symbol.
    const code = `code://${TIDEPOOL}/${KNOWN.path}`;
    commit = addRepository(root);
    writeFileSync(
      join(org, 'bulk.md'),
      `# Bulk\n\n- [rule] Bulk starts at ten #stated ${code}#${KNOWN.symbol}@${commit} (2026-03-20)\n`,
    );
    writeFileSync(
      join(org, 'price.md'),
      `# Price\n\n- [rule] ${PINNED} #stated src:[[Bulk]] ${code}#L16@${commit} (2026-03-20)\n`,
    );
    syncWithRepositories(root);
    alice = await startUi(root, 'person:alice');
  });

  test.afterAll(async () => {
    await alice?.stop();
    if (root) removeRoot(root);
  });

  test('five citations are two origins, asked for once and in twelve requests', async ({
    page,
  }) => {
    const asked: Array<{ path: string; body: string }> = [];
    page.on('request', (request) => {
      const { pathname } = new URL(request.url());
      if (pathname.startsWith('/api/')) {
        asked.push({ path: pathname, body: request.postData() ?? '' });
      }
    });
    await select(page, server(), FIVE);
    const panel = page.getByRole('complementary', { name: 'Why this line' });
    await expect(panel).toContainText('No line you can read points at this one.');
    await expect(panel).toContainText('No write was recorded for this line');
    const walk = () => asked.filter(({ body }) => /"kind":\["relation","anchor"\]/.test(body));
    expect(walk()).toEqual([]);

    asked.length = 0;
    await panel.getByRole('button', { name: TRACE }).click();
    const origins = panel.getByRole('list', { name: 'Visible origins' });
    await expect(panel).toContainText('5 citation paths lead to 2 recorded origins.');
    await expect(panel).toContainText('they are not separate confirmations');
    await expect(origins.locator('summary')).toHaveText([
      /notice\s*org\/sources\/notice\.md\s*· 4 paths/,
      /visit\s*org\/sources\/visit\.md\s*· 1 path$/,
    ]);
    const calls = asked.filter(({ path }) => path === '/api/read' || path === '/api/links');
    expect(calls).toHaveLength(12);
    expect(walk()).toHaveLength(4);

    // A path leads to the line it goes through, and to the source it ends at.
    await origins.getByText('4 paths').click();
    const longest = origins
      .getByRole('list', { name: 'Citation paths' })
      .first()
      .locator('> li')
      .last();
    await expect(longest.getByRole('link')).toHaveText(['scout', 'digest', 'notice']);
    await longest.getByRole('link', { name: 'digest' }).click();
    await expect(page).toHaveURL(/note=digest\.md&line=[0-9a-f]{12}/);
    await expect(panel.getByRole('blockquote')).toContainText('Lift closed.');
    await expect(panel.getByRole('button', { name: TRACE })).toBeVisible();
    await page.goBack();
    await expect(panel.getByRole('blockquote')).toContainText(FIVE);
  });

  test('one origin cited three ways is one, and a trace that stopped says where', async ({
    page,
  }) => {
    await select(page, server(), REPEATED);
    const panel = page.getByRole('complementary', { name: 'Why this line' });
    await panel.getByRole('button', { name: TRACE }).click();
    await expect(panel).toContainText('3 citation paths lead to the same recorded origin.');
    await page.getByRole('listbox').first().getByRole('option', { name: PARTIAL }).click();
    await expect(panel.getByRole('blockquote')).toContainText(PARTIAL);
    // The answer for the line before went with it.
    await expect(panel).not.toContainText('citation paths lead');
    await panel.getByRole('button', { name: TRACE }).click();
    await expect(panel).toContainText(
      'Incomplete: 1 citation path leads to 1 recorded origin so far.',
    );
    const stopped = panel.getByRole('list', { name: 'What was not followed to an origin' });
    await expect(stopped.locator('> li')).toHaveCount(2);
    await expect(stopped).toContainText(
      'This line names a source or line that leads to nothing here.',
    );
    await expect(stopped).toContainText('the citations go round in a circle');
  });

  test('a title that two sources have does not pass for a whole answer', async ({ page }) => {
    await select(page, server(), NAMESAKE, 'desk.md');
    const group = page.getByRole('group', { name: 'Recorded origins' });
    await group.getByRole('button', { name: TRACE }).click();
    await expect(group.getByRole('status')).toContainText('Incomplete: 1 citation path leads');
    await expect(group).toContainText('This line cites by a name that several notes have.');

    // Nor when the note beside the two sources is cited as well.
    await select(page, server(), HIDDEN, 'desk.md');
    await group.getByRole('button', { name: TRACE }).click();
    await expect(group.getByRole('status')).toContainText('Incomplete: 2 citation paths lead');
    await expect(group).toContainText('This line cites by a name that several notes have.');

    // A file name that one source has, and a title with a heading, are certain.
    await select(page, server(), BY_NAME, 'desk.md');
    await group.getByRole('button', { name: TRACE }).click();
    await expect(group.getByRole('status')).toHaveText(
      '2 citation paths lead to 2 recorded origins.',
    );
  });

  test('two pins of one file are one origin, which opens at the pinned revision', async ({
    page,
  }) => {
    await select(page, server(), PINNED, 'price.md');
    const group = page.getByRole('group', { name: 'Recorded origins' });
    await group.getByRole('button', { name: TRACE }).click();
    await expect(group).toContainText('2 citation paths lead to the same recorded origin.');
    await group.getByText('· 2 paths').click();
    const pins = group
      .getByRole('list', { name: 'Citation paths' })
      .getByRole('link', { name: KNOWN.path });
    await expect(pins).toHaveText([`${KNOWN.path}#L16`, `${KNOWN.path}#${KNOWN.symbol}`]);
    await pins.first().click();
    const reader = page.getByRole('region', { name: KNOWN.path });
    await expect(reader).toContainText(`commit ${commit.slice(0, 10)}`);
    await expect(reader.getByRole('table')).toContainText(`pub fn ${KNOWN.symbol}`);
  });

  for (const theme of ['light', 'dark'] as const) {
    test(`is reached and read by keyboard, beside the note and on a phone, ${theme}`, async ({
      browser,
    }) => {
      const context = await newContext(browser, {
        colorScheme: theme,
        viewport: { width: 1440, height: 900 },
      });
      const page = await context.newPage();
      for (const width of [1440, 360]) {
        await page.setViewportSize({ width, height: 800 });
        for (const line of [FIVE, PARTIAL]) {
          await select(page, server(), line);
          const group = page.getByRole('group', { name: 'Recorded origins' });
          const trace = group.getByRole('button', { name: TRACE });
          await trace.focus();
          await page.keyboard.press('Enter');
          await expect(group.getByRole('status')).toContainText('citation path');
          // The focus stays on the button, and the first origin is one Tab on.
          await expect(group.getByRole('button', { name: 'Trace again' })).toBeFocused();
          await page.keyboard.press('Tab');
          const first = group.locator('summary').first();
          await expect(first).toBeFocused();
          await page.keyboard.press('Enter');
          await page.keyboard.press('Tab');
          await expect(group.getByRole('link').first()).toBeFocused();
          for (const summary of await group.locator('summary').all()) {
            if (await summary.evaluate((el) => !el.parentElement?.hasAttribute('open')))
              await summary.press('Enter');
          }
          await expectFits(group);
          await expectAccessible(page, `origins at ${String(width)} px (${theme})`);
        }
      }
      await context.close();
    });
  }
});
