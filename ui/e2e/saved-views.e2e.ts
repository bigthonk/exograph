// The same origin, two authenticated readers and a bookmark on one browser.
import { issue, startHosted, startUi } from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/test.ts';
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
