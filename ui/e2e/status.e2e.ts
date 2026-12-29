// What the Status page tells the person, and not only an assistant or the terminal: the
// entries the server leaves out of the index (contract 3.2, `vault.skipped`), and an
// exograph.toml that it cannot read.
import { appendFileSync, chmodSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import {
  call,
  removeRoot,
  run,
  startUi,
  sync,
  tempRoot,
  type UiServer,
} from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/test.ts';
import { CONFIG } from './support/vaults.ts';

const NOTE = '# On call\n\nOrchard rotates support weekly.\n';

test('Status says how many entries were left out of the index, and why, at every width', async ({
  page,
}) => {
  const root = tempRoot('left-out');
  const vault = join(root, 'vaults', 'person', 'alice');
  const huge = join(vault, 'huge.md');
  const locked = join(vault, 'locked');
  let server: UiServer | undefined;
  mkdirSync(locked, { recursive: true });
  try {
    writeFileSync(join(root, 'exograph.toml'), CONFIG);
    writeFileSync(join(vault, 'rota.md'), NOTE);
    // One byte over what the server reads.
    writeFileSync(huge, NOTE.padEnd(8 * 1024 * 1024 + 1, 'x'));
    // A folder that cannot be listed counts once, whatever it holds.
    writeFileSync(join(locked, 'one.md'), NOTE);
    writeFileSync(join(locked, 'two.md'), NOTE);
    chmodSync(locked, 0o000);
    sync(root);
    server = await startUi(root, 'person:alice');
    const status = await server.api('status', {});
    expect(status.body, 'needs a user whom file modes hold, so not root').toMatchObject({
      vault: { notes: 1, skipped: { oversize: 1, unreadable: 1 } },
    });

    await open(page, server, '/status');
    const card = page
      .locator('section')
      .filter({ has: page.getByRole('heading', { level: 2, name: 'Notes', exact: true }) });
    const leftOut = card.locator('dt', { hasText: /^Left out$/ }).locator('xpath=../dd');
    const reasons = card.getByRole('listitem');
    for (const size of [
      { width: 1440, height: 900 },
      { width: 1024, height: 800 },
      { width: 640, height: 900 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(size);
      await expect(leftOut).toHaveText('2');
      await expect(
        card.getByText('Search and the Atlas do not show what is left out:'),
      ).toBeVisible();
      await expect(reasons).toHaveText([
        '1 note is larger than 8 MiB, the most the server reads.',
        /^1 entry could not be indexed\. Exograph skips symbolic links, even broken ones\. Copy the actual notes or folders into sources\/ in the vault\. .*unreadable notes, folders or write log files.* A folder counts once, whatever it holds\.$/,
      ]);
      for (const reason of await reasons.all()) await expect(reason).toBeVisible();
      // Every label fits on one line of its column.
      const heights = await card
        .locator('dt')
        .evaluateAll((labels) => labels.map((label) => label.getBoundingClientRect().height));
      expect(heights).toHaveLength(6);
      expect(new Set(heights).size, `label heights at ${String(size.width)} px`).toBe(1);
      // The card grows down, not out of the page.
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
      await expectAccessible(page, `Status with entries left out, ${String(size.width)} px wide`);
    }

    // Once every note can be read, the numbers say so and the reasons go.
    chmodSync(locked, 0o755);
    writeFileSync(huge, NOTE);
    // The running server takes the change up by itself.
    const ui = server;
    await expect
      .poll(async () => (await ui.api('status', {})).body, { timeout: 60_000 })
      .toMatchObject({ vault: { notes: 4, skipped: { oversize: 0, unreadable: 0 } } });
    await page.getByRole('main').getByRole('button', { name: 'Refresh' }).click();
    await expect(leftOut).toHaveText('0');
    await expect(reasons).toHaveCount(0);
    await expect(card.locator('dt', { hasText: /^Notes$/ }).locator('xpath=../dd')).toHaveText('4');
  } finally {
    // First, so that the folder can be removed whatever happens to the server.
    chmodSync(locked, 0o755);
    await server?.stop();
    removeRoot(root);
  }
});

test('a config the server cannot read is named as the cause, and the pages return once it is good', async ({
  page,
}) => {
  const root = tempRoot('broken-config');
  const config = join(root, 'exograph.toml');
  const heading = page.getByRole('heading', { name: 'The server cannot read its exograph.toml' });
  let server: UiServer | undefined;
  mkdirSync(join(root, 'vaults'), { recursive: true });
  try {
    writeFileSync(config, CONFIG);
    server = await startUi(root, 'person:alice');
    await open(page, server, '/status');
    await expect(page.getByText(/No repository is configured/)).toContainText('exograph repo add');

    // A table without its url. The view that is open says it, and so does a new page.
    appendFileSync(config, '\n[[repo]]\n');
    await page.getByRole('button', { name: 'Refresh' }).click();
    await expect(page.getByRole('alert').first()).toContainText(
      'The server cannot read its exograph.toml',
    );
    const answer = page.waitForResponse('**/api/session');
    await page.reload();
    const told = (await (await answer).json()) as { error: { message: string } };
    // The frozen original and a hosted server do not say why, and then the page says where to look.
    const [, reason = 'The reason is in the server’s log.'] =
      told.error.message.split('config cannot be read: ');
    expect(reason).not.toBe('');
    for (const size of [
      { width: 1440, height: 900 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(size);
      await expect(heading).toBeVisible();
      await expect(page.getByRole('alert')).toContainText(reason);
      await expect(page.getByRole('alert')).toContainText('Once the file is corrected, try again.');
      await expect(page.getByText('could not be reached')).toBeHidden();
      await expectAccessible(page, `broken config at ${String(size.width)}`);
    }

    writeFileSync(config, CONFIG);
    await page.getByRole('button', { name: 'Try again' }).click();
    await expect(page.getByRole('heading', { name: 'Status', level: 1 })).toBeVisible();
    await expect(page.getByText(/No repository is configured/)).toBeVisible();
  } finally {
    await server?.stop();
    removeRoot(root);
  }
});

// Issue 1489. What `exograph init` makes for one person has no note, no repository and no
// team vault, and none of that is a fault: the page a person opens to see whether the setup
// worked must not open on red and amber.
test('Status of a memory that init has just made shows no fault: no notes yet, and what is optional not set up', async ({
  page,
}) => {
  const root = tempRoot('new-memory');
  const assistant = ['--as', 'agent:claude-code', '--for', 'person:dana'];
  let server: UiServer | undefined;
  try {
    run(['init', '--root', root, '--name', 'dana', '--no-clients']);
    server = await startUi(root, 'person:dana');
    const ui = server;
    const counts = async () => (await ui.api('status', {})).body;
    // What the verdicts below rest on.
    await expect.poll(counts, { timeout: 60_000 }).toMatchObject({
      server: { write_vaults: ['person/dana', 'org'] },
      totals: { repos: 0 },
      repos: [],
      vault: { notes: 0, drifted: 0, skipped: { oversize: 0, unreadable: 0 } },
    });

    await open(page, server, '/status');
    const card = page.locator('section').filter({
      has: page.getByRole('heading', { level: 2, name: 'Readiness for this connection' }),
    });
    const task = (name: string) => card.getByRole('article', { name });
    const verdict = (name: string) => task(name).locator('h3 + span');
    const notes = 'Reading notes';
    const pins = 'Checking code pins';
    const shared = 'Saving a shared decision';
    const fault = /Blocked|caveats|Unconfirmed/;
    for (const size of [
      { width: 1440, height: 900 },
      { width: 1280, height: 720 },
      { width: 390, height: 844 },
    ]) {
      await page.setViewportSize(size);
      await expect(verdict(notes)).toHaveText('No notes yet');
      await expect(verdict(pins)).toHaveText('Not set up');
      await expect(verdict(shared)).toHaveText('Not set up');
      await expect(card).not.toContainText(fault);
      // Neither red nor amber anywhere in the panel.
      await expect(card.locator('.text-danger, .text-warning')).toHaveCount(0);
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      ).toBe(true);
      await expectAccessible(page, `Status of a new memory, ${String(size.width)} px wide`);
    }
    await expect(task(pins)).toContainText('A repository is optional');
    await expect(task(shared)).toContainText('A team vault is optional');

    // The first prompt is where the panel says.
    await task(notes).getByRole('link', { name: 'Atlas' }).click();
    await expect(page).toHaveURL(/\/atlas$/);
    await page.getByRole('button', { name: 'Open Atlas' }).click();
    await expect(page.getByRole('button', { name: 'Copy prompt' })).toBeVisible();

    // An assistant saves a note: the notes are ready, and the rest is still only not set up.
    call(root, assistant, 'note_append', {
      vault: 'person/dana',
      note: 'kestrel.md',
      title: 'Kestrel',
      observations: [
        {
          category: 'fact',
          text: 'Kestrel launches on Thursday',
          provenance: 'stated',
          unsourced: 'said so',
        },
      ],
    });
    await expect.poll(counts, { timeout: 60_000 }).toMatchObject({ vault: { notes: 1 } });
    await open(page, server, '/status');
    await expect(verdict(notes)).toHaveText('Ready on this connection');
    await expect(verdict(pins)).toHaveText('Not set up');
    await expect(verdict(shared)).toHaveText('Not set up');
    await expect(card).not.toContainText(fault);

    // Red is for what should work and does not: a note now pins code, and no repository is there
    // to check the pin against.
    call(root, assistant, 'note_append', {
      vault: 'person/dana',
      note: 'retries.md',
      title: 'Retries',
      observations: [
        {
          category: 'fact',
          text: 'The retry loop is in code://example.test/acme/api/src/lib.rs#retry@bf11ab6321f2831be5390fdd71ab0bb2edbd9ed5',
          provenance: 'inferred',
        },
      ],
    });
    await expect
      .poll(counts, { timeout: 60_000 })
      .toMatchObject({ totals: { repos: 0 }, vault: { notes: 2, drifted: 1 } });
    await page.getByRole('main').getByRole('button', { name: 'Refresh' }).click();
    await expect(verdict(pins)).toHaveText('Blocked on this connection');
    await expect(verdict(pins)).toHaveClass(/text-danger/);
    await expect(task(pins)).toContainText(
      '1 code anchor in readable vaults cannot be resolved, because no repository is configured to check it against.',
    );
    await expect(task(pins)).not.toContainText(/changed|moved/);
    await expect(verdict(notes)).toHaveText('Ready on this connection');
    await expect(verdict(shared)).toHaveText('Not set up');
  } finally {
    await server?.stop();
    removeRoot(root);
  }
});
