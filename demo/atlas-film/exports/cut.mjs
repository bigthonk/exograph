// Run from a clean checkout after installing the UI dependencies and Chromium.
import { execFileSync } from 'node:child_process';
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';

import { FRAMINGS, record } from '../record.mjs';

const here = import.meta.dirname;
const repo = resolve(here, '../../..');
const folder = join(repo, 'target/atlas-review');
if (existsSync(folder))
  throw new Error('Archive the existing target/atlas-review/ before recording.');
const run = (tool, args) => execFileSync(tool, args, { cwd: repo, encoding: 'utf8' }).trim();
const commit = run('git', ['rev-parse', 'HEAD']);
if (run('git', ['status', '--porcelain'])) throw new Error('Record from a clean checkout.');
const ffmpeg = run('ffmpeg', ['-version']).split(' ')[2];
const host = run('rustc', ['--print', 'host-tuple']);
const target = join(repo, 'target/portable');
run('npm', ['--prefix', 'ui', 'run', 'build']);
run('cargo', [
  'build',
  '--locked',
  '--manifest-path',
  'rattle/rust/Cargo.toml',
  '-p',
  'exograph',
  '--bin',
  'exograph',
  '--features',
  'ui',
  '--target',
  host,
  '--target-dir',
  target,
]);
const binary = join(target, host, 'debug/exograph');

// Keep the seeded repository available until all four disposable roots are gone.
const scratch = mkdtempSync(join(tmpdir(), 'kestrel-'));
const cleanup = () => rmSync(scratch, { recursive: true, force: true });
process.once('exit', cleanup);
process.once('SIGINT', () => process.exit(130));
process.once('SIGTERM', () => process.exit(143));
try {
  const from = join(scratch, 'sample');
  run('python3', ['demo/atlas-sample/seed.py', '--binary', binary, '--keep', from]);
  copyFileSync(join(here, 'story.json'), join(from, 'story.json'));

  // Replay just the canonical Launch week → Launch plan relation through MCP.
  // Rebuild the index without the seeder's earlier calls in the live trace.
  const week = join(from, 'root/vaults/team/kestrel/launch/launch-week.md');
  const [before, after, extra] = readFileSync(week, 'utf8').split('- depends_on [[Launch plan]]\n');
  if (after === undefined || extra !== undefined) throw new Error('Expected one Launch plan link.');
  writeFileSync(week, before + after);
  rmSync(join(from, 'root/index'), { recursive: true });

  // Keep the whole map in landscape. The longer Rollout call needs more
  // vertical room than the recording fixture's two-sentence source.
  Object.assign(FRAMINGS.landscape, { view: { width: 831, height: 660 }, map: 831, lines: 831 });
  FRAMINGS.vertical.lines = 468;

  mkdirSync(folder, { mode: 0o700 });
  const out = join(folder, 'media');
  const film = await record({ binary, from, out, ffmpeg: 'ffmpeg' });
  if (film.checkout?.commit !== commit || film.checkout.changed)
    throw new Error('Checkout changed.');
  rmSync(join(out, 'film.json'));
  const blank = run('python3', [
    'scripts/launch-privacy/preflight.py',
    'record',
    join(here, 'privacy.json'),
    out,
  ]);
  writeFileSync(join(folder, 'review.json'), blank + '\n');
  writeFileSync(join(folder, 'film.json'), JSON.stringify({ ...film, ffmpeg }, null, 2) + '\n');
  console.log('Ready for human review in target/atlas-review/.');
} finally {
  process.removeListener('exit', cleanup);
  cleanup();
}
