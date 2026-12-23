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
// binary, or one of another commit or of none it can name, ends the run at once, with the
// reason printed and no report. A binary without the UI and a journey that did not run are
// failures; the report says which, by name and code. What the programs and the browser said
// goes to `raw.log` beside it, which is not for committing.

import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  accessSync,
  closeSync,
  constants,
  mkdirSync,
  mkdtempSync,
  openSync,
  readFileSync,
  rmSync,
  writeFileSync,
  writeSync,
} from 'node:fs';
import { constants as os } from 'node:os';
import { dirname, isAbsolute, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

import {
  ACCEPTANCE,
  assess,
  listedJourneys,
  listedTests,
  revisionsOf,
  tripleOf,
  playwrightEnv,
} from './parity/judge.mjs';
import { SIGNALS, runGroup } from './parity/run.mjs';

const UI = join(dirname(fileURLToPath(import.meta.url)), '..');
const REPO = resolve(UI, '..');
const OUT = join(REPO, 'target', 'ui-parity');
/** What may differ from HEAD: the reports themselves, and what Bazel leaves behind. */
const APART = ['docs/ui/parity', 'rattle/bazel-*', 'rattle/MODULE.bazel.lock'];

/** @param {string} message @returns {never} */
function fail(message) {
  console.error(`parity: ${message}`);
  process.exit(1);
}

/** Of this checkout: a GIT_DIR and the like of the caller's could name another. */
const GIT_ENV = Object.fromEntries(
  Object.entries(process.env).filter(([name]) => !name.startsWith('GIT_')),
);
/** @param {string[]} args */
const git = (args) =>
  execFileSync('git', args, { cwd: REPO, encoding: 'utf8', env: GIT_ENV }).trim();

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
/**
 * Where a build or a journey may take in a file although git ignores it, which is then of
 * no commit: a source, an asset, a setting, a note of a fixture.
 */
const TAKEN = ['.cargo', 'src', 'tests', 'ui', 'eval', 'examples'];
/** What the tools themselves leave there, where neither a build nor a journey takes it in. */
const LEFT = [
  /^ui\/(node_modules|dist|coverage)\//,
  // Finder's, but in ui/public, which the build copies, and in a fixture.
  /^(\.cargo|src|tests|eval|examples|ui|ui\/(src|e2e|scripts)(\/.*)?)\/\.DS_Store$/,
  // Beside a script, and not in the folders below it, of which some are fixtures.
  /^(eval|examples|tests)\/([^/]+\/)?__pycache__\//,
];
/** What differs from HEAD in this checkout, by git's marks; empty when nothing does. */
const differences = () => {
  const status = ['status', '--porcelain', '--untracked-files=all'];
  // Git's own exclusions (`:!`) do not hold for a whole folder it ignores.
  const ignored = git([...status, '-z', '--ignored=matching', '--', ...TAKEN])
    .split('\0')
    .filter((l) => l.startsWith('!! ') && !LEFT.some((left) => left.test(l.slice(3))));
  // `status` says nothing of a file marked `assume-unchanged` or `skip-worktree`.
  const marked = git(['ls-files', '-v'])
    .split('\n')
    .filter((l) => !l.startsWith('H '));
  const changed = git([...status, '--', '.', ...APART.map((p) => `:!${p}`)]);
  return [changed, ...ignored, ...marked].filter((l) => l !== '').join('\n');
};
const before = differences();
const head = git(['rev-parse', 'HEAD']);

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
/** This run's own folder. Two runs at once never read each other's files. */
const RUN = mkdtempSync(join(OUT, opts.original ? 'original-' : 'rewrite-'));
process.on('exit', () => {
  for (const name of ['cargo', 'exograph'])
    rmSync(join(RUN, name), { recursive: true, force: true });
});
// Between two programs, too, an interruption goes through that. While one runs, runGroup()
// listens as well: it ends the program first, and then this process.
for (const signal of SIGNALS) {
  process.on(signal, () => {
    if (process.listenerCount(signal) === 1) process.exit(128 + os.signals[signal]);
  });
}
/** Everything the programs and the browser said. It may hold sign-in tokens. */
const RAW = join(RUN, 'raw.log');
const raw = openSync(RAW, 'a', 0o600);
const shown = (/** @type {string} */ path) => relative(REPO, path);
/** @param {string} what @param {...unknown} said */
const keep = (what, ...said) => {
  writeSync(raw, `\n== ${what}\n${said.map((x) => x ?? '').join('\n')}\n`);
};
console.error(`parity: what the programs say goes to ${shown(RAW)}`);
/** Cargo builds there too, so that it replaces no program of the checkout. */
const BUILD = {
  CARGO_TARGET_DIR: join(RUN, 'cargo'),
  CARGO_INCREMENTAL: '0',
  CARGO_PROFILE_DEV_DEBUG: '0',
};

/**
 * The executables `cargo <args>` builds, as cargo names them.
 * @param {string[]} args @param {Record<string, string>} [env]
 */
async function cargoBuilt(args, env = {}) {
  const json = [...args, '--message-format=json-render-diagnostics'];
  const { status, stdout, error } = await runGroup('cargo', json, {
    cwd: REPO,
    env: { ...process.env, ...env },
    err: raw,
  });
  if (status !== 0) throw error ?? new Error(`cargo ended with status ${status}`);
  return String(stdout)
    .split('\n')
    .filter((l) => l.startsWith('{'))
    .map((l) => JSON.parse(l))
    .filter((m) => m.reason === 'compiler-artifact' && m.executable);
}

/**
 * Builds ui/dist: what the original embeds, and what a binary has to serve
 * (ui/e2e/mode.setup.ts). The same sources give the same bytes.
 */
async function buildUi() {
  console.error('parity: building the UI');
  const done = await runGroup('npm', ['run', 'build'], { cwd: UI, out: raw, err: raw });
  if (done.status !== 0) {
    keep('building the UI', `status ${done.status}`, done.error);
    fail(`the UI does not build: ${shown(RAW)}`);
  }
}

/** The original, built from HEAD here: the path cargo says it wrote. */
async function buildOriginal() {
  // It carries no commit of its own: it is known by being built from a clean checkout.
  if (before !== '') {
    keep('what differs from HEAD', before);
    fail('--original needs a checkout without uncommitted changes');
  }
  await buildUi();
  console.error('parity: building the original');
  try {
    const args = ['build', '--release', '--locked', '--features', 'ui', '--bin', 'exograph'];
    const built = (await cargoBuilt(args, BUILD)).find((m) => m.target.name === 'exograph');
    if (built) return String(built.executable);
  } catch (error) {
    keep('building the original', error);
  }
  return fail(`the original does not build: ${shown(RAW)}`);
}

/** The bytes under test: read once, and everything below is about them. */
let bytes;
if (opts.binary === undefined) {
  bytes = readFileSync(await buildOriginal());
} else {
  // npm runs this in ui/; a relative path is the caller's.
  // Joined as text: `..` after a symbolic link is the file system's to resolve.
  const from = process.env['INIT_CWD'] ?? process.cwd();
  const path = isAbsolute(opts.binary) ? opts.binary : `${from}/${opts.binary}`;
  try {
    accessSync(path, constants.X_OK);
    bytes = readFileSync(path);
  } catch {
    fail(`no program at ${opts.binary}`);
  }
}
const triple = tripleOf(bytes);
if (triple === null) {
  fail(
    'the binary is no 64-bit Linux or macOS program, or does not say for which libc it was built',
  );
}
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
// A copy of those bytes, which nothing else replaces.
const binary = join(RUN, 'exograph');
writeFileSync(binary, bytes, { mode: 0o755 });

const started = await runGroup(binary, ['--version'], { timeout: 30_000 });
keep(
  `exograph --version, ${bytes.length} bytes, SHA-256 ${createHash('sha256').update(bytes).digest('hex')}`,
  started.error,
  started.stdout,
  started.stderr,
);
if (started.status !== 0) {
  fail(
    `the binary (${triple}) does not start on this machine (${process.platform} ${process.arch}): ${shown(RAW)}`,
  );
}
if (opts.binary !== undefined) await buildUi();

// The scenarios are built in this run's folder. The binary under test goes to them as a
// launcher that notes its start, and cargo's own binary, which a test may run instead,
// becomes a program that only notes that. So the notes say what each scenario ran.
const starts = join(RUN, 'starts');
const launcher = join(RUN, 'launcher');
const note = (/** @type {string} */ which, /** @type {string} */ then) =>
  `#!/bin/sh\necho ${which} >> "$PARITY_STARTS"\n${then}\n`;
writeFileSync(launcher, note('given', 'exec "$PARITY_BINARY" "$@"'), { mode: 0o755 });

/** The built scenario program, or null when it does not build. @returns {Promise<string | null>} */
async function buildScenarios() {
  console.error('parity: building the process scenarios');
  let program = null;
  try {
    const built = await cargoBuilt(['test', '--no-run', '--locked', '--test', ACCEPTANCE], BUILD);
    for (const m of built) {
      if (m.target.kind.includes('test')) program = String(m.executable);
      // Removed first: cargo links it to another file it keeps.
      else if (m.target.kind.includes('bin') && !m.profile.test) {
        rmSync(m.executable);
        writeFileSync(m.executable, note('other', 'exit 97'), { mode: 0o755 });
      }
    }
  } catch (error) {
    keep('building the process scenarios', error);
    return null;
  }
  return program;
}

/** How long a list of tests, and a scenario, may take: one that hangs must not stop the run. */
const LIST = { timeout: 120_000 };
const SCENARIO = { timeout: 600_000 };
/**
 * The journeys take minutes, and each has a time limit of its own. Playwright ends them all
 * a while before it would be stopped, so that it stops the servers itself.
 */
const JOURNEYS = { timeout: 3_600_000 };
const GLOBAL_TIMEOUT = `--global-timeout=${JOURNEYS.timeout - 300_000}`;

/**
 * Runs a program to its end, or its time limit with all it started, and keeps what it said.
 * @param {string} what @param {string} program @param {string[]} args
 * @param {Parameters<typeof runGroup>[2]} options
 */
async function finish(what, program, args, options) {
  const done = await runGroup(program, args, options);
  keep(what, `status ${done.status}`, done.error, done.stdout, done.stderr);
  return done;
}

const scenarios = await buildScenarios();
const scenarioList =
  scenarios === null ? null : await finish('the list of scenarios', scenarios, ['--list'], LIST);
/** @type {import('./parity/judge.mjs').Raw['scenarioRuns']} */
const scenarioRuns = new Map();
for (const name of listedTests(scenarioList) ?? []) {
  console.error(`parity: tests/${ACCEPTANCE}.rs: ${name}`);
  writeFileSync(starts, '');
  const done = await finish(name, String(scenarios), ['--exact', name], {
    ...SCENARIO,
    cwd: REPO,
    env: {
      ...process.env,
      EXOGRAPH_UI_TEST_BIN: launcher,
      PARITY_BINARY: binary,
      PARITY_STARTS: starts,
    },
  });
  scenarioRuns.set(name, { done, starts: readFileSync(starts, 'utf8').split('\n') });
}

const env = {
  ...playwrightEnv(process.env),
  EXOGRAPH_BIN: binary,
  E2E_STRICT: '1',
  E2E_OUT: RUN,
};
const cli = join(UI, 'node_modules', '@playwright', 'test', 'cli.js');
const playwright = [cli, 'test', '-c', 'e2e/playwright.config.ts'];
const list = [...playwright, '--list', '--reporter=json'];
const browserList = await finish('the list of journeys', process.execPath, list, {
  ...LIST,
  cwd: UI,
  env,
});
let browser = null;
if (listedJourneys(browserList) !== null) {
  console.error('parity: the browser journeys, local and hosted; this takes minutes');
  const run = [...playwright, GLOBAL_TIMEOUT];
  const { status } = await runGroup(process.execPath, run, {
    ...JOURNEYS,
    cwd: UI,
    env,
    out: raw,
    err: raw,
  });
  let report = null;
  try {
    report = readFileSync(join(RUN, 'results.json'), 'utf8');
  } catch (error) {
    keep('the report of the journeys', error);
  }
  browser = { status, report };
}
// Still, too: what ran was read from the checkout until now.
const after = differences();
const still = git(['rev-parse', 'HEAD']) === head;
if (before + after !== '')
  keep('what differs from HEAD', 'at the start:', before, 'at the end:', after);
closeSync(raw);

/** @type {import('./parity/judge.mjs').Matrix} */
const matrix = JSON.parse(readFileSync(join(UI, 'e2e', 'parity.json'), 'utf8'));
const { ok, run, verdict, markdown } = assess(matrix, {
  original: opts.original,
  triple,
  revision,
  head,
  clean: before === '' && after === '' && still,
  acceptOmissions: opts['accept-omissions'],
  version: started.stdout ?? '',
  node: process.version,
  scenarioList,
  scenarioRuns,
  browserList,
  browser,
});
writeFileSync(join(RUN, 'report.md'), markdown);
writeFileSync(join(RUN, 'report.json'), `${JSON.stringify({ ok, run, ...verdict }, null, 2)}\n`);
if (opts.record) {
  const kept = join(REPO, 'docs', 'ui', 'parity');
  mkdirSync(kept, { recursive: true });
  writeFileSync(join(kept, `${run.target}.md`), markdown);
}
console.log(markdown);
console.error(`parity: ${ok ? 'passed' : 'NOT passed'}: ${shown(join(RUN, 'report.md'))}`);
console.error(`parity: what the programs and the browser said: ${shown(RAW)}`);
process.exit(ok ? 0 : 1);
