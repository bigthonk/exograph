// Before the journeys of a mode: the binary serves the UI in it, with every file of the
// build in ui/dist.

import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import { test } from '@playwright/test';

import { expectBuiltUi } from './support/assets.ts';
import { REPO, removeRoot, setMode, startUi, tempRoot } from './support/exograph.ts';

// eslint-disable-next-line no-empty-pattern -- Playwright requires the object pattern.
test('the binary serves the UI and every file of its build', async ({}, info) => {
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
      await expectBuiltUi(server.origin, join(REPO, 'ui', 'dist'));
    } finally {
      await server.stop();
    }
  } finally {
    removeRoot(root);
  }
});
