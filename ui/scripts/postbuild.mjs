// After `vite build`: write dist/licenses.txt for the bundled packages, and beside each
// compressible file of 1 KiB or more a gzipped copy, `x.gz`, when it is smaller. build.rs
// embeds both, and the server sends the .gz to browsers that accept gzip, so the binary
// does no compression at run time.

import { readFileSync, readdirSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { constants, gzipSync } from 'node:zlib';

import { allowed, noticeText, shipped } from './licenses.mjs';

const dist = join(dirname(fileURLToPath(import.meta.url)), '..', 'dist');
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
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* files(path);
    else yield path;
  }
}

let raw = 0;
let sent = 0;
for (const path of [...files(dist)]) {
  if (path.endsWith('.gz')) continue;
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
/** @param {number} n */
const kib = (n) => `${(n / 1024).toFixed(1)} KiB`;
console.log(`dist: ${kib(raw)}, ${kib(sent)} as sent with gzip (${relative(process.cwd(), dist)})`);
