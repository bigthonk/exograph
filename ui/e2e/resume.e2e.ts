// Score only the Markdown a fresh client receives, against real fixture reads.
import { execFileSync } from 'node:child_process';
import { cpSync } from 'node:fs';
import { join } from 'node:path';

import { REPO, binary, removeRoot, startUi, sync, tempRoot } from './support/exograph.ts';
import { expect, expectAccessible, open, test } from './support/test.ts';

test('Resume carries the selected project across clients without the transcript', async ({
  page,
}) => {
  const work = tempRoot('resume');
  // Exercise Inspector's default Now view independently of the runner's date.
  await page.clock.setFixedTime(new Date('2026-12-10T12:00:00Z'));
  await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
  async function copy() {
    const text = await page.getByLabel('Handoff Markdown').inputValue();
    await page.getByRole('button', { name: 'Copy Markdown' }).click();
    await expect(page.getByText('Markdown copied.')).toBeVisible();
    const received = await page.evaluate(() => navigator.clipboard.readText());
    expect(received).toBe(text);
    expect(Buffer.byteLength(received)).toBeLessThanOrEqual(4096);
    return received;
  }

  async function resume(root: string, vault: string, note: string, check: () => Promise<void>) {
    const server = await startUi(root, 'person:alice');
    try {
      await open(page, server, `/inspect?${new URLSearchParams({ vault, note }).toString()}`);
      await page.getByRole('button', { name: 'Resume' }).click();
      await check();
    } finally {
      await server.stop();
    }
  }

  function fixture(path: string) {
    const root = join(work, path);
    cpSync(join(REPO, path, 'fixture'), root, { recursive: true });
    sync(root);
    return root;
  }

  try {
    // The independent cold-handoff check writes and rebuilds a temporary root.
    execFileSync(
      'python3',
      [join(REPO, 'eval/handoff/run.py'), '--binary', binary(), '--seed', '414', '--keep', work],
      { timeout: 90000, stdio: 'inherit' },
    );
    await resume(join(work, '0/root'), 'team/juniper', 'decisions/juniper-launch.md', async () => {
      await page.getByLabel('Limit to text (optional)').fill('Juniper');
      const text = await copy();
      expect(text).toMatch(/Correction.*launch day is Friday.*\n.*human .*person:alice/);
      expect(text).toContain('Juniper thread 2026-12-03 m1');
      expect(text).toMatch(/Rejected.*region by region/);
      expect(text).toMatch(/Unconfirmed.*hunch.*certificates/);
      expect(text).toMatch(/Next action.*rehearse the rollback/);
      expect(text).not.toMatch(/Thursday|Spruce|forty hours/);
      const id = /Next action.*\n.*#\^([a-f0-9]{12})/.exec(text)?.[1];
      expect(id).toBeTruthy();
      await page.getByRole('option', { name: /rehearse the rollback/ }).click();
      const panel = page.getByRole('complementary', { name: 'Why this line' });
      await expect(panel.getByRole('blockquote')).toContainText('rehearse the rollback');
      await panel.getByText('Technical details').click();
      await expect(panel.getByText(id ?? '', { exact: true })).toBeVisible();
    });

    await resume(fixture('eval/context_cost'), 'org', 'handoffs/export-service.md', async () => {
      const text = await copy();
      expect(text).toContain('14 days');
      expect(text).toContain('0abfb358e64a');
      expect(text).toMatch(/Open question.*audit log/);
      expect(text).not.toMatch(/30 days|Next action/);
    });

    await resume(
      fixture('examples/current-answer'),
      'team/harbor',
      'projects/launch.md',
      async () => {
        const text = await copy();
        expect(text).toContain('2 March');
        expect(text).not.toMatch(/9 February|Garden|14 January/);
      },
    );

    await page.setViewportSize({ width: 390, height: 844 });
    await resume(fixture('examples/resume'), 'org', 'projects/pear.md', async () => {
      const text = await copy();
      expect(text).toMatch(/Affected file.*src\/import.rs#L12/);
      expect(text).toMatch(/Open question.*offline/);
      expect(text).toMatch(/Next action.*Rehearse/);
      expect(text).toMatch(/Unconfirmed.*inferred.*cache/);
      expect(text).not.toContain('lunch order');
      expect(text.match(/#\^[a-f0-9]{12}/g)).toHaveLength(6);
      await expectAccessible(page, 'Resume on a narrow screen');
      const budget = page.getByLabel('Budget in bytes');
      await budget.fill('700');
      const small = await copy();
      expect(Buffer.byteLength(small)).toBeLessThanOrEqual(700);
      expect(small).toMatch(/[1-9] over budget/);
      const edited = small + '🌳';
      await page.getByLabel('Handoff Markdown').fill(edited);
      const size = Buffer.byteLength(edited);
      await budget.fill(String(size - 1));
      await expect(page.getByRole('button', { name: 'Copy Markdown' })).toBeDisabled();
      await budget.fill(String(size));
      expect(await copy()).toBe(edited);
    });
  } finally {
    removeRoot(work);
  }
});
