import { execFile, spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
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
  expect(parts.filter(([name]) => name !== 'journeys')).toEqual([['checks']]);

  const [all, ...split] = await Promise.all([
    journeys(),
    ...parts.filter(([name]) => name === 'journeys').map(([, ...args]) => journeys(...args)),
  ]);
  expect(all?.length).toBeGreaterThan(0);
  expect(split.flat().sort()).toEqual(all?.sort());
}, 120_000);

it.each([['journey'], ['checks', '--project=local']])(
  'check-web.sh refuses a part it does not know: %s %s',
  (...args) => {
    const run = spawnSync('sh', [join(ui, 'scripts/check-web.sh'), ...args], { encoding: 'utf8' });
    expect(run.status).toBe(2);
    expect(run.stderr).toMatch(/^usage: /);
  },
);
