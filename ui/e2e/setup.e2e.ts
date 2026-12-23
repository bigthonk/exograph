// eval/setup.md. A real local UI and an independent MCP process on the same root.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import { removeRoot, run, startUi, StdioAgent, tempRoot } from './support/exograph.ts';
import { expect, expectAccessible, test } from './support/test.ts';

test('Setup verifies the decision written over stdio and opens the stored line', async ({
  page,
}) => {
  const root = tempRoot('setup');
  const other = tempRoot('other');
  try {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    run(['init', '--root', other, '--name', 'alice', '--no-clients']);
    const ui = await startUi(root, 'person:alice');
    try {
      await page.goto(ui.link('/status'));
      await expect(page.getByRole('heading', { level: 1, name: 'Status' })).toBeVisible();
      await page.keyboard.press('g');
      await page.keyboard.press('c');
      await page.getByLabel('Operating system').selectOption('macOS');
      const codex = page.getByRole('radio', { name: /Codex/ });
      await codex.click();
      await expect(codex).toBeChecked();
      await expectAccessible(page, 'Setup with unverified CLI steps');
      await page.getByLabel('Operating system').selectOption('Linux');
      await expect(page.getByLabel('Operating system')).toHaveValue('Linux');
      await page.getByLabel('What did you find?').selectOption('matches');
      const check = page.getByRole('button', { name: 'Check saved note' });
      // A brand new root has no catalog until the UI finishes its first pass.
      await expect(async () => {
        await check.press('Enter');
        await expect(page.getByText(/No test note yet/)).toBeVisible({ timeout: 1500 });
      }).toPass({ timeout: 30_000 });
      await expect(check).toBeFocused();

      async function save(destination: string, actor = 'agent:codex') {
        const prompt = await page.getByLabel('Test prompt').inputValue();
        const args = JSON.parse(prompt.slice(prompt.indexOf('{'), prompt.lastIndexOf('}') + 1)) as {
          vault: string;
          note: string;
          observations: [{ text: string }];
        };
        expect(args.vault).toBe('person/alice');
        const body = args.observations[0].text;
        const agent = await StdioAgent.start(destination, actor, 'person:alice');
        try {
          await agent.call('note_append', args);
        } finally {
          await agent.stop();
        }
        expect(readFileSync(join(destination, 'vaults', args.vault, args.note), 'utf8')).toContain(
          body,
        );
        return args;
      }
      const result = page.getByRole('region', { name: 'Saved note' });
      const wrong = await save(root, 'agent:cursor');
      await check.click();
      await expect(result).toContainText('Unverified');
      await expect(result).toContainText('agent:cursor');
      await expectAccessible(page, 'Setup with a different writer');

      await page.getByRole('button', { name: 'New test prompt' }).click();
      await expect(result).toHaveCount(0);
      const elsewhere = await save(other);
      expect(elsewhere.note).not.toBe(wrong.note);
      await check.click();
      await expect(page.getByText(/No test note yet/)).toBeVisible();
      const args = await save(root);
      // A different process can still be indexing the write.
      await expect(async () => {
        await check.click();
        await expect(result).toContainText('Connection verified', { timeout: 1500 });
      }).toPass({ timeout: 30_000 });
      await expect(result).toContainText('agent:codex');
      await expect(result).toContainText('person:alice');
      await expect(result).toContainText(args.observations[0].text);
      await expect(result).toContainText(`${args.vault}/${args.note}`);
      await expectAccessible(page, 'Setup with verified write');
      await result.getByRole('link', { name: 'Open in Inspector' }).click();
      await expect(page).toHaveURL(/\/inspect\?.*line=/);
      await expect(page.getByRole('heading', { level: 1, name: 'Inspector' })).toBeVisible();
      await page.goBack();
      await expect(page.getByLabel('Operating system')).toHaveValue('Linux');
      await expect(codex).toBeChecked();
    } finally {
      await ui.stop();
    }
  } finally {
    removeRoot(root);
    removeRoot(other);
  }
});
