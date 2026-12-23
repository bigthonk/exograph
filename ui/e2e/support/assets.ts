// Whether the built UI is whole, and a server serves it so: the contents of each file of
// the build. Of a compressed answer those are the bytes a browser gets out of it.

import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

import { transform } from 'lightningcss';

/**
 * The type of each kind of file, as the server gives it (src/mcp/api/assets.rs), which
 * calls any other `application/octet-stream`.
 */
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

interface BuiltFile {
  body: Buffer;
  /** Whether the build has it compressed too, and so the binary. */
  gzip: boolean;
}

/** The files of a build that a binary embeds (scripts/postbuild.mjs), by their URL paths. */
export function builtFiles(dist: string): Map<string, BuiltFile> {
  const all = readdirSync(dist, { recursive: true, withFileTypes: true }).filter((f) => f.isFile());
  const files = all
    .filter((f) => !f.name.endsWith('.gz'))
    .map((f) => join(f.parentPath, f.name))
    .map((path) => [`/${relative(dist, path).split(sep).join('/')}`, path] as const)
    .filter(([url]) => url !== '/embed.rs' && !url.includes('/.'));
  return new Map(
    files.map(([url, path]) => [url, { body: readFileSync(path), gzip: existsSync(`${path}.gz`) }]),
  );
}

/**
 * The files a page names for a browser to load, as it names them. A link to follow (`<a>`)
 * is none. It runs in a page too, so it uses nothing from outside itself.
 */
export function namedByPage(html: string): string[] {
  const names: string[] = [];
  const page = new DOMParser().parseFromString(html, 'text/html');
  for (const element of page.querySelectorAll('*')) {
    for (const { name, value } of element.attributes) {
      if (name === 'src' || name === 'poster' || name === 'data') names.push(value);
      if (name === 'href' && !['a', 'area', 'base'].includes(element.localName)) names.push(value);
      if (name === 'srcset' || name === 'imagesrcset') {
        // Each candidate is a URL, which may hold commas but does not end in one, and
        // what follows it up to the next comma.
        for (const [, url = ''] of value.matchAll(/[\s,]*(\S*[^\s,])[^,]*/g)) names.push(url);
      }
    }
  }
  return names;
}

/**
 * Fails if the build in `dist` lacks a file that its page or a style sheet of it names.
 * What the scripts load is not looked at: the bundler writes those names itself.
 */
export function expectWholeBuild(dist: string, named: string[]): void {
  const files = builtFiles(dist);
  const all = named.map((name): [string, string] => [name, '/']);
  for (const [path, { body }] of files) {
    if (!path.toLowerCase().endsWith('.css')) continue;
    const { dependencies } = transform({ filename: path, code: body, analyzeDependencies: true });
    for (const found of dependencies ?? []) if ('url' in found) all.push([found.url, path]);
  }
  const here = 'http://ui.invalid';
  for (const [name, by] of all) {
    const url = new URL(name, `${here}${by}`);
    if (url.origin === here && url.pathname !== '/' && !files.has(url.pathname)) {
      throw new Error(`${by} names ${url.pathname}, which the build of the UI lacks`);
    }
  }
}

/**
 * Fails unless `origin` serves every file of the build in `dist` as the build has it, of
 * its own type, and compressed to who takes that, if the build has it so.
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
  for (const [path, { body, gzip }] of [['/', index] as const, ...files]) {
    const kind = path === '/' ? 'html' : (path.split('.').at(-1)?.toLowerCase() ?? '');
    const wanted = TYPES[kind] ?? 'application/octet-stream';
    for (const encoding of ['gzip', 'identity']) {
      const answer = await fetch(`${origin}${path}`, {
        redirect: 'error',
        headers: { 'accept-encoding': encoding },
      });
      const type = (answer.headers.get('content-type') ?? '').split(';')[0]?.trim().toLowerCase();
      const encoded = answer.headers.get('content-encoding');
      const encodedAsAsked = encoded === (gzip && encoding === 'gzip' ? 'gzip' : null);
      const served = Buffer.from(await answer.arrayBuffer());
      if (answer.status !== 200 || type !== wanted || !encodedAsAsked || !served.equals(body)) {
        throw new Error(`the binary does not serve ${path} as this checkout builds it`);
      }
    }
  }
}
