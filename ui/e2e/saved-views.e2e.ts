// The same origin, two authenticated readers and a bookmark on one browser.
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import {
  call,
  issue,
  makeFixtureRoot,
  removeRoot,
  startHosted,
  startUi,
} from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/classic.ts';
import { ALICE_SECRETS, HANDBOOK } from './support/vaults.ts';

test('a shared Atlas reference reopens only what this reader may see', async ({ page, world }) => {
  const hosted = await startHosted(world.root);
  try {
    const alice = issue(world.root, 'person:alice');
    const bob = issue(world.root, 'person:bob');
    await page.goto(hosted.origin + '/atlas?vault=person%2Falice&note=vendors.md');
    await page.getByRole('textbox').fill(alice);
    await page.getByRole('textbox').press('Enter');
    await expect(page.getByRole('heading', { name: 'Alice vendors' })).toBeVisible();
    await page.getByText('Saved views', { exact: true }).press('Enter');
    await page.getByRole('button', { name: 'Pin selected note' }).press('Enter');
    const tree = page.getByRole('tree');
    await tree.getByRole('treeitem', { name: /^org,/ }).click();
    await tree.getByRole('treeitem', { name: /^handbook,/ }).click();
    await tree.getByText(HANDBOOK.title, { exact: true }).click();
    await expect(page.getByRole('heading', { name: HANDBOOK.title })).toBeVisible();
    await page.getByRole('button', { name: 'Pin selected note' }).click();
    await page.getByRole('option').filter({ hasText: HANDBOOK.line }).click();
    await expect(page).toHaveURL(/line=[a-f0-9]{12}/);
    const line = new URL(page.url()).searchParams.get('line');
    if (!line) throw new Error('Missing focused line');
    await page.getByLabel('View name').fill('Private project label');
    await page.getByLabel('View name').press('Escape');
    expect(new URL(page.url()).searchParams.get('line')).toBe(line);
    await page.getByRole('button', { name: 'Save view' }).click();
    await expect(page.getByRole('link', { name: 'Private project label' })).toBeVisible();
    const bookmark = await page
      .getByRole('link', { name: 'Private project label' })
      .getAttribute('href');
    if (!bookmark) throw new Error('Missing bookmark link');
    await page.reload();
    await page.getByText('Saved views', { exact: true }).click();
    await page.getByRole('link', { name: 'Private project label' }).click();
    await expect(
      page.getByRole('list', { name: 'Pinned notes' }).getByRole('listitem'),
    ).toHaveCount(2);
    await expect(page.getByRole('listbox').getByRole('option', { selected: true })).toContainText(
      HANDBOOK.line,
    );
    await expectAccessible(page, 'saved views panel');
    await page.getByRole('button', { name: 'Live firing', exact: true }).click();
    await expect(page).toHaveURL(/live=1/);
    await page.getByRole('button', { name: 'Share current view' }).click();
    const link = await page.getByLabel('View reference').inputValue();
    expect(link.startsWith(hosted.origin + '/atlas#view=')).toBe(true);
    for (const secret of [
      ...ALICE_SECRETS,
      'vendors.md',
      'Private project label',
      HANDBOOK.path,
      HANDBOOK.line,
      line,
      alice,
    ]) {
      expect(decodeURIComponent(link).includes(secret)).toBe(false);
    }

    const reader = await page.context().newPage();
    expect(new URLSearchParams(new URL(link).hash.slice(1)).has('live')).toBe(false);
    await reader.goto(link + '&live=1');
    await expect(reader.getByRole('textbox')).toBeVisible();
    await expect(reader.getByRole('tree')).toHaveCount(0);
    await reader.getByRole('textbox').fill(bob);
    await reader.getByRole('textbox').press('Enter');
    await expect(reader.getByRole('heading', { name: HANDBOOK.title })).toBeVisible();
    await expect(reader.getByRole('listbox').getByRole('option', { selected: true })).toContainText(
      HANDBOOK.line,
    );
    expect(new URL(reader.url()).searchParams.has('live')).toBe(false);
    await expect(reader.getByText(/Some saved items/)).toBeVisible();
    const pins = reader.getByRole('list', { name: 'Pinned notes' }).getByRole('listitem');
    await expect(pins).toHaveCount(1);
    await expect(pins).toContainText(HANDBOOK.path);
    await expect(reader.locator('body')).not.toContainText('Alice vendors');
    await expect(reader.locator('body')).not.toContainText('Private project label');
    await expect(reader.locator('body')).not.toContainText('vendors.md');
    await reader.goto(new URL(bookmark, hosted.origin).href);
    await expect(reader.getByText(/could not be opened/)).toBeVisible();
    await expect(reader.getByRole('button', { name: 'Try again' })).toHaveCount(0);
    await expectAccessible(reader, 'unavailable bookmark');
    await reader.close();
  } finally {
    await hosted.stop();
  }
});

test('on a phone the vault panel can pin an open note and reopen its bookmark', async ({
  page,
  world,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let server = await startUi(world.root, 'person:alice');
  try {
    await open(page, server, `/atlas?vault=org&note=${HANDBOOK.path}`);
    await expect(page.getByRole('heading', { name: HANDBOOK.title })).toBeVisible();
    await page.getByRole('button', { name: 'Vaults', exact: true }).click();
    await page.getByText('Saved views', { exact: true }).click();
    await page.getByRole('button', { name: 'Pin selected note' }).click();
    await page.getByLabel('View name').fill('Team policy');
    await page.getByRole('button', { name: 'Save view' }).click();
    await expect(page.getByRole('link', { name: 'Team policy' })).toBeVisible();
    await page.goto('about:blank');
    const port = new URL(server.origin).port;
    await server.stop();
    server = await startUi(world.root, 'person:alice', port);
    await open(page, server);
    await page.getByRole('button', { name: 'Vaults', exact: true }).click();
    await page.getByText('Saved views', { exact: true }).click();
    await page.getByRole('link', { name: 'Team policy' }).click();
    await expect(page.getByRole('heading', { name: HANDBOOK.title })).toBeVisible();
    await page.getByRole('button', { name: 'Vaults', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Unpin selected note' })).toBeVisible();
    await page.getByRole('tree').getByText(HANDBOOK.title, { exact: true }).click();
    await expect(page.getByRole('button', { name: 'Vaults', exact: true })).toHaveAttribute(
      'aria-expanded',
      'false',
    );
  } finally {
    await server.stop();
  }
});

test('a checkpoint shows a late correction on every return, and closed notes as closed', async ({
  page,
}) => {
  const root = makeFixtureRoot('checkpoint', { atlasNotes: 6 });
  const server = await startUi(root, 'person:alice');
  const platform = 'services/note-0000.md';
  const correction = 'Deploys happen on Tuesday mornings';
  const stored = () =>
    page.evaluate(() =>
      Object.entries(localStorage).filter(([key]) => key.startsWith('exograph.checkpoints.')),
    );
  const changes = page.getByRole('region', { name: 'Changes in Release rules' });
  const showChanges = async () => {
    await page.getByText('Saved views', { exact: true }).click();
    await page.getByRole('button', { name: 'Changes in Release rules' }).click();
  };
  try {
    await open(page, server, `/atlas?vault=org&note=${HANDBOOK.path}`);
    await expect(page.getByRole('heading', { name: HANDBOOK.title })).toBeVisible();
    await page.getByText('Saved views', { exact: true }).click();
    await page.getByRole('button', { name: 'Pin selected note' }).click();
    const tree = page.getByRole('tree');
    await tree.getByRole('treeitem', { name: /^team\/platform,/ }).click();
    await tree.getByRole('treeitem', { name: /^services,/ }).click();
    await tree.getByText('Platform note 0000', { exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Platform note 0000' })).toBeVisible();
    await page.getByRole('button', { name: 'Pin selected note' }).click();
    await page.getByLabel('View name').fill('Release rules');
    await page.getByRole('button', { name: 'Save view' }).click();
    await page.getByRole('button', { name: 'Changes in Release rules' }).click();
    await expect(changes).toContainText('No checkpoint yet. This view holds 6 entries in 2 notes.');
    await changes.getByRole('button', { name: 'Set checkpoint' }).click();
    await expect(changes).toContainText('Nothing changed since your checkpoint');

    // An agent corrects the rule, for a day before the checkpoint.
    const as = ['--as', 'agent:alice-assistant', '--for', 'person:alice'];
    const note = call(root, as, 'read', {
      vault: HANDBOOK.vault,
      note: HANDBOOK.path,
      verbosity: 'detailed',
    }) as { loc: { checksum: string }; lines: { loc: { line_id: string } }[] };
    const old = note.lines[0]?.loc.line_id ?? '';
    call(root, as, 'note_append', {
      vault: HANDBOOK.vault,
      note: HANDBOOK.path,
      expected_checksum: note.loc.checksum,
      observations: [
        {
          category: 'supersedes',
          text: `${correction} [[${HANDBOOK.title}#^${old}]]`,
          provenance: 'stated',
          sources: [{ title: 'Release notes' }],
          date: '2026-12-02',
        },
      ],
    });
    const before = await stored();
    expect(before).toHaveLength(1);
    for (const secret of [
      HANDBOOK.path,
      HANDBOOK.title,
      'org',
      'platform',
      'alice',
      old,
      'Release',
    ])
      expect(JSON.stringify(before)).not.toContain(secret);

    await expect(async () => {
      await changes.getByRole('button', { name: 'Check again' }).click();
      await expect(changes).toContainText('1 new, 1 changed.', { timeout: 2_000 });
    }).toPass({ timeout: 30_000 });
    for (let i = 0; i < 2; i += 1) {
      await page.reload();
      await showChanges();
      await expect(changes).toContainText('1 new, 1 changed.');
    }
    await expect(changes.getByRole('list', { name: 'Changed' })).toContainText(
      'A newer line replaces it.',
    );
    await expectAccessible(page, 'changes in a saved view');
    await changes.getByRole('button', { name: new RegExp(`^${correction}`) }).click();
    await expect(page).toHaveURL(/note=handbook%2Fdeploy-policy\.md&line=[a-f0-9]{12}/);
    await expect(changes).toContainText('1 new, 1 changed.');
    expect(await stored()).toEqual(before);

    // The team's vault is taken away: its note was not removed.
    const config = join(root, 'exograph.toml');
    writeFileSync(
      config,
      readFileSync(config, 'utf8').replace('teams = ["platform"]', 'teams = []'),
    );
    await expect
      .poll(async () => JSON.stringify((await server.get('session')).body), { timeout: 30_000 })
      .not.toContain('team/platform');
    await page.goto(new URL('/atlas', server.origin).href);
    await showChanges();
    await expect(changes).toContainText('1 new, 1 changed, 4 no longer visible.');
    await expect(changes).toContainText('4 entries are in a vault you cannot open now.');
    await expect(changes).not.toContainText('Platform note');
    await expect(changes).not.toContainText('no longer listed');

    await changes.getByRole('button', { name: 'Remove checkpoint' }).click();
    await expect(changes).toContainText('No checkpoint yet.');
    expect(await stored()).toEqual([]);
    expect(readFileSync(join(root, 'vaults/team/platform', platform), 'utf8')).toContain(
      'platformword',
    );
  } finally {
    await server.stop();
    removeRoot(root);
  }
});
