// Whether a server serves the built UI whole: each file of the build, byte for byte.

import { readFileSync, readdirSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

/** The type of each kind of file, as the server gives it (src/mcp/api/assets.rs). */
const TYPES: Record<string, string> = {
  css: 'text/css',
  html: 'text/html',
  ico: 'image/x-icon',
  jpeg: 'image/jpeg',
  jpg: 'image/jpeg',
  js: 'text/javascript',
  json: 'application/json',
  map: 'application/json',
  mjs: 'text/javascript',
  png: 'image/png',
  svg: 'image/svg+xml',
  txt: 'text/plain',
  wasm: 'application/wasm',
  webmanifest: 'application/manifest+json',
  webp: 'image/webp',
  woff: 'font/woff',
  woff2: 'font/woff2',
};

/** The files of a build that a binary embeds (scripts/postbuild.mjs), by their URL paths. */
export function builtFiles(dist: string): Map<string, Buffer> {
  const files = readdirSync(dist, { recursive: true, withFileTypes: true })
    .filter((f) => f.isFile() && !f.name.endsWith('.gz'))
    .map((f) => join(f.parentPath, f.name))
    .map((path) => [`/${relative(dist, path).split(sep).join('/')}`, path] as const)
    .filter(([url]) => url !== '/embed.rs' && !url.includes('/.'));
  return new Map(files.map(([url, path]) => [url, readFileSync(path)]));
}

/**
 * Fails unless `origin` serves every file of the build in `dist` as the build has it, of
 * its own type, compressed and not.
 */
export async function expectBuiltUi(origin: string, dist: string): Promise<void> {
  const page = await fetch(`${origin}/`, { redirect: 'error' });
  const policy = page.headers.get('content-security-policy') ?? '';
  if (page.status !== 200 || !policy.includes("script-src 'self'")) {
    throw new Error(
      'the binary does not have the UI built in: build it with its `ui` feature, after `npm run build`.',
    );
  }
  const files = builtFiles(dist);
  const index = files.get('/index.html');
  if (!index) throw new Error(`no build of the UI in ${dist}: run \`npm run build\``);
  for (const [path, body] of [['/', index] as const, ...files]) {
    const kind = path === '/' ? 'html' : (path.split('.').at(-1)?.toLowerCase() ?? '');
    const wanted = TYPES[kind];
    if (!wanted) throw new Error(`no type is known for a file of the UI: ${path}`);
    for (const encoding of ['gzip', 'identity']) {
      const answer = await fetch(`${origin}${path}`, {
        redirect: 'error',
        headers: { 'accept-encoding': encoding },
      });
      const type = (answer.headers.get('content-type') ?? '').split(';')[0]?.trim().toLowerCase();
      const served = Buffer.from(await answer.arrayBuffer());
      if (answer.status !== 200 || type !== wanted || !served.equals(body)) {
        throw new Error(`the binary does not serve ${path} as this checkout builds it`);
      }
    }
  }
}
