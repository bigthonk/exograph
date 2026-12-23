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
  await expect(dialog.getByRole('button', { name: 'Change to Wednesday' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(dialog.getByText('Superseded')).toBeVisible();
  await expect(dialog.getByText('We ship on Thursdays.')).toBeVisible();
  await expect(dialog.getByText(/We ship on Wednesdays/)).toBeVisible();
  await expect(dialog.getByText(/Mira · Stated · Release meeting/)).toBeVisible();
  await expectPrivateNoteHidden(page);
  await expectAccessible(page, 'Sample correction');
  await page.keyboard.press('Tab');
  await expect(dialog.getByRole('button', { name: 'Reset sample' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(dialog.getByText(/We ship on Wednesdays/)).toHaveCount(0);
  await expect(dialog.getByText(/Mira · Stated · Release meeting/)).toHaveCount(0);
  await expectPrivateNoteHidden(page);
  await expect(dialog.getByText('We ship on Thursdays.')).toBeVisible();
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
    await expect(page.getByRole('heading', { name: 'Welcome to Exograph' })).toBeVisible();
    await expect(page).toHaveURL(/\/atlas$/);
    await expect(page.getByRole('button', { name: 'New note' })).toBeVisible();
    await trySample(page);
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
    await expect(page.getByRole('treeitem', { name: /^person\/bob, 1 note/ })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Try the sample' })).toHaveCount(0);
  } finally {
    await Promise.all(servers.map((server) => server.stop()));
    removeRoot(root);
  }
});

test('a single Markdown source keeps the existing Atlas and is searchable', async ({ page }) => {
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
    await expect(page.getByRole('heading', { name: 'No notes you can read yet.' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Try the sample' })).toHaveCount(0);
    const search = await server.api('search', { query: 'Orchard', scope: ['notes'] });
    expect(JSON.stringify(search.body)).toContain('sources/rota.md');
  } finally {
    await server?.stop();
    removeRoot(root);
  }
});
