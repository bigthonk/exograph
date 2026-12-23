// Before the journeys of a mode: the build in ui/dist has every file it names, and the
// binary serves the UI in this mode, with every file of that build.

import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import { test } from '@playwright/test';

import { expectBuiltUi, expectWholeBuild, namedByPage } from './support/assets.ts';
import { REPO, removeRoot, setMode, startUi, tempRoot } from './support/exograph.ts';

test('the binary serves the UI and every file of its build', async ({ page }, info) => {
  const dist = join(REPO, 'ui', 'dist');
  const html = readFileSync(join(dist, 'index.html'), 'utf8');
  expectWholeBuild(dist, await page.evaluate(namedByPage, html));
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
      await expectBuiltUi(server.origin, dist);
    } finally {
      await server.stop();
    }
  } finally {
    removeRoot(root);
  }
});
