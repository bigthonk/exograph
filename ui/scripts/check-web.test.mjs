import { execFile, spawnSync } from 'node:child_process';
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';

import { expect, it } from 'vitest';

const ui = join(import.meta.dirname, '..');
const workflow = readFileSync(join(ui, '../.github/workflows/web.yml'), 'utf8');

/** The journeys Playwright would run with these arguments, and the setup of their modes. */
async function list(/** @type {string[]} */ ...args) {
  const cli = 'node_modules/@playwright/test/cli.js';
  const options = ['--config=e2e/playwright.config.ts', '--list', '--reporter=list'];
  const { stdout } = await promisify(execFile)(
    process.execPath,
    [cli, 'test', ...options, ...args],
    { cwd: ui },
  );
  const lines = stdout.split('\n').filter((line) => /^ +\[/.test(line));
  const setup = lines.filter((line) => /^ +\[setup /.test(line));
  return { setup, journeys: lines.filter((line) => !setup.includes(line)) };
}

it('CI runs the checks, and every journey in exactly one of its parts', async () => {
  const lines = workflow.split('\n').filter((line) => !/^\s*(#|$)/.test(line));
  // Line for line, so that no exclusion, condition or part gets in unseen.
  const start = lines.indexOf('      matrix:');
  expect(lines[start + 1]).toBe('        part:');
  const parts = lines.slice(start + 2, lines.indexOf('    env:')).map((line) => line.trim());
  const shards = parts.filter((part) => part.startsWith('- journeys '));
  expect(parts.filter((part) => !shards.includes(part))).toEqual(['- checks']);
  expect(lines.slice(-2)).toEqual([
    '      - name: Check (ui/scripts/check-web.sh)',
    '        run: ui/scripts/check-web.sh ${{ matrix.part }}',
  ]);
  // A part that is skipped, or whose failure does not count, would leave the run green.
  expect(lines.filter((line) => /^\s*(- )?["']?(if|continue-on-error)\b/.test(line))).toEqual([]);

  // The whole list first. Side by side with an empty compile cache, Playwright's processes
  // read each other's unfinished entries and give wrong line numbers.
  const all = await list();
  expect(all.journeys.length).toBeGreaterThan(0);
  const split = await Promise.all(
    shards.map((part) => list(...part.replace('- journeys ', '').split(' '))),
  );
  expect(split.flatMap((part) => part.journeys).sort()).toEqual(all.journeys.sort());
  for (const { setup } of split) expect(setup).toHaveLength(1);
}, 120_000);

/** check-web.sh with these arguments, and what it runs, in order. Every program is a stand-in. */
function check(/** @type {string[]} */ ...args) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), 'check-web-')));
  try {
    const bin = join(root, 'bin');
    const log = join(root, 'log');
    for (const folder of ['bin', 'ui/scripts', 'target/portable/host/debug']) {
      mkdirSync(join(root, folder), { recursive: true });
    }
    for (const name of ['node', 'npm', 'npx', 'cargo', 'rustc', 'exograph']) {
      const answer = name === 'rustc' ? 'echo host' : `IFS='	'; echo "${name}	$*" >>"$CHECK_WEB_LOG"`;
      const folder = name === 'exograph' ? join(root, 'target/portable/host/debug') : bin;
      writeFileSync(join(folder, name), `#!/bin/sh\n${answer}\n`, { mode: 0o755 });
    }
    const script = join(root, 'ui/scripts/check-web.sh');
    copyFileSync(join(ui, 'scripts/check-web.sh'), script);
    const run = spawnSync('sh', [script, ...args], {
      encoding: 'utf8',
      env: { ...process.env, CHECK_WEB_LOG: log, PATH: `${bin}:${process.env['PATH']}` },
    });
    // The folders of site/ and scripts/ are not there, so their patterns stay as written.
    const lines = existsSync(log) ? readFileSync(log, 'utf8').trimEnd().split('\n') : [];
    const ran = lines.map((line) => line.replace(/[^\t]* [^\t]*/g, "'$&'").replaceAll('\t', ' '));
    return { status: run.status, stderr: run.stderr, ran };
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

it('check-web.sh runs what its part says, and hands Playwright the arguments', () => {
  const tests = [
    'node --test ../scripts/discovery/*.test.mjs',
    'npm run check',
    'node --test ../site/*/*.test.mjs ../site/design/tests/*.test.mjs',
  ];
  const cargo = expect.stringMatching(/^cargo build .*--features ui /);
  const scenarios = 'cargo test --locked --manifest-path ../tests/ui/Cargo.toml';
  const guide = 'node --test ../site/agents/guide.test.mjs';
  const playwright = 'npx playwright test -c e2e/playwright.config.ts';
  const report = 'node scripts/report-journeys.mjs 0';

  const passed = (/** @type {unknown[]} */ ran) => ({ status: 0, stderr: '', ran });

  expect(check()).toEqual(passed([...tests, cargo, scenarios, guide, playwright, report]));
  expect(check('checks')).toEqual(passed([...tests, cargo, scenarios, guide]));
  expect(check('journeys', '--project=local', '--grep', 'a --reporter option')).toEqual(
    passed([
      'npx vitest run scripts/check-web.test.mjs',
      'npm run build',
      cargo,
      `${playwright} --project=local --grep 'a --reporter option'`,
      report,
    ]),
  );
});

it.each([
  ['journey'],
  [''],
  ['checks', '--project=local'],
  ['journeys', '--reporter=list'],
  ['journeys', '--project=local', '--reporter', 'list'],
])('check-web.sh refuses what it cannot do: "%s" %s', (...args) => {
  const usage = expect.stringMatching(/^usage: /);
  expect(check(...args)).toEqual({ status: 2, stderr: usage, ran: [] });
});
