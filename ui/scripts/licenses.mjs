// The licences of the npm packages the UI ships: the production dependencies in
// package-lock.json (what ends up in dist/, bundled). Build tools (Vite, Tailwind,
// TypeScript, ...) are dev dependencies; they run on the build machine and nothing of
// them is shipped, so they are listed but not held to the allowlist.
//
//   node scripts/licenses.mjs           print both lists
//   node scripts/licenses.mjs --check   fail if a shipped package's licence is not allowed
//
// postbuild.mjs uses `shipped()` and `noticeText()` to write dist/licenses.txt.

import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const ui = join(dirname(fileURLToPath(import.meta.url)), '..');

/** Licences a shipped package may have: the permissive set cargo-deny allows, plus ISC and 0BSD. */
export const ALLOWED = new Set([
  'MIT',
  'ISC',
  'Apache-2.0',
  'BSD-2-Clause',
  'BSD-3-Clause',
  '0BSD',
  'Zlib',
]);

function lockfile() {
  return JSON.parse(readFileSync(join(ui, 'package-lock.json'), 'utf8'));
}

function entries() {
  return Object.entries(lockfile().packages)
    .filter(([path]) => path.startsWith('node_modules/'))
    .map(([path, meta]) => ({
      path,
      name: meta.name ?? path.slice(path.lastIndexOf('node_modules/') + 'node_modules/'.length),
      version: meta.version,
      license: meta.license ?? 'UNKNOWN',
      dev: meta.dev === true || meta.devOptional === true,
      optional: meta.optional === true,
    }));
}

/** The packages the UI ships, by name and version, sorted. */
export function shipped() {
  return entries()
    .filter((p) => !p.dev)
    .sort((a, b) => a.name.localeCompare(b.name));
}

function buildOnly() {
  return entries()
    .filter((p) => p.dev)
    .sort((a, b) => a.name.localeCompare(b.name));
}

/** Whether an SPDX expression is satisfied by allowed licences (OR: any; AND: all). */
/**
 * @param {string} expression
 * @returns {boolean}
 */
export function allowed(expression) {
  const e = expression.replace(/[()]/g, ' ').trim();
  if (e.includes(' OR '))
    return e.split(' OR ').some((/** @type {string} */ part) => allowed(part));
  if (e.includes(' AND '))
    return e.split(' AND ').every((/** @type {string} */ part) => allowed(part));
  return ALLOWED.has(e.trim());
}

/** The text of dist/licenses.txt: each shipped package, its licence and its licence file. */
export function noticeText() {
  const parts = [
    'Exograph web UI: third-party software bundled in this build.',
    'Each package below is included, minified, in the files of this directory.',
    '',
  ];
  for (const p of shipped()) {
    if (p.name.startsWith('@types/') || p.name === 'csstype') continue; // types only, nothing ships
    const dir = join(ui, p.path);
    const file = existsSync(dir)
      ? readdirSync(dir).find((f) => /^(licen[cs]e|copying)(\.(md|txt))?$/i.test(f))
      : undefined;
    parts.push('='.repeat(78), `${p.name} ${p.version} (${p.license})`, '='.repeat(78));
    parts.push(
      file ? readFileSync(join(dir, file), 'utf8').trim() : `Licensed under ${p.license}.`,
      '',
    );
  }
  return parts.join('\n') + '\n';
}

function main() {
  const check = process.argv.includes('--check');
  const ships = shipped();
  const refused = ships.filter((p) => !allowed(p.license));
  if (!check) {
    console.log('Shipped (bundled into dist/):');
    for (const p of ships) console.log(`  ${p.name}@${p.version}  ${p.license}`);
    const counts = new Map();
    for (const p of buildOnly()) counts.set(p.license, (counts.get(p.license) ?? 0) + 1);
    console.log('\nBuild-time only (not shipped), by licence:');
    for (const [license, n] of [...counts].sort((a, b) => b[1] - a[1])) {
      console.log(`  ${license}: ${String(n)}`);
    }
  }
  if (refused.length) {
    console.error('\nShipped packages under licences not on the allowlist:');
    for (const p of refused) console.error(`  ${p.name}@${p.version}  ${p.license}`);
    process.exit(1);
  }
  if (check) console.log(`licences: ${String(ships.length)} shipped packages, all allowed`);
}

if (process.argv[1] === fileURLToPath(import.meta.url)) main();
