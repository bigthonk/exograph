// After `vite build`:
//
// - dist/licenses.txt: the licence texts of the bundled packages;
// - beside each compressible file of 1 KiB or more, a gzipped copy `x.gz` when it is
//   smaller, which the server sends to browsers that accept gzip, so the binary does no
//   compression at run time;
// - dist/embed.rs: the list of the files, each with an entity tag and its bytes taken by
//   `include_bytes!`, which src/mcp/api/assets.rs includes when exograph is built with
//   `--features ui`. Written here, and not by a build script, because the repository
//   has none (audit P0-10).

import { createHash } from 'node:crypto';
import { existsSync, lstatSync, readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { constants, gzipSync } from 'node:zlib';

import { allowed, noticeText, shipped } from './licenses.mjs';

const dist = join(dirname(fileURLToPath(import.meta.url)), '..', 'dist');
const EMBED = join(dist, 'embed.rs');
/** The most the UI may add to the binary, compressed copies included. */
const MAX_BYTES = 64 * 1024 * 1024;
const COMPRESSIBLE = /\.(html|js|mjs|css|svg|json|txt|map|wasm)$/;

const refused = shipped().filter((p) => !allowed(p.license));
if (refused.length) {
  console.error(`refusing to build: ${refused.map((p) => `${p.name} (${p.license})`).join(', ')}`);
  process.exit(1);
}
writeFileSync(join(dist, 'licenses.txt'), noticeText());

/**
 * @param {string} dir
 * @returns {Generator<string>}
 */
function* files(dir) {
  for (const name of readdirSync(dir).sort()) {
    if (name.startsWith('.')) continue;
    const path = join(dir, name);
    const kind = lstatSync(path);
    // A link could pull a file from outside dist/ into the binary: none is followed.
    if (kind.isSymbolicLink()) throw new Error(`refusing to embed the symbolic link ${path}`);
    if (kind.isDirectory()) yield* files(path);
    else if (kind.isFile()) yield path;
  }
}

let raw = 0;
let sent = 0;
for (const path of [...files(dist)]) {
  if (path.endsWith('.gz') || path === EMBED) continue;
  const body = readFileSync(path);
  raw += body.length;
  if (!COMPRESSIBLE.test(path) || body.length < 1024) {
    sent += body.length;
    continue;
  }
  // mtime 0 in the header: the same input gives the same bytes, so builds are reproducible.
  const gz = gzipSync(body, { level: constants.Z_BEST_COMPRESSION });
  if (gz.length < body.length) {
    writeFileSync(`${path}.gz`, gz);
    sent += gz.length;
  } else {
    sent += body.length;
  }
}
// The list for the binary. Paths are checked to be plain, so each is a valid Rust
// string literal as JSON writes it, and a URL path as it stands.
const entries = [];
let embedded = 0;
for (const path of [...files(dist)]) {
  if (path.endsWith('.gz') || path === EMBED) continue;
  const url = '/' + relative(dist, path).split(sep).join('/');
  if (!/^\/[A-Za-z0-9._\-/]+$/.test(url) || url.includes('..')) {
    console.error(`refusing to embed ${url}: only letters, digits and . _ - / are allowed`);
    process.exit(1);
  }
  const body = readFileSync(path);
  const etag = createHash('sha256').update(body).digest('hex').slice(0, 16);
  /** @param {string} p */
  // Relative to embed.rs so both Cargo workspaces can include the same list.
  const bytes = (p) => `include_bytes!(${JSON.stringify(`.${p}`)})`;
  let gzip = 'None';
  embedded += body.length;
  try {
    embedded += statSync(`${path}.gz`).size;
    gzip = `Some(${bytes(`${url}.gz`)})`;
  } catch {
    // no smaller compressed copy
  }
  entries.push(
    `    File {\n        path: ${JSON.stringify(url)},\n        etag: "\\"${etag}\\"",\n        body: ${bytes(url)},\n        gzip: ${gzip},\n    },`,
  );
}
// Without the index the binary would say that no UI is built in.
if (!existsSync(join(dist, 'index.html'))) {
  console.error('refusing to list dist: it has no index.html (run `npm run build`)');
  process.exit(1);
}
if (embedded > MAX_BYTES) {
  console.error(
    `dist holds ${String(embedded)} bytes, more than the ${String(MAX_BYTES)} the binary takes`,
  );
  process.exit(1);
}
writeFileSync(
  EMBED,
  `// Written by ui/scripts/postbuild.mjs from ui/dist; do not edit.\n&[\n${entries.join('\n')}\n]\n`,
);

/** @param {number} n */
const kib = (n) => `${(n / 1024).toFixed(1)} KiB`;
console.log(
  `dist: ${kib(raw)}, ${kib(sent)} as sent with gzip; ${String(entries.length)} files listed in dist/embed.rs`,
);
