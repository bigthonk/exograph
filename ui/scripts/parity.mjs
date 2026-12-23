// Checks an installed exograph against the UI's journeys: the browser journeys of
// ui/e2e/, local and hosted, and the process scenarios of tests/ that ui/e2e/parity.json
// lists. docs/ui/PARITY.md says how to use it and what the report means.
//
//   npm run parity -- --binary <path> [--revision <commit>]   a build of the rewrite
//   npm run parity -- --original                              the reference, built here
//
//   --revision <commit>    the commit the binary must be built from (default: HEAD)
//   --accept-omissions     exit 0 although journeys recorded as omitted did not pass
//   --record               also write the report to docs/ui/parity/<target>.md
//
// Exit 0 only when the binary is the one asked for and every journey passed. A missing
// binary, one of another commit or of none it can name, a binary without the UI, and a
// journey that did not run are failures; the report says which.

import { execFileSync, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  accessSync,
  constants,
  copyFileSync,
  mkdirSync,
  readFileSync,
  realpathSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

import {
  judge,
  markdown,
  passes,
  readCargo,
  readPlaywright,
  revisionsOf,
  tripleOf,
} from './parity/judge.mjs';

const UI = join(dirname(fileURLToPath(import.meta.url)), '..');
const REPO = resolve(UI, '..');
const OUT = join(REPO, 'target', 'ui-parity');
/** What the checks and the original are built from: a report on them names a commit. */
const SOURCES = ['Cargo.toml', 'Cargo.lock', 'src', 'tests', 'docs/contract', 'ui'];

/** @param {string} message @returns {never} */
function fail(message) {
  console.error(`parity: ${message}`);
  process.exit(1);
}

/** @param {string[]} args */
const git = (args) => execFileSync('git', args, { cwd: REPO, encoding: 'utf8' }).trim();

/** @param {string} path */
const sha256 = (path) => createHash('sha256').update(readFileSync(path)).digest('hex');

/**
 * A message as a report may hold it: one line, no token, no path of this machine.
 * @param {string} text
 */
function clean(text) {
  const line = text
    // eslint-disable-next-line no-control-regex -- Playwright colours its messages.
    .replace(/\u001b\[[0-9;]*m/g, '')
    .replaceAll(REPO, '<repository>')
    .replaceAll(tmpdir(), '<tmp>')
    .replaceAll(homedir(), '<home>')
    .replace(/#token=\S+/g, '#token=<redacted>')
    .replace(/\bexg(ui)?_\w+/g, '<token>')
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l !== '')
    .slice(0, 3)
    .join(' ');
  return line.length > 300 ? `${line.slice(0, 300)}…` : line;
}

function options() {
  try {
    const { values } = parseArgs({
      options: {
        binary: { type: 'string' },
        original: { type: 'boolean', default: false },
        revision: { type: 'string' },
        'accept-omissions': { type: 'boolean', default: false },
        record: { type: 'boolean', default: false },
      },
    });
    if ((values.binary === undefined) !== values.original) {
      fail('give either --binary <path> or --original');
    }
    if (values.original && values.revision !== undefined) {
      fail('--original is built from this checkout: check out the commit instead');
    }
    return values;
  } catch (error) {
    return fail(error instanceof Error ? error.message : String(error));
  }
}

const opts = options();
const harnessClean = git(['status', '--porcelain', '--', ...SOURCES]) === '';
const head = git(['rev-parse', 'HEAD']);
/** @type {string[]} */
const problems = [];
if (!harnessClean) problems.push('the checkout has uncommitted changes to the journeys or sources');

/** The commit asked for, in full. */
let revision = head;
if (opts.revision !== undefined) {
  try {
    revision = git(['rev-parse', '--verify', '--end-of-options', `${opts.revision}^{commit}`]);
  } catch {
    fail(`--revision ${opts.revision} names no commit of this repository`);
  }
}

mkdirSync(OUT, { recursive: true });

/** The binary under test: an absolute path. */
let binary;
if (opts.binary !== undefined) {
  // npm runs this in ui/; a relative path is the caller's.
  binary = resolve(process.env['INIT_CWD'] ?? process.cwd(), opts.binary);
  try {
    binary = realpathSync(binary);
    accessSync(binary, constants.X_OK);
  } catch {
    fail(`no program at ${opts.binary}`);
  }
  if (!statSync(binary).isFile()) fail(`no program at ${opts.binary}`);
} else {
  // The original carries no revision: it is known by being built here, from HEAD.
  if (!harnessClean) fail('--original needs a checkout without uncommitted changes');
  const run = { cwd: UI, stdio: /** @type {const} */ ('inherit') };
  execFileSync('npm', ['run', 'build'], run);
  execFileSync(
    'cargo',
    ['build', '--release', '--locked', '--features', 'ui', '--bin', 'exograph'],
    {
      ...run,
      cwd: REPO,
    },
  );
  // A copy: `cargo test` below may link the same path again, without the UI.
  binary = join(OUT, 'original', 'exograph');
  mkdirSync(dirname(binary), { recursive: true });
  copyFileSync(
    join(resolve(REPO, process.env['CARGO_TARGET_DIR'] ?? 'target'), 'release', 'exograph'),
    binary,
  );
}

const bytes = readFileSync(binary);
const digest = sha256(binary);
const triple = tripleOf(bytes);
if (triple === null) fail('the binary is no 64-bit Linux or macOS program');
if (opts.binary !== undefined) {
  const built = revisionsOf(bytes);
  if (built.length !== 1) {
    fail(
      `the binary does not say which commit it was built from: build it with EXOGRAPH_REVISION=<commit> and the feature \`revision\``,
    );
  }
  if (built[0] !== revision) {
    fail(`the binary was built from ${built[0]}, not from ${revision}`);
  }
}
const target = `${opts.original ? 'original' : 'rewrite'}-${triple}`;

const started = spawnSync(binary, ['--version'], { encoding: 'utf8', timeout: 30_000 });
if (started.status !== 0) {
  fail(
    `the binary (${triple}) does not start on this machine (${process.platform} ${process.arch})`,
  );
}

/** @type {import('./parity/judge.mjs').Matrix} */
const matrix = JSON.parse(readFileSync(join(UI, 'e2e', 'parity.json'), 'utf8'));
/** @type {Map<string, import('./parity/judge.mjs').Outcome>} */
const outcomes = new Map();

/** @param {string} test @param {string} bin */
function scenarios(test, bin) {
  const done = spawnSync('cargo', ['test', '--locked', '--no-fail-fast', '--test', test], {
    cwd: REPO,
    encoding: 'utf8',
    env: { ...process.env, EXOGRAPH_UI_TEST_BIN: bin },
    maxBuffer: 1 << 28,
  });
  if (!done.stdout.includes('\ntest result: ')) {
    console.error(done.stderr);
    problems.push(`tests/${test}.rs did not run`);
  }
  return readCargo(test, done.stdout);
}

for (const test of new Set(matrix.scenarios.map((s) => s.test))) {
  console.error(`parity: tests/${test}.rs`);
  // These tests run cargo's own build unless they read EXOGRAPH_UI_TEST_BIN. One that
  // passes with no binary there would report on the wrong program, so it counts as not run.
  const without = scenarios(test, join(OUT, 'no-such-binary'));
  if ([...without.values()].some((o) => o.status === 'passed')) {
    const reason = `tests/${test}.rs does not run the binary it is given (EXOGRAPH_UI_TEST_BIN)`;
    for (const key of without.keys()) outcomes.set(key, { status: 'not run', reason });
    continue;
  }
  for (const [key, outcome] of scenarios(test, binary)) outcomes.set(key, outcome);
}

console.error('parity: the browser journeys, local and hosted');
const results = join(REPO, 'target', 'ui-e2e', 'results.json');
rmSync(results, { force: true });
const env = { ...process.env, EXOGRAPH_BIN: binary, E2E_STRICT: '1' };
// The budget of the design spec, whatever the caller's shell loosened it to.
delete (/** @type {NodeJS.ProcessEnv} */ (env)['E2E_FRAME_P95_MS']);
const journeys = spawnSync(
  process.execPath,
  [
    join(UI, 'node_modules', '@playwright', 'test', 'cli.js'),
    'test',
    '-c',
    'e2e/playwright.config.ts',
  ],
  {
    cwd: UI,
    stdio: ['ignore', 'inherit', 'inherit'],
    env,
  },
);
/** @type {string} */
let playwright = 'no Playwright report';
try {
  const report = JSON.parse(readFileSync(results, 'utf8'));
  playwright = `Playwright ${report.config.version}`;
  const read = readPlaywright(report);
  for (const [key, outcome] of read.outcomes) outcomes.set(key, outcome);
  problems.push(...read.errors.map((/** @type {string} */ e) => `the journeys: ${clean(e)}`));
} catch {
  problems.push('the browser journeys left no report');
}
if (sha256(binary) !== digest) problems.push('the binary changed while it was tested');

for (const outcome of outcomes.values()) {
  if (outcome.reason !== undefined) outcome.reason = clean(outcome.reason);
}
const verdict = judge(matrix, target, outcomes, problems);
if (journeys.status !== 0 && verdict.items.every((i) => i.status === 'passed')) {
  verdict.problems.push(`Playwright exited ${journeys.status} although every journey passed`);
}
const ok = passes(verdict, opts['accept-omissions']);

const run = {
  target,
  when: new Date().toISOString().slice(0, 10),
  file: opts.original ? 'built by this run' : 'given with --binary',
  bytes: bytes.length,
  sha256: digest,
  version: clean(started.stdout),
  revision,
  evidence: opts.original ? 'built from it by this run' : 'read from the binary',
  harness: `\`${head}\`${harnessClean ? '' : ' with uncommitted changes'}`,
  host: `${process.platform} ${process.arch}`,
  tools: `Node ${process.version}, ${playwright}`,
  command: `npm run parity -- ${opts.original ? '--original' : '--binary <path>'}${opts['accept-omissions'] ? ' --accept-omissions' : ''}`,
};
const dir = join(OUT, target);
mkdirSync(dir, { recursive: true });
const text = markdown(matrix, run, verdict, ok);
writeFileSync(join(dir, 'report.md'), text);
writeFileSync(join(dir, 'report.json'), `${JSON.stringify({ ok, run, ...verdict }, null, 2)}\n`);
if (opts.record) {
  const kept = join(REPO, 'docs', 'ui', 'parity');
  mkdirSync(kept, { recursive: true });
  writeFileSync(join(kept, `${target}.md`), text);
}
console.log(text);
console.error(`parity: ${ok ? 'passed' : 'NOT passed'}: target/ui-parity/${target}/report.md`);
process.exit(ok ? 0 : 1);
