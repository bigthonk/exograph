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
let writes = 0;

async function withAgent(root, actor, task) {
  const agent = await StdioAgent.start(root, actor, 'person:alice');
  try {
    return await task(async (tool, args) => {
      if (root === project && tool === 'note_append') writes++;
      const { result } = await agent.call(tool, args);
      assert.ok(!result.isError);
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
    page.on('request', (request) => {
      if (new URL(request.url()).pathname === '/api/note_append') writes++;
    });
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
    await expect(page.getByLabel('Correction prompt')).toHaveCount(0);
    assert.equal(writes, 1);
    await button('Confirm correction').click();
    const correction = await args('Correction prompt');
    assert.equal(correction.note, write.note);
    assert.equal(correction.vault, write.vault);
    await withAgent(project, 'agent:codex', async (call) => {
      const { server } = await call('status', {});
      assert.deepEqual(server.chain, ['person:alice', 'agent:codex']);
      assert.ok(server.write_vaults.includes(correction.vault));
      const saved = await call('note_append', correction);
      assert.equal(saved.written.length, 1);
      assert.ok(!saved.unresolved);
    });
    await expect(async () => {
      await button('Check saved correction').click();
      await expect(page.getByLabel('Read-only prompt')).toBeVisible({ timeout: 1000 });
    }).toPass({ timeout: 30000 });
    const again = await args('Read-only prompt');
    assert.deepEqual(again, read);
    const { chain, marker, original, replacement } = await withAgent(
      project,
      'agent:cursor',
      async (call) => {
        const { server } = await call('status', {});
        assert.ok(server.vaults.includes(again.vault));
        const { text, lines } = await call('read', again);
        assert.equal(lines.length, 2);
        const original = lines[0].loc;
        const replacement = lines[0].superseded_by[0];
        assert.deepEqual(replacement, lines[1].loc);
        const raw = text.split('\n')[replacement.lines[0] - 1];
        const marker = /^- \[supersedes\] Use (\S+) /.exec(raw)[1];
        return { chain: server.chain, marker, original, replacement };
      },
    );
    assert.ok(!(await page.getByLabel('Read-only prompt').inputValue()).includes(marker));
    for (const loc of [original, replacement]) {
      await page
        .getByLabel('Second assistant’s reply')
        .fill(JSON.stringify({ chain, marker, loc }));
      await button('Check citation').click();
      await expect(
        page.getByText(
          loc === original ? /Citation does not match/ : /Replacement and citation match/,
        ),
      ).toBeVisible();
      await expect(page.getByText(/Shared citation matches/)).toBeVisible();
    }
    await button('Cancel check').click();
    await expect(page.getByLabel('Read-only prompt')).toHaveCount(0);
    assert.equal(writes, 2);
    console.log(
      'Different root and stale citation rejected. Original and correction verified in two project writes. Check cancelled.',
    );
  } finally {
    await ui.stop();
  }
} finally {
  await browser.close();
  rmSync(home, { recursive: true, force: true });
}
