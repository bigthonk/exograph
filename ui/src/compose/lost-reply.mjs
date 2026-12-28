import assert from 'node:assert/strict';
import { dirname } from 'node:path';
import { chromium, expect } from '@playwright/test';
import { call, removeRoot, run, setMode, startUi, tempRoot } from '../../e2e/support/exograph.ts';

// Keep the receipt from the browser. Only the test can compare it with what
// the person finds through a later read.
const browser = await chromium.launch();
setMode(process.argv[2] ?? 'local');
try {
  for (const scenario of ['committed', 'withheld', 'competing', 'race']) {
    const root = tempRoot('lost-reply');
    process.env.HOME = dirname(root);
    const page = await browser.newPage();
    let ui;
    try {
      run(['init', '--root', root, '--name', 'alice', '--no-clients']);
      ui = await startUi(root, 'person:alice');
      const target = { vault: 'person/alice', note: 'notes/spending.md' };
      const text = 'Set the refund limit to $500';
      const observations = [
        { category: 'decision', text, provenance: 'stated', unsourced: 'Budget meeting' },
      ];
      const write = async (args) => {
        const session = (await ui.api('session/new', {})).body.session;
        await ui.api('read', target, session);
        const result = await ui.api('note_append', { ...target, observations, ...args }, session);
        assert.equal(result.status, 200);
        return result.body;
      };
      const earlier = await write({ title: 'Spending' });
      let attempts = 0;
      let receipt;
      await page.route('**/api/note_append', async (route) => {
        attempts++;
        if (scenario === 'race') {
          // Independent sessions race on one revision. Even the error
          // response is withheld, so only the read can tell who won.
          const rival = (await ui.api('session/new', {})).body.session;
          await ui.api('read', target, rival);
          const [response, other] = await Promise.all([
            route.fetch(),
            ui.api(
              'note_append',
              {
                ...target,
                expected_checksum: earlier.checksum,
                observations: [{ ...observations[0], unsourced: 'Other meeting' }],
              },
              rival,
            ),
          ]);
          assert.deepEqual([response.status(), other.status].sort(), [200, 409]);
          if (response.ok()) receipt = await response.json();
        } else if (scenario !== 'withheld') {
          const response = await route.fetch();
          assert.equal(response.status(), 200);
          receipt = await response.json();
          if (scenario === 'competing') await write({ expected_checksum: receipt.checksum });
        }
        await route.abort('failed');
      });
      await page.goto(ui.link('/status'));
      const button = (name) => page.getByRole('button', { name, exact: true });
      await button('Add a memory').click();
      const field = page.getByLabel('What should be remembered?');
      await field.fill(text);
      await page.getByLabel('Topic', { exact: true }).fill('Spending');
      await page.getByLabel('Where or when was this said?').fill('Budget meeting');
      await button('Save').click();
      await expect(page.getByText(/holds these words already/)).toBeVisible();
      assert.equal(attempts, 0);
      await button('Save').click();
      const check = button('Check last save');
      await expect(check).toBeVisible({ timeout: 5000 });
      const read = () =>
        call(root, ['--as', 'person:alice'], 'read', { ...target, verbosity: 'detailed' });
      const before = read();
      const count = { committed: 2, withheld: 1, competing: 3, race: 2 }[scenario];
      assert.equal(before.lines.length, count);
      assert.equal(before.lines[0].write_id, earlier.write_id);
      await check.click();
      const result = page.getByRole('region', { name: 'Last save' });
      if (scenario === 'committed' || (scenario === 'race' && receipt)) {
        const added = receipt.written[0];
        assert.equal(added.line_id, earlier.written[0].line_id);
        assert.notEqual(receipt.write_id, earlier.write_id);
        await expect(result).toContainText(receipt.write_id);
        await expect(result).toContainText(added.line_id);
        await expect(result).toContainText(`Line ${added.line}`);
        await expect(result.getByRole('link')).toBeVisible();
      } else {
        await expect(result).toContainText(
          { withheld: 'unchanged', competing: 'Multiple new', race: 'No new observation matched' }[
            scenario
          ],
        );
        await expect(result.getByRole('link')).toHaveCount(0);
      }
      await expect(field).toHaveValue(text);
      assert.equal(attempts, 1);
      assert.deepEqual(read(), before);
      console.log(
        scenario,
        'one browser attempt,',
        count,
        'durable observations, no change on check',
      );
    } finally {
      await page.close();
      await ui?.stop();
      removeRoot(root);
    }
  }
} finally {
  await browser.close();
}
