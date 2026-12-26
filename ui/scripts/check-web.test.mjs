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

/** The journeys Playwright would run with these arguments, without the setup of each mode. */
async function journeys(/** @type {string[]} */ ...args) {
  const { stdout } = await promisify(execFile)(
    process.execPath,
    [
      'node_modules/@playwright/test/cli.js',
      'test',
      '--config=e2e/playwright.config.ts',
      '--list',
      '--reporter=list',
      ...args,
    ],
    { cwd: ui },
  );
  return stdout.split('\n').filter((line) => /^ +\[(?!setup )/.test(line));
}

it('CI runs the checks, and every journey in exactly one of its parts', async () => {
  const list = /^ +part:\n((?: +- .+\n)+)/m.exec(workflow)?.[1] ?? '';
  const parts = [...list.matchAll(/- (.+)/g)].map(([, part]) => part?.split(' ') ?? []);
  expect(workflow).toContain('run: ui/scripts/check-web.sh ${{ matrix.part }}\n');
  expect(workflow).not.toMatch(/^ +(include|exclude):/m);
  expect(parts.filter(([name]) => name !== 'journeys')).toEqual([['checks']]);

  const [all, ...split] = await Promise.all([
    journeys(),
    ...parts.filter(([name]) => name === 'journeys').map(([, ...args]) => journeys(...args)),
  ]);
  expect(all?.length).toBeGreaterThan(0);
  expect(split.flat().sort()).toEqual(all?.sort());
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
      const answer = name === 'rustc' ? 'echo host' : `IFS='	'; echo "${name}	$*" >>'${log}'`;
      const folder = name === 'exograph' ? join(root, 'target/portable/host/debug') : bin;
      writeFileSync(join(folder, name), `#!/bin/sh\n${answer}\n`, { mode: 0o755 });
    }
    const script = join(root, 'ui/scripts/check-web.sh');
    copyFileSync(join(ui, 'scripts/check-web.sh'), script);
    const run = spawnSync('sh', [script, ...args], {
      encoding: 'utf8',
      env: { ...process.env, PATH: `${bin}:${process.env['PATH']}` },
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
  const guide = 'node --test ../site/agents/guide.test.mjs';
  const playwright = 'npx playwright test -c e2e/playwright.config.ts';
  const report = 'node scripts/report-journeys.mjs 0';

  const passed = (/** @type {unknown[]} */ ran) => ({ status: 0, stderr: '', ran });

  expect(check()).toEqual(passed([...tests, cargo, guide, playwright, report]));
  expect(check('checks')).toEqual(passed([...tests, cargo, guide]));
  expect(check('journeys', '--project=local', '--grep', 'an empty root')).toEqual(
    passed([
      'npx vitest run scripts/check-web.test.mjs',
      'npm run build',
      cargo,
      `${playwright} --project=local --grep 'an empty root'`,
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
