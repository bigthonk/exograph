// Before any journey: the UI must be built (ui/dist, with dist/embed.rs), and the
// binary built with `--features ui`, so `exograph ui` serves exactly that build.
// `npm run e2e` runs `npm run build` first; cargo is run here unless EXOGRAPH_BIN names
// a binary to test, which needs neither. A plain `cargo build` or `cargo test` relinks the
// same binary without the feature: mode.setup.ts then checks that it serves the UI.

import { execFileSync } from 'node:child_process';
import { existsSync } from 'node:fs';
import { join } from 'node:path';

import { REPO, binary } from './support/exograph.ts';

export default function globalSetup(): void {
  if (!process.env['EXOGRAPH_BIN']) {
    if (!existsSync(join(REPO, 'ui', 'dist', 'embed.rs'))) {
      throw new Error('ui/dist is not built: run `npm run build` (or `npm run e2e`) first.');
    }
    execFileSync('cargo', ['build', '--locked', '--features', 'ui', '--bin', 'exograph'], {
      cwd: REPO,
      stdio: 'inherit',
    });
  }
  if (!existsSync(binary())) throw new Error(`no exograph binary at ${binary()}`);
}
