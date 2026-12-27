import { chromium, expect } from '@playwright/test';
import {
  call,
  removeRoot,
  run,
  startUi,
  tempRoot,
  sync,
  setMode,
} from '../../e2e/support/exograph.ts';
import assert from 'node:assert/strict';
const browser = await chromium.launch();
try {
  for (const mode of ['local', 'hosted']) {
    let ui;
    const page = await browser.newPage({ viewport: { width: 360, height: 740 } });
    const root = tempRoot('return-draft');
    page.setDefaultTimeout(15000);
    const vault = 'person/alice';
    const note = 'notes/spending.md';
    const who = ['--as', 'person:alice'];
    const draft = 'Set the refund limit to $500';
    const add = (text, args, category = 'decision') =>
      call(root, who, 'note_append', {
        vault,
        note,
        ...args,
        observations: [{ category, text, provenance: 'stated', unsourced: 'budget meeting' }],
      });
    const button = (name) => page.getByRole('button', { name, exact: true });
    try {
      setMode(mode);
      run(['init', '--root', root, '--name', 'alice', '--no-clients']);
      const initial = add('Choose the budget', { title: 'Spending' });
      assert(initial.written);
      const policy = 'notes/returns.md';
      const compared = add('Set the refund limit to $750', { note: policy, title: 'Returns' });
      assert(compared.written);
      sync(root);
      ui = await startUi(root, 'person:alice');
      await page.goto(ui.link('/status'));
      await button('Add a memory').click();
      const field = page.getByLabel('What should be remembered?');
      await field.fill(draft);
      await page.getByLabel('Topic', { exact: true }).fill('Spending');
      await page.getByLabel('Where or when was this said?').fill('New meeting');
      await expect(button('Save')).toBeEnabled();
      await field.focus();
      await field.evaluate((el) => el.setSelectionRange(4, 10, 'backward'));
      let writes = 0;
      page.on('request', (r) => {
        if (r.url().endsWith('/note_append')) writes++;
      });
      await button('Check related decisions').press('Enter');
      await button('Open decision').press('Enter');
      const back = button('Back to draft');
      await expect(back).toBeFocused();
      await expect(back).toBeInViewport({ ratio: 1 });
      await page.keyboard.press('Shift+Tab');
      await expect(back).toBeFocused();
      await page.keyboard.press('Tab');
      await expect(back).toBeFocused();
      await page.keyboard.press('Control+Enter');
      await expect(back).toBeFocused();
      const dialog = page.getByRole('dialog', { name: 'Compare decisions' });
      assert(await dialog.evaluate((e) => e.scrollWidth <= e.clientWidth));
      assert.equal(writes, 0);
      const rival = add('Publish a revised budget', { expected_checksum: initial.checksum });
      assert(rival.written);
      await page.keyboard.press(mode === 'local' ? 'Escape' : 'Enter');
      await expect(field).toBeFocused();
      assert.deepEqual(
        await field.evaluate((el) => [el.selectionStart, el.selectionEnd, el.selectionDirection]),
        [4, 10, 'backward'],
      );
      await expect(field).toHaveValue(draft);
      await expect(page.getByLabel('Topic', { exact: true })).toHaveValue('Spending');
      await expect(page.getByLabel('Where or when was this said?')).toHaveValue('New meeting');
      await expect(button('Keep this destination')).toBeVisible();
      await expect(button('Save')).toBeDisabled();
      await page.keyboard.press('Control+Enter');
      assert.equal(writes, 0);
      await button('Keep this destination').press('Enter');
      await expect(button('Save')).toBeEnabled();
      await expect(button('Save')).toBeInViewport({ ratio: 1 });
      // A separate CLI session corrects the selected decision after the
      // destination check. The browser must not write on either shortcut.
      const correction = add(
        `Set a new limit of $900 [[Returns#^${compared.written[0].line_id}]]`,
        { note: policy, expected_checksum: compared.checksum },
        'supersedes',
      );
      assert(correction.written && !correction.unresolved);
      await field.press('Control+Enter');
      await page.keyboard.press('Control+Enter');
      const update = page.getByRole('region', { name: 'Updated comparison' });
      await expect(update).toContainText('Set a new limit of $900');
      await expect(update).toContainText(draft);
      await expect(button('Save')).toBeDisabled();
      assert.equal(writes, 0);
      await button('Use updated comparison').press('Enter');
      await expect(field).toBeFocused();
      await expect(field).toHaveValue(draft);
      assert.deepEqual(
        await field.evaluate((el) => [el.selectionStart, el.selectionEnd, el.selectionDirection]),
        [4, 10, 'backward'],
      );
      assert.equal(writes, 0);
      await field.press('Control+Enter');
      await page.keyboard.press('Control+Enter');
      await expect(page.getByRole('dialog', { name: 'Memory saved' })).toBeVisible();
      assert.equal(writes, 1);
      const read = call(root, who, 'read', { vault, note });
      assert.equal(read.text.split(draft).length, 2);
      console.log(
        mode,
        '360px keyboard comparison, destination edit, correction, focus and selection, one append OK',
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
