// welcome-1 (#374, #364). A real caller with no visible notes shares the root
// with a second person whose private memory must survive the whole sample.
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Page } from '@playwright/test';

import { vaultDigest } from './support/disk.ts';
import {
  identityTrust,
  removeRoot,
  run,
  startUi,
  startUis,
  sync,
  tempRoot,
  type UiServer,
} from './support/exograph.ts';
import { expect, expectAccessible, open, recordApi, test } from './support/test.ts';
import { CONFIG } from './support/vaults.ts';

const privateNote = /person\/bob|budget\.md|Private budget|Budget approved/i;

async function expectPrivateNoteHidden(page: Page) {
  await expect(page.locator('body')).not.toContainText(privateNote);
}

async function trySample(page: Page) {
  const sample = page.getByRole('button', { name: 'Try the sample' });
  await expect(sample).toBeVisible();
  await expectPrivateNoteHidden(page);
  await expectAccessible(page, 'First run');

  await page.keyboard.press('Tab');
  await expect(sample).toBeFocused();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog', { name: 'Sample memory' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Use release notes' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(dialog.getByText('Superseded')).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Follow the correction' })).toBeInViewport({
    ratio: 1,
  });
  await expect(dialog.getByText('The download uses the SQLite build.')).toBeVisible();
  await expect(dialog.getByText(/Exograph 0\.2\.0 shipped the portable Rust build/)).toBeVisible();
  await expect(dialog.getByText(/Maintainer · Stated · Release notes/)).toBeVisible();
  await expectPrivateNoteHidden(page);
  await expectAccessible(page, 'Sample correction');
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name: 'Reset sample' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(dialog.getByText(/Exograph 0\.2\.0 shipped the portable Rust build/)).toHaveCount(0);
  await expect(dialog.getByText(/Maintainer · Stated · Release notes/)).toHaveCount(0);
  await expectPrivateNoteHidden(page);
  await expect(dialog.getByText('The download uses the SQLite build.')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(sample).toBeFocused();
}

test('a clean install opens the welcome screen through the usual sign-in link', async ({
  page,
}) => {
  const root = tempRoot('fresh');
  let server: UiServer | undefined;
  try {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    server = await startUi(root, 'person:alice');
    await open(page, server, '/');
    const heading = page.getByRole('heading', { name: 'Welcome to Exograph' });
    await expect(heading).toBeVisible();
    await expect(page).toHaveURL(/\/atlas$/);
    // Issue 646: it has the focus, but nobody has used the keyboard yet, so no ring.
    await expect(heading).toBeFocused();
    await expect(heading).toHaveCSS('outline-style', 'none');
    await expect(page.getByRole('button', { name: 'New note' })).toBeVisible();
    await trySample(page);
  } finally {
    await server?.stop();
    removeRoot(root);
  }
});

test('the welcome sample keeps the next action in sight after each step', async ({ page }) => {
  const root = tempRoot('sample');
  let server: UiServer | undefined;
  try {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    server = await startUi(root, 'person:alice');
    await open(page, server, '/');
    const dialog = page.getByRole('dialog', { name: 'Sample memory' });
    const button = (name: string) => dialog.getByRole('button', { name, exact: true });
    for (const [width, height] of [
      [1920, 1080],
      [1536, 864],
      [1440, 900],
      [1366, 768],
      [1280, 720],
      [768, 1024],
      [390, 844],
      [375, 667],
      [320, 256], // At 400% zoom the controls can be taller than the dialog.
    ] as const) {
      await page.setViewportSize({ width, height });
      await page.getByRole('button', { name: 'Try the sample' }).click();
      await button('Use release notes').click();
      // Check before clicking or tabbing to the next action, which would scroll it into view.
      await expect(dialog.getByRole('heading', { name: 'Sample memory' })).toBeInViewport({
        ratio: 1,
      });
      await expect(button('Release notes applied')).toBeInViewport({ ratio: 1 });
      const follow = button('Follow the correction');
      await expect(follow).toBeInViewport({ ratio: 1 });
      await follow.click();
      await expect(button('Correction followed')).toBeInViewport({ ratio: 1 });
      const inspect = button('Compare build evidence');
      await expect(inspect).toBeEnabled();
      await expect(inspect).toBeInViewport({ ratio: 1 });
      await inspect.click();
      await expect(button('Evidence inspected')).toBeInViewport({ ratio: 1 });

      // Keeping the guess also adds a warning above the actions.
      await button('Reset sample').click();
      await button('Keep original guess').click();
      await expect(button('Kept original guess')).toBeInViewport({ ratio: 1 });
      await expect(button('Use release notes')).toBeInViewport({ ratio: 1 });
      await page.keyboard.press('Escape');
      await expect(dialog).toBeHidden();
    }
  } finally {
    await server?.stop();
    removeRoot(root);
  }
});

test('first run by keyboard, reset leaves real vaults alone, existing memory opens as usual', async ({
  page,
}) => {
  const root = tempRoot('welcome');
  let servers: UiServer[] = [];
  try {
    const vault = join(root, 'vaults', 'person', 'bob');
    mkdirSync(vault, { recursive: true });
    writeFileSync(join(root, 'exograph.toml'), CONFIG);
    writeFileSync(
      join(vault, 'budget.md'),
      '# Private budget\n\n## Observations\n\n- [fact] Budget approved #stated\n',
    );
    sync(root);
    const before = vaultDigest(root);
    expect(before).toHaveProperty(['person/bob/budget.md']);
    // Hosted, both sign in to one server, so that what alice did could reach bob's page.
    servers = await startUis(root, ['person:alice', 'person:bob']);
    const [alice, bob] = servers;
    if (!alice || !bob) throw new Error('a server for each person');
    const seen = recordApi(page);
    await open(page, alice, '/');
    await trySample(page);
    expect(vaultDigest(root)).toEqual(before);

    // A shared server's page sends the person to its administrator, not to their files.
    const hosted = identityTrust() === 'credential';
    expect(bob.origin === alice.origin).toBe(hosted);
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog', { name: 'Connect a client' })).toContainText(
      hosted ? 'Ask the server administrator' : '--client cursor',
    );
    await page.keyboard.press('Escape');
    await page.keyboard.press('Tab');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('dialog', { name: 'Bring notes' })).toContainText(
      hosted ? 'Ask the root owner' : 'vaults/person/alice/sources/',
    );
    await page.keyboard.press('Escape');
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'New note' })).toBeFocused();
    await page.keyboard.press('Tab');
    await expect(page.getByRole('button', { name: 'Open Atlas' })).toBeFocused();
    const refreshed = page.waitForResponse(
      (response) => new URL(response.url()).pathname === '/api/graph',
    );
    await page.keyboard.press('Enter');
    const graph = await refreshed;
    expect(graph.status()).toBe(200);
    await graph.finished();
    await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeFocused();
    expect(vaultDigest(root)).toEqual(before);

    await expectPrivateNoteHidden(page);
    const answers = await seen.answers();
    expect(answers.some(({ url, body }) => url === '/api/status' && body.length > 0)).toBe(true);
    for (const { body } of answers) expect(body).not.toMatch(privateNote);

    await open(page, bob, '/');
    await expect(page.getByLabel('Atlas skin')).toHaveValue('constellation');
    await expect(page.getByRole('button', { name: /Private budget/ })).toBeVisible();
    await page.getByLabel('Atlas skin').selectOption('classic');
    await expect(page.getByRole('treeitem', { name: /^person\/bob, 1 note/ })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Try the sample' })).toHaveCount(0);
  } finally {
    await Promise.all(servers.map((server) => server.stop()));
    removeRoot(root);
  }
});

test('a single Markdown source keeps the existing Atlas, which leads to Search', async ({
  page,
}) => {
  const root = tempRoot('source');
  let server: UiServer | undefined;
  try {
    const sources = join(root, 'vaults', 'person', 'alice', 'sources');
    mkdirSync(sources, { recursive: true });
    writeFileSync(join(root, 'exograph.toml'), CONFIG);
    writeFileSync(join(sources, 'rota.md'), '# On call\n\nOrchard rotates support weekly.\n');
    sync(root);
    server = await startUi(root, 'person:alice');
    const status = await server.api('status', {});
    expect(status.body).toMatchObject({ vault: { notes: 1 }, totals: { repos: 0 } });
    await open(page, server, '/');
    await expect(
      page.getByRole('heading', { name: '1 note in sources/ is ready to search.' }),
    ).toBeVisible();
    await expect(page.getByRole('button', { name: 'Try the sample' })).toHaveCount(0);
    await expectAccessible(page, 'the Atlas of imported notes');
    await page.getByRole('main').getByRole('link', { name: 'Open Search' }).click();
    await expect(page).toHaveURL(/\/search$/);
    const search = await server.api('search', { query: 'Orchard', scope: ['notes'] });
    expect(JSON.stringify(search.body)).toContain('sources/rota.md');
  } finally {
    await server?.stop();
    removeRoot(root);
  }
});

// Issue 637: ordinary Markdown, with no observation line in it, copied as the page says to.
for (const [device, viewport] of [
  ['a laptop', { width: 1440, height: 900 }],
  ['a phone', { width: 390, height: 844 }],
] as const) {
  test(`a note copied with Bring notes is found and read on ${device}`, async ({ page }) => {
    await page.setViewportSize(viewport);
    const root = tempRoot('bring');
    const phrase = 'We agreed to plant the tomatoes in the south bed because the north bed floods.';
    // Long enough that the match is far below the window when the note opens.
    const diary = Array.from({ length: 450 }, (_, i) => `Day ${String(i + 1)}: watered the beds.`);
    const plain = 'The inspector comes on the first Monday.';
    let server: UiServer | undefined;
    try {
      const vault = join(root, 'vaults', 'person', 'alice');
      mkdirSync(join(vault, 'sources', 'mynotes'), { recursive: true });
      writeFileSync(join(root, 'exograph.toml'), CONFIG);
      writeFileSync(
        join(vault, 'sources', 'mynotes', 'garden.md'),
        ['# Garden', '', ...diary, '', phrase, '', '| bed | crop |', '|---|---|', ''].join('\n'),
      );
      // Same filename, immediate parent and matching sentence, under a different folder.
      const archive = 'sources/archive/community/garden/previous/seasons/mynotes';
      mkdirSync(join(vault, archive), { recursive: true });
      writeFileSync(join(vault, archive, 'garden.md'), `# Garden\n\n${phrase}\n`);
      writeFileSync(join(vault, 'plumbing.md'), `${plain}\n`);
      sync(root);
      server = await startUi(root, 'person:alice');
      const main = page.getByRole('main');
      await open(page, server, '/search?q=tomatoes%20in%20the%20south%20bed');
      const matches = main.getByRole('link', { name: new RegExp(phrase) });
      await expect(matches).toHaveCount(2);
      const current = matches.filter({ hasText: 'person/alice · sources/mynotes' });
      const archived = matches.filter({ hasText: `person/alice · ${archive}` });
      for (const card of [current, archived]) {
        await expect(card.getByText('garden', { exact: true })).toBeVisible();
        expect(await card.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
      }
      await current.click();
      await expect(page).toHaveURL(/note=sources%2Fmynotes%2Fgarden\.md/);
      const text = main.getByRole('region', { name: 'Text of the note' });
      const match = text.locator('mark');
      await expect(match).toHaveText(new RegExp(`454\\s*${phrase}`));
      await expect(match).toBeInViewport({ ratio: 1 });
      await expect(text).toContainText('Day 1: watered the beds.');
      await expect(main.getByText('No lines here')).toHaveCount(0);
      // The server refuses a write to a source, so the page does not offer one.
      const write = main.getByRole('button', { name: /^New observation/ });
      await expect(write).toHaveAttribute('aria-disabled', 'true');
      await expect(write).toHaveAccessibleDescription(/^Sources are read-only here\./);
      await page.keyboard.press('n');
      await expect(page.getByRole('dialog')).toHaveCount(0);
      await expectAccessible(page, 'the text of a source');
      await page.screenshot({ path: test.info().outputPath('source-text.png') });

      // A note of one's own that holds only a paragraph is found by its title.
      await page.goto(server.link('/search?q=plumbing'));
      const plumbing = main.getByRole('link', { name: /plumbing/ });
      await expect(plumbing.getByText('person/alice', { exact: true })).toBeVisible();
      await plumbing.click();
      await expect(text).toContainText(plain);
      await expect(write).not.toHaveAttribute('aria-disabled');
      await expect(match).toHaveCount(0);
    } finally {
      await server?.stop();
      removeRoot(root);
    }
  });
}
