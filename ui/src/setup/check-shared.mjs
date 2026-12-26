// Run from the repository root with EXOGRAPH_BIN set to the embedded build. Two independent
// stdio clients exercise the generated arguments without a model or registration.
import assert from 'node:assert/strict';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { chromium, expect } from '@playwright/test';

import { run, startUi, StdioAgent } from '../../e2e/support/exograph.ts';

const browser = await chromium.launch();
const home = mkdtempSync(join(tmpdir(), 'exograph-shared-'));
const project = join(home, 'project');
const other = join(home, 'other');
process.env.HOME = home;

async function withAgent(root, actor, task) {
  const agent = await StdioAgent.start(root, actor, 'person:alice');
  try {
    return await task(async (tool, args) => {
      const { result } = await agent.call(tool, args);
      assert.ok(result.structuredContent);
      return result.structuredContent;
    });
  } finally {
    await agent.stop();
  }
}

try {
  for (const root of [project, other]) {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
  }
  const ui = await startUi(project, 'person:alice');
  try {
    const page = await browser.newPage({ viewport: { width: 390, height: 844 } });
    const button = (name) => page.getByRole('button', { name, exact: true });
    async function args(name) {
      const task = await page.getByLabel(name).inputValue();
      return JSON.parse(task.slice(task.indexOf('{'), task.lastIndexOf('}') + 1));
    }
    await page.goto(ui.link('/setup?os=Linux&client=codex'));
    await page.getByLabel('What did you find?').selectOption('matches');
    await button('Check two assistants').click();
    await page.getByLabel('Shared vault').selectOption('org');
    await page.getByLabel('Second assistant').selectOption('cursor');
    await page.getByLabel('Second registration').selectOption('matches');
    await button('Prepare shared marker').click();
    const write = await args('Shared marker prompt');
    assert.equal(write.vault, 'org');
    for (const root of [project, other]) {
      await withAgent(root, 'agent:codex', async (call) => {
        const { server } = await call('status', {});
        assert.deepEqual(server.chain, ['person:alice', 'agent:codex']);
        assert.ok(server.write_vaults.includes(write.vault));
        await call(
          'note_append',
          root === project
            ? write
            : {
                ...write,
                observations: [{ ...write.observations[0], text: 'A different marker' }],
              },
        );
      });
    }
    await expect(async () => {
      await button('Check shared marker').click();
      await expect(page.getByLabel('Read-only prompt')).toBeVisible({ timeout: 1000 });
    }).toPass({ timeout: 30000 });
    const read = await args('Read-only prompt');
    assert.deepEqual(read, { vault: write.vault, note: write.note, verbosity: 'detailed' });
    for (const root of [other, project]) {
      const reply = await withAgent(root, 'agent:cursor', async (call) => {
        const { server } = await call('status', {});
        assert.ok(server.vaults.includes('org'));
        const { lines } = await call('read', read);
        return JSON.stringify({ chain: server.chain, loc: lines[0].loc });
      });
      await page.getByLabel('Second assistant’s reply').fill(reply);
      await button('Check citation').click();
      await expect(
        page.getByText(root === other ? /Citation does not match/ : /Shared citation matches/),
      ).toBeVisible();
      await expect(button('Check citation')).toBeFocused();
    }
    await button('Cancel check').click();
    await expect(page.getByLabel('Read-only prompt')).toHaveCount(0);
    console.log('Different root rejected, matching root accepted, check cancelled.');
  } finally {
    await ui.stop();
  }
} finally {
  await browser.close();
  rmSync(home, { recursive: true, force: true });
}
