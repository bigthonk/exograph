// Before the journeys of a mode: the binary serves the UI in it, with every file its page
// names.

import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import { expect, test } from '@playwright/test';

import { expectBuiltUi } from './support/assets.ts';
import { removeRoot, setMode, startUi, tempRoot } from './support/exograph.ts';

test('the binary serves the UI and every asset of its page', async ({ page }, info) => {
  setMode(info.project.name.replace('setup ', ''));
  const root = tempRoot('check');
  try {
    mkdirSync(join(root, 'vaults', 'org'), { recursive: true });
    writeFileSync(
      join(root, 'exograph.toml'),
      'schema = 2\norganisation = "check"\n\n[people.check]\n',
    );
    const server = await startUi(root, 'person:check');
    try {
      const images = await expectBuiltUi(server.origin);
      // The page draws itself, so its script runs, and each image is one.
      await page.goto(server.link('/'));
      await expect(page.locator('h1').first()).toBeVisible();
      for (const image of images) {
        const drawn = await page.evaluate(async (src) => {
          const probe = new Image();
          probe.src = src;
          return probe.decode().then(
            () => true,
            () => false,
          );
        }, image);
        expect(drawn, `an image of the page is not one: ${new URL(image).pathname}`).toBe(true);
      }
    } finally {
      await server.stop();
    }
  } finally {
    removeRoot(root);
  }
});
