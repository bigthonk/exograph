// The end-to-end suite: a real browser against the real `exograph` binary (built with
// the UI embedded) on loopback, over the fixture vault set in support/vaults.ts.
//
//   npm run e2e                       build the UI and the binary, then run every journey
//   npm run e2e -- --grep atlas       one journey
//   npm run e2e -- --project=hosted   signed in to a shared server only (or local)
//   EXOGRAPH_BIN=<path> npm run e2e   test that binary instead of building one
//
// docs/ui/ACCEPTANCE.md maps each acceptance criterion of issue 34 to these tests.

import { join } from 'node:path';

import { defineConfig, devices } from '@playwright/test';

import { MODES, REPO } from './support/exograph.ts';

const out = process.env['E2E_OUT'] ?? join(REPO, 'target', 'ui-e2e');

export default defineConfig({
  testDir: '.',
  testMatch: '**/*.e2e.ts',
  globalSetup: './global-setup.ts',
  // Each worker starts its own root and servers; two keep a shared machine responsive.
  workers: Number(process.env['E2E_WORKERS'] ?? 2),
  fullyParallel: false,
  forbidOnly: Boolean(process.env['CI']),
  retries: 0,
  timeout: 120_000,
  expect: { timeout: 15_000 },
  outputDir: join(out, 'artifacts'),
  reporter: [
    ['list'],
    ['html', { open: 'never', outputFolder: join(out, 'report') }],
    ['json', { outputFile: join(out, 'results.json') }],
  ],
  // The journeys run against `exograph ui`, and again signed in to a hosted server.
  // In each mode the binary first has to serve the UI (mode.setup.ts); a mode that does
  // not skips its own journeys and leaves the other's alone.
  projects: MODES.flatMap((name) => [
    { name: `setup ${name}`, testMatch: 'mode.setup.ts' },
    {
      name,
      dependencies: [`setup ${name}`],
      // These connect a local root on the Setup page. Hosted, that page only says whom to ask.
      ...(name === 'hosted' && { testIgnore: 'setup.e2e.ts', grepInvert: /an empty root/ }),
      // Two people open one reference at one address, on a hosted server of its own; and
      // hosted-memory/ starts hosted servers only, whatever the mode.
      ...(name === 'local' && {
        testIgnore: 'hosted-memory/**',
        grepInvert: /a shared Atlas reference/,
      }),
    },
  ]),
  use: {
    ...devices['Desktop Chrome'],
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
    actionTimeout: 15_000,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
});
