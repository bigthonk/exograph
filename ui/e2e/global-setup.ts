// Before any journey: the UI must be built (ui/dist, with dist/embed.rs), and the
// binary built with `--features ui`, so `exograph ui` serves exactly that build.
// `npm run e2e` runs `npm run build` first; cargo is run here unless EXOGRAPH_BIN names
// a binary to test. A plain `cargo build` or `cargo test` relinks the same binary
// without the feature, so the binary is then checked to serve the built pages.

import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';

import { REPO, type UiServer, binary, startUi, tempRoot } from './support/exograph.ts';

export default async function globalSetup(): Promise<void> {
  if (!existsSync(join(REPO, 'ui', 'dist', 'embed.rs'))) {
    throw new Error('ui/dist is not built: run `npm run build` (or `npm run e2e`) first.');
  }
  if (!process.env['EXOGRAPH_BIN']) {
    execFileSync('cargo', ['build', '--locked', '--features', 'ui', '--bin', 'exograph'], {
      cwd: REPO,
      stdio: 'inherit',
    });
  }
  if (!existsSync(binary())) throw new Error(`no exograph binary at ${binary()}`);

  const root = tempRoot('check');
  let server: UiServer | null = null;
  try {
    mkdirSync(join(root, 'vaults', 'org'), { recursive: true });
    writeFileSync(
      join(root, 'exograph.toml'),
      'schema = 2\norganisation = "check"\n\n[people.check]\n',
    );
    server = await startUi(root, 'person:check');
    const page = await fetch(`${server.origin}/`);
    const policy = page.headers.get('content-security-policy') ?? '';
    if (!policy.includes("script-src 'self'")) {
      throw new Error(
        `${binary()} does not have the UI built in (it serves the "not built" page): build it with \`cargo build --features ui\`, or unset EXOGRAPH_BIN.`,
      );
    }
  } finally {
    await server?.stop();
    rmSync(dirname(root), { recursive: true, force: true });
  }
}
