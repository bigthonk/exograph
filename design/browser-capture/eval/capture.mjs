// Can I remember a useful paragraph while reading, without sharing the rest of the page?
// Run from the checkout with the same Playwright installation as design/second-mind.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const { chromium, expect } = createRequire(new URL('../../../ui/package.json', import.meta.url))(
  '@playwright/test',
);
const browser = await chromium.launch();
try {
  const page = await browser.newPage({ offline: true });
  const errors = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text());
  });
  page.on('request', (request) => {
    if (!request.url().startsWith('file:')) errors.push(request.url());
  });

  await page.goto(new URL('../index.html', import.meta.url).href);
  const button = (name) => page.getByRole('button', { name, exact: true });
  const preview = button('Preview selection');
  const save = button('Save to demo');
  const comment = page.getByLabel('Your comment');
  const consent = page.getByRole('checkbox', { includeHidden: true });
  const saved = page.locator('#saved details');
  const source = page.locator('#source');
  const url = 'https://field.example/orchard';
  const quote = 'The first bees arrived before the sun reached the orchard floor.';
  const select = (locator) =>
    locator.evaluate((node) => window.getSelection().selectAllChildren(node));

  await preview.click();
  await expect(page.getByRole('status')).toContainText('Select text');
  await expect(save).toBeHidden();
  await select(page.locator('h1'));
  await preview.click();
  await expect(save).toBeHidden();

  const opening = page.locator('#passage p').first();
  await page.evaluate(() => {
    const heading = document.querySelector('h1');
    const paragraph = document.querySelector('#passage p');
    window.getSelection().setBaseAndExtent(heading.firstChild, 1, paragraph.firstChild, 20);
  });
  await preview.click();
  await expect(save).toBeHidden();
  await button('Select the first paragraph').press('Enter');
  await expect(page.getByRole('status')).toBeEmpty();
  await expect(preview).toBeFocused();
  await expect(save).toBeHidden();
  await page.keyboard.press('Enter');
  await expect(page.getByLabel('Quote')).toHaveValue(await opening.innerText());
  await expect(page.getByLabel('Source URL')).toHaveValue(url);
  await expect(page.locator('.destination')).toBeVisible();
  await expect(page.locator('.destination')).toContainText('person/alice');
  await expect(source).toBeVisible();
  await expect(source).toHaveText('sources/browser/1.md');
  await expect(save).toBeDisabled();
  await comment.fill('Discard me');
  await consent.check();
  await button('Cancel').click();
  await expect(saved).toHaveCount(0);

  // Select only the first sentence, leaving the rest of the paragraph behind.
  await opening.evaluate((node, length) => {
    window.getSelection().setBaseAndExtent(node.firstChild, 0, node.firstChild, length);
  }, quote.length);
  await preview.click();
  await expect(comment).toHaveValue('');
  await expect(consent).not.toBeChecked();
  await expect(page.getByLabel('Quote')).toHaveValue(quote);
  await expect(page.getByLabel('Quote')).not.toBeEditable();
  await consent.check();
  await comment.fill('Check <em>morning</em> counts');
  await expect(save).toBeDisabled();
  await consent.check();
  await save.click();
  await expect(saved).toHaveCount(1);
  await expect(saved.locator('blockquote')).toHaveText(quote);
  await expect(saved).toContainText(url);
  await expect(saved).toContainText('Check <em>morning</em> counts');
  await expect(saved.locator('em')).toHaveCount(0);

  await button('Enter manually').click();
  await expect(page.getByLabel('Quote')).toHaveValue('');
  await page.getByLabel('Source URL').fill('https://other.example/');
  await page.getByLabel('Quote').fill(quote);
  await consent.check();
  await expect(save).toBeDisabled();
  await expect(source).toHaveText('No new copy');
  await page.getByLabel('Source URL').fill(url);
  await expect(page.getByRole('status')).toContainText('Already saved');
  await consent.check();
  await expect(save).toBeDisabled();
  await page.getByLabel('Quote').fill('Outside the sample');
  await consent.check();
  await expect(save).toBeDisabled();
  await expect(source).toHaveText('No new copy');
  await page.getByLabel('Quote').fill('The first bees');
  await consent.check();
  await expect(save).toBeEnabled();
  await page.getByLabel('Quote').fill(await opening.innerText());
  await expect(consent).not.toBeChecked();
  await expect(save).toBeDisabled();
  await consent.check();
  await save.click();
  await expect(saved).toHaveCount(2);
  await expect(saved.first()).toContainText('sources/browser/2.md');
  await expect(saved.first().locator('blockquote')).toHaveText(await opening.innerText());
  await select(opening);
  await preview.click();
  await expect(page.getByRole('status')).toContainText('Already saved');
  await consent.check();
  await expect(save).toBeDisabled();
  await expect(source).toHaveText('No new copy');
  await button('Cancel').click();

  // A retry must still find the earlier entry after another quote has been saved.
  await button('Enter manually').click();
  await page.getByLabel('Source URL').fill(url);
  await page.getByLabel('Quote').fill(`  ${quote}\n`);
  await comment.fill('Do not replace the original');
  await consent.check();
  await expect(save).toBeDisabled();
  await expect(page.getByRole('status')).toContainText('Already saved');
  await expect(source).toHaveText('No new copy');
  await button('Cancel').click();
  await expect(saved).toHaveCount(2);
  assert.equal(
    await saved.last().locator('p').textContent(),
    'Alice · notes/orchard.md — Check <em>morning</em> counts',
  );

  await page.setViewportSize({ width: 360, height: 800 });
  await select(page.locator('#passage p').last());
  await preview.click();
  await comment.fill('Abandoned on page change');
  await consent.check();
  await expect(save).toBeEnabled();
  await page.getByLabel('Sample page').selectOption('private');
  await expect(page.getByRole('alert')).toContainText('Private page');
  await expect(save).toBeHidden();
  await expect(comment).toHaveValue('');
  await expect(consent).not.toBeChecked();
  await select(opening);
  await expect(preview).toBeDisabled();
  await expect(button('Enter manually')).toBeDisabled();
  await expect(saved).toHaveCount(2);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
  await page.getByLabel('Sample page').selectOption('public');
  await expect(button('Enter manually')).toBeEnabled();
  await expect(preview).toBeEnabled();
  await preview.click();
  await expect(page.getByRole('status')).toContainText('Select text');
  await expect(save).toBeHidden();
  await page.reload();
  await expect(saved).toHaveCount(0);
  assert.deepEqual(errors, []);
  console.log(
    'PASS: offline selection, consent, cancellation, manual comparison, duplicates and privacy',
  );
} finally {
  await browser.close();
}
