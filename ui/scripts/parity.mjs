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
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

import {
  clean,
  judge,
  markdown,
  passes,
  playwrightEnd,
  readPlaywright,
  revisionsOf,
  scenarioKey,
  scenarioOutcome,
  tripleOf,
} from './parity/judge.mjs';

const UI = join(dirname(fileURLToPath(import.meta.url)), '..');
const REPO = resolve(UI, '..');
const OUT = join(REPO, 'target', 'ui-parity');
/** What the checks and both programs are built from: a report on them names a commit. */
const SOURCES = ['Cargo.toml', 'Cargo.lock', 'src', 'tests', 'docs/contract', 'ui', 'rattle/rust'];

/** @param {string} message @returns {never} */
function fail(message) {
  console.error(`parity: ${message}`);
  process.exit(1);
}

/** @param {string[]} args */
const git = (args) => execFileSync('git', args, { cwd: REPO, encoding: 'utf8' }).trim();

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

/**
 * The executables `cargo <args>` builds, as cargo names them.
 * @param {string[]} args @param {Record<string, string>} [env]
 */
function cargoBuilt(args, env = {}) {
  const said = execFileSync('cargo', [...args, '--message-format=json-render-diagnostics'], {
    cwd: REPO,
    encoding: 'utf8',
    env: { ...process.env, ...env },
    stdio: ['ignore', 'pipe', 'inherit'],
    maxBuffer: 1 << 28,
  });
  return said
    .split('\n')
    .filter((l) => l.startsWith('{'))
    .map((l) => JSON.parse(l))
    .filter((m) => m.reason === 'compiler-artifact' && m.executable);
}

/** The original, built from HEAD here: the path cargo says it wrote. */
function buildOriginal() {
  // It carries no commit of its own: it is known by being built from a clean checkout.
  if (!harnessClean) fail('--original needs a checkout without uncommitted changes');
  execFileSync('npm', ['run', 'build'], { cwd: UI, stdio: ['ignore', 2, 2] });
  const args = ['build', '--release', '--locked', '--features', 'ui', '--bin', 'exograph'];
  const built = cargoBuilt(args).find((m) => m.target.name === 'exograph');
  return built ? String(built.executable) : fail('cargo names no executable it built');
}

/** The bytes under test: read once, and everything below is about them. */
let bytes;
if (opts.binary === undefined) {
  bytes = readFileSync(buildOriginal());
} else {
  // npm runs this in ui/; a relative path is the caller's.
  const path = resolve(process.env['INIT_CWD'] ?? process.cwd(), opts.binary);
  try {
    accessSync(path, constants.X_OK);
    bytes = readFileSync(path);
  } catch {
    fail(`no program at ${opts.binary}`);
  }
}
const triple = tripleOf(bytes);
if (triple === null) fail('the binary is no 64-bit Linux or macOS program');
if (opts.binary !== undefined) {
  const built = revisionsOf(bytes);
  if (built.length !== 1) {
    fail(
      'the binary does not say which commit it was built from: build it with EXOGRAPH_REVISION=<commit> and the feature `revision`',
    );
  }
  if (built[0] !== revision) {
    fail(`the binary was built from ${built[0]}, not from ${revision}`);
  }
}
// This run's own files: a copy of those bytes, which nothing else replaces, and what the
// tests write. Two runs at once never read each other's.
mkdirSync(OUT, { recursive: true });
const RUN = mkdtempSync(join(OUT, 'run-'));
const binary = join(RUN, 'exograph');
writeFileSync(binary, bytes, { mode: 0o755 });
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

// The scenarios are built in this run's folder. The binary under test goes to them as a
// launcher that notes its start, and cargo's own binary, which a test may run instead,
// becomes a program that only notes that. So the notes say what each scenario ran.
const starts = join(RUN, 'starts');
const launcher = join(RUN, 'launcher');
const note = (/** @type {string} */ which, /** @type {string} */ then) =>
  `#!/bin/sh\necho ${which} >> "$PARITY_STARTS"\n${then}\n`;
writeFileSync(launcher, note('given', 'exec "$PARITY_BINARY" "$@"'), { mode: 0o755 });
/** @type {Map<string, string>} */
const programs = new Map();
if (matrix.scenarios.length > 0) {
  console.error('parity: building the process scenarios');
  const tests = [...new Set(matrix.scenarios.map((s) => s.test))].flatMap((t) => ['--test', t]);
  const target = join(RUN, 'cargo');
  try {
    const built = cargoBuilt(['test', '--no-run', '--locked', ...tests], {
      CARGO_TARGET_DIR: target,
      CARGO_INCREMENTAL: '0',
      CARGO_PROFILE_DEV_DEBUG: '0',
    });
    for (const m of built) {
      if (m.target.kind.includes('test')) programs.set(m.target.name, m.executable);
      // Removed first: cargo links it to another file it keeps.
      else if (m.target.kind.includes('bin') && !m.profile.test) {
        rmSync(m.executable);
        writeFileSync(m.executable, note('other', 'exit 97'), { mode: 0o755 });
      }
    }
  } catch {
    problems.push('the process scenarios do not build');
  }
}
for (const { test, name } of matrix.scenarios) {
  const program = programs.get(test);
  if (program === undefined) continue;
  console.error(`parity: tests/${test}.rs: ${name}`);
  writeFileSync(starts, '');
  const done = spawnSync(program, ['--exact', name], {
    cwd: REPO,
    encoding: 'utf8',
    env: {
      ...process.env,
      EXOGRAPH_UI_TEST_BIN: launcher,
      PARITY_BINARY: binary,
      PARITY_STARTS: starts,
    },
    maxBuffer: 1 << 28,
  });
  const outcome = scenarioOutcome(name, done, readFileSync(starts, 'utf8').split('\n'));
  if (outcome.status === 'failed') console.error(done.stdout, done.stderr);
  outcomes.set(`process ${scenarioKey(test, name)}`, outcome);
}
rmSync(join(RUN, 'cargo'), { recursive: true, force: true });

console.error('parity: the browser journeys, local and hosted');
/** @type {NodeJS.ProcessEnv} */
const env = { ...process.env, EXOGRAPH_BIN: binary, E2E_STRICT: '1', E2E_OUT: RUN };
// The budget of the design spec, whatever the caller's shell loosened it to.
delete env['E2E_FRAME_P95_MS'];
const cli = join(UI, 'node_modules', '@playwright', 'test', 'cli.js');
const journeys = spawnSync(process.execPath, [cli, 'test', '-c', 'e2e/playwright.config.ts'], {
  cwd: UI,
  stdio: ['ignore', 'inherit', 'inherit'],
  env,
});
let playwright = 'no Playwright report';
try {
  const report = JSON.parse(readFileSync(join(RUN, 'results.json'), 'utf8'));
  playwright = `Playwright ${report.config.version}`;
  const read = readPlaywright(report);
  for (const [key, outcome] of read.outcomes) outcomes.set(key, outcome);
  problems.push(...read.errors.map(clean));
} catch {
  problems.push('the browser journeys left no report');
}

for (const outcome of outcomes.values()) {
  if (outcome.reason !== undefined) outcome.reason = clean(outcome.reason);
}
const verdict = judge(matrix, target, outcomes, problems);
verdict.problems.push(...playwrightEnd(journeys, verdict.items));
const ok = passes(verdict, opts['accept-omissions']);

const command = [
  'npm run parity --',
  opts.original ? '--original' : '--binary <path>',
  ...(opts.revision === undefined ? [] : [`--revision ${revision}`]),
  ...(opts['accept-omissions'] ? ['--accept-omissions'] : []),
].join(' ');
const run = {
  target,
  when: new Date().toISOString().slice(0, 10),
  file: opts.original ? 'built by this run' : 'given with --binary',
  bytes: bytes.length,
  sha256: createHash('sha256').update(bytes).digest('hex'),
  version: clean(started.stdout),
  revision,
  evidence: opts.original ? 'built from it by this run' : 'read from the binary',
  harness: `\`${head}\`${harnessClean ? '' : ' with uncommitted changes'}`,
  host: `${process.platform} ${process.arch}`,
  tools: `Node ${process.version}, ${playwright}`,
  command,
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
rmSync(binary);
console.error(
  `parity: ${ok ? 'passed' : 'NOT passed'}: target/ui-parity/${target}/report.md; the raw output: ${relative(REPO, RUN)}`,
);
process.exit(ok ? 0 : 1);
