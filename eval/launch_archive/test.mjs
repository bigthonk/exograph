// Exercise the gate itself with a real local archive, including its failure paths.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import {
  appendFileSync,
  copyFileSync,
  cpSync,
  mkdirSync,
  mkdtempSync,
  readdirSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, join } from 'node:path';

import { checkSource } from './correction.mjs';
import { inputs, run } from './run.mjs';

const values = inputs();
assert(values.archive && values.manifest && values.target);
const dir = mkdtempSync(join(tmpdir(), 'Atlas gate '));
const scratch = join(dir, 'homes');
const alias = join(dir, 'runner');
const target = values.target;
const archive = join(dir, basename(values.archive));
const manifest = join(dir, 'checksums with spaces');
const forbidden = /exgui_|#token|bearer|https?:|\/home\/|\/Users\/|canary/i;

function check(expected, failure, ...flags) {
  const child = spawnSync(
    process.execPath,
    [
      join(alias, 'run.mjs'),
      '--archive',
      archive,
      '--manifest',
      manifest,
      '--target',
      target,
      ...flags,
    ],
    {
      encoding: 'utf8',
      timeout: 240000,
      env: {
        ...process.env,
        TMPDIR: scratch,
        EXOGRAPH_BIN: 'canary',
        DEBUG: 'pw:api',
        SELENIUM_REMOTE_URL: 'invalid:',
      },
    },
  );
  // Never echo captured output on assertion failure.
  assert(!forbidden.test(child.stdout + child.stderr));
  assert.equal(child.status, expected);
  const report = JSON.parse(child.stdout);
  assert.equal(report.failed, failure);
  assert.equal(report.cleanup, true);
  assert.equal(readdirSync(scratch).length, 0);
  return report;
}

try {
  // An absolute checkout path may include a symlink, including on macOS.
  symlinkSync(import.meta.dirname, alias, 'dir');
  mkdirSync(scratch);
  assert.equal((await run({ target: 'canary' })).unrun.length, 4);
  copyFileSync(values.manifest, manifest);
  assert(!check(1, 'candidate').binary_sha256);
  copyFileSync(values.archive, archive);
  const pass = check(0);
  assert.equal(pass.result, 'PASS');
  assert(!('correction' in pass));
  assert.equal(pass.target, target);
  assert.equal(typeof pass.default_port, 'boolean');
  assert.equal(pass.unrun.length, 3);
  assert(!pass.unrun.includes(target));
  assert.match(pass.sha, /^[a-f0-9]{40}$/);
  for (const stage of [
    'write',
    'growth',
    'source',
    'first_stop',
    'restart',
    'persisted_source',
    'restart_stop',
    'cleanup',
  ]) {
    assert(Number.isInteger(pass.timings_ms[stage]));
  }

  const corrected = check(0, undefined, '--correction');
  assert.equal(corrected.result, 'PASS');
  for (const key of ['target', 'sha', 'archive_sha256', 'binary_sha256']) {
    assert.equal(corrected[key], pass[key]);
  }
  for (const stage of [
    'decision',
    'bookmark',
    'first_stop',
    'correction',
    'restart',
    'reauthenticate',
    'restarted_ui',
    'historical_atlas',
    'historical_line',
    'original_source_passage',
    'follow_replacement',
    'current_source_passage',
    'restart_stop',
  ]) {
    assert(Number.isInteger(corrected.timings_ms[stage]));
  }
  const links = corrected.correction;
  assert.match(links.atlas, /^\/atlas\?vault=person%2Falice&note=ferry\.md&line=[a-f0-9]{12}$/);
  assert.equal(links.original, links.atlas.replace('/atlas?', '/inspect?'));
  assert.match(links.current, /^\/inspect\?vault=person%2Falice&note=ferry\.md&line=[a-f0-9]{12}$/);
  assert.notEqual(links.original, links.current);
  checkSource(links.original_source, 'sources/first.md');
  checkSource(links.current_source, 'sources/revised.md');
  // Try the actual historical link in place of the current one.
  assert.throws(
    () => checkSource(links.original_source, 'sources/revised.md'),
    /wrong source link/,
  );
  assert.throws(() => checkSource(null, 'sources/revised.md'), /missing source link/);

  writeFileSync(manifest, '0'.repeat(64) + '  ' + basename(archive) + '\n#token=canary\n');
  assert(!check(1, 'checksum').binary_sha256);
  assert(!check(1, 'checksum', '--correction').binary_sha256);
  // Report both failures, even if cleanup fails after the checksum rejection.
  const both = await run({ archive, manifest, target }, undefined, (home, options) => {
    rmSync(home, options);
    throw new Error('canary');
  });
  assert.equal(both.failed, 'checksum');
  assert.equal(both.cleanup, false);
  assert(!forbidden.test(JSON.stringify(both)));
  copyFileSync(values.manifest, manifest);

  // The install and its revision still match. Simulate a newer reference build
  // with the same filenames so that comparing only the page or URL cannot pass.
  const dist = join(dir, 'reference');
  cpSync(join(import.meta.dirname, '../../ui/dist'), dist, { recursive: true });
  const assets = join(dist, 'assets');
  const js = readdirSync(assets).find((file) => file.endsWith('.js'));
  appendFileSync(join(assets, js), '\n/* new build */');
  const stale = await run({ archive, manifest, target }, dist);
  assert(!forbidden.test(JSON.stringify(stale)));
  assert.equal(stale.result, 'FAIL');
  assert.equal(stale.failed, 'embedded_ui');
  assert.equal(stale.binary_sha256, pass.binary_sha256);
  assert.equal(stale.cleanup, true);

  console.log(
    'PASS: clean install and restart, corrected decision, stale source rejection, checksum rejection, stale UI rejection, private evidence and cleanup',
  );
} finally {
  rmSync(dir, { recursive: true, force: true });
}
