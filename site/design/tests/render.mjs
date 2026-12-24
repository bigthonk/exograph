// Takes full-page pictures of a copy of site/, to compare two copies by eye:
//   node site/design/tests/render.mjs FOLDER OUT
import { existsSync, mkdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

const [folder, out] = process.argv.slice(2);
if (!folder || !out) {
  console.error('Usage: node site/design/tests/render.mjs FOLDER OUT');
  process.exit(2);
}
const require = createRequire(new URL('../../../ui/package.json', import.meta.url));
const { chromium } = require('@playwright/test');
const pages = {
  home: 'index.html',
  agents: 'agents/index.html',
  engineering: 'engineering/index.html',
  mission: 'mission/index.html',
  specimen: 'design/tests/specimen.html',
};

mkdirSync(out, { recursive: true });
const browser = await chromium.launch();
for (const [name, path] of Object.entries(pages)) {
  const file = resolve(folder, path);
  if (!existsSync(file)) {
    console.log(`${name}: not in ${folder}`);
    continue;
  }
  for (const width of [390, 1280]) {
    for (const colorScheme of ['light', 'dark']) {
      const page = await browser.newPage({ viewport: { width, height: 844 }, colorScheme, offline: true });
      await page.goto(pathToFileURL(file).href);
      const picture = join(out, `${name}-${width}-${colorScheme}.png`);
      await page.screenshot({ path: picture, fullPage: true });
      console.log(picture);
      await page.close();
    }
  }
}
await browser.close();
