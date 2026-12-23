// Before any journey: the UI must be built (ui/dist, with dist/embed.rs), and the
// binary built with `--features ui`, so `exograph ui` serves exactly that build.
// `npm run e2e` runs `npm run build` first; cargo is run here unless EXOGRAPH_BIN names
// a binary to test, which needs neither. A plain `cargo build` or `cargo test` relinks the
// same binary without the feature, so the binary is then checked to serve the built pages
// and every file they name, locally and hosted.

import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import { MODES, REPO, binary, removeRoot, setMode, startUi, tempRoot } from './support/exograph.ts';

/** Fails unless `origin` serves the built page, and each script, style and image it names. */
async function expectBuiltUi(origin: string, mode: string): Promise<void> {
  const page = await fetch(`${origin}/`);
  const policy = page.headers.get('content-security-policy') ?? '';
  if (page.status !== 200 || !policy.includes("script-src 'self'")) {
    throw new Error(
      `the binary does not have the UI built in (${mode}: it does not serve the built page): build it with its \`ui\` feature, after \`npm run build\`.`,
    );
  }
  const html = await page.text();
  const files = [...html.matchAll(/(?:src|href)="(\/[^"]+)"/g)].map((m) => m[1] ?? '');
  if (!files.some((f) => f.endsWith('.js')) || !files.some((f) => f.endsWith('.css'))) {
    throw new Error(`the page of the UI names no script or no style (${mode})`);
  }
  for (const file of files) {
    const answer = await fetch(`${origin}${file}`);
    // A path the server does not know is answered with the page itself.
    const type = answer.headers.get('content-type') ?? '';
    const size = (await answer.arrayBuffer()).byteLength;
    if (answer.status !== 200 || type.includes('text/html') || size === 0) {
      throw new Error(`the binary lacks an asset of its own page (${mode}): ${file}`);
    }
  }
}

export default async function globalSetup(): Promise<void> {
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

  const root = tempRoot('check');
  try {
    mkdirSync(join(root, 'vaults', 'org'), { recursive: true });
    writeFileSync(
      join(root, 'exograph.toml'),
      'schema = 2\norganisation = "check"\n\n[people.check]\n',
    );
    for (const mode of MODES) {
      setMode(mode);
      const server = await startUi(root, 'person:check');
      try {
        await expectBuiltUi(server.origin, mode);
      } finally {
        await server.stop();
      }
    }
  } finally {
    removeRoot(root);
  }
}
