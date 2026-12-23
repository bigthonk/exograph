// Builds the UI twice and compares every file of dist/, the compressed copies and
// embed.rs included: the same source must give the same bytes, so that a release can be
// built again. Leaves the second build in place, ready for `cargo build --features ui`.
// packaging/build-ui.sh runs it.

import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ui = join(dirname(fileURLToPath(import.meta.url)), '..');
const dist = join(ui, 'dist');

/** @returns {Map<string, string>} the SHA-256 of each file of a new build */
function build() {
  execFileSync('npm', ['run', 'build'], { cwd: ui, stdio: 'inherit' });
  const sums = new Map();
  for (const entry of readdirSync(dist, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile()) continue;
    const path = join(entry.parentPath, entry.name);
    sums.set(
      path.slice(dist.length),
      createHash('sha256').update(readFileSync(path)).digest('hex'),
    );
  }
  return sums;
}

const first = build();
const second = build();
const names = [...new Set([...first.keys(), ...second.keys()])].sort();
const differ = names.filter((name) => first.get(name) !== second.get(name));
if (differ.length) {
  console.error(`two builds of the same source differ: ${differ.join(', ')}`);
  process.exit(1);
}
const all = createHash('sha256');
for (const name of names) all.update(`${String(second.get(name))}  ${name}\n`);
console.log(
  `bundle: ${String(names.length)} files, the same in two builds; sha256 ${all.digest('hex')}`,
);
