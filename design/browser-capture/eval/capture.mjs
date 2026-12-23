// Can I remember a useful paragraph while reading, without sharing the rest of the page?
// Run from the checkout with the same Playwright installation as design/second-mind.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const { chromium, expect } = createRequire(new URL('../../../ui/package.json', import.meta.url))('@playwright/test');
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
  const consent = page.getByRole('checkbox');
  const saved = page.locator('#saved details');
  const url = 'https://field.example/orchard';
  const quote = 'The first bees arrived before the sun reached the orchard floor.';
  const select = (locator) => locator.evaluate((node) => window.getSelection().selectAllChildren(node));

  await preview.click();
  await expect(page.getByRole('status')).toContainText('Select text');
  await expect(save).toBeHidden();
  await select(page.locator('h1'));
  await preview.click();
  await expect(save).toBeHidden();

  const opening = page.locator('#passage p').first();
  await select(opening);
  await expect(save).toBeHidden();
  await preview.click();
  await expect(page.getByLabel('Quote')).toHaveValue(await opening.innerText());
  await expect(page.getByLabel('Source URL')).toHaveValue(url);
  await expect(page.locator('#draft')).toContainText('person/alice');
  await expect(page.locator('#draft')).toContainText('sources/browser/1.md');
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
  await page.getByLabel('Source URL').fill(url);
  await page.getByLabel('Quote').fill(quote);
  await expect(page.getByRole('status')).toContainText('Already saved');
  await expect(save).toBeDisabled();
  await page.getByLabel('Quote').fill('Outside the sample');
  await expect(save).toBeDisabled();
  await page.getByLabel('Quote').fill(await opening.innerText());
  await consent.check();
  await save.click();
  await expect(saved).toHaveCount(2);
  await expect(saved.first()).toContainText('sources/browser/2.md');

  await page.setViewportSize({ width: 360, height: 800 });
  await page.getByLabel('Sample page').selectOption('private');
  await expect(page.getByRole('alert')).toContainText('Private page');
  await select(opening);
  await expect(preview).toBeDisabled();
  await expect(button('Enter manually')).toBeDisabled();
  await expect(saved).toHaveCount(2);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 360);
  await page.reload();
  await expect(saved).toHaveCount(0);
  assert.deepEqual(errors, []);
  console.log('PASS: offline selection, consent, cancellation, manual comparison, duplicates and privacy');
} finally {
  await browser.close();
}
