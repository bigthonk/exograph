import { spawnSync } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { expect, it } from 'vitest';

it('reports only named Atlas assertions and their numbers, even among private diagnostics', () => {
  const root = mkdtempSync(join(tmpdir(), 'report-journeys-'));
  try {
    const script = join(root, 'ui/scripts/report-journeys.mjs');
    mkdirSync(join(root, 'ui/scripts'), { recursive: true });
    copyFileSync(join(import.meta.dirname, 'report-journeys.mjs'), script);
    mkdirSync(join(root, 'target/ui-e2e'), { recursive: true });
    const stats = { expected: 1, unexpected: 1 };
    const timing = {
      assertion: 'longMs',
      drawP95Ms: 1.7,
      drawMaxMs: 4,
      scriptPerEventMs: 2.5,
      longMs: [51, 63.2],
    };
    const annotations = [
      'private',
      JSON.stringify({ ...timing, assertion: 'private' }),
      JSON.stringify({ ...timing, longMs: [51, 'private'] }),
      JSON.stringify({ ...timing, drawMaxMs: 'private' }),
      JSON.stringify({
        ...timing,
        assertion: 'drawP95Ms',
        drawP95Ms: 16.700000000000003,
        drawMaxMs: 17,
        longMs: [],
      }),
      JSON.stringify({ ...timing, extra: 'private' }),
    ].map((description) => ({ type: 'atlas-budget', description }));
    const test = {
      status: 'unexpected',
      annotations,
      results: [{ error: { message: 'private', location: { line: 147, file: 'private' } } }],
    };
    const spec = { file: 'atlas.e2e.ts', line: 118, ok: false, tests: [test] };
    const report = { stats, suites: [{ specs: [spec] }], errors: [] };
    writeFileSync(join(root, 'target/ui-e2e/results.json'), JSON.stringify(report));
    const result = spawnSync(process.execPath, [script, '1'], { encoding: 'utf8' });
    expect(result.status).toBe(1);
    expect(result.stdout + result.stderr).not.toContain('private');
    expect(result.stderr.split('\n').slice(0, -1)).toEqual([
      'Failed atlas.e2e.ts:118',
      'Assertion line 147',
      'drawP95Ms drawP95Ms=16.700000000000003 drawMaxMs=17 scriptPerEventMs=2.5 longMs=[]',
      'longMs drawP95Ms=1.7 drawMaxMs=4 scriptPerEventMs=2.5 longMs=[51,63.2]',
      'Playwright did not pass every journey. Reproduce with ui/scripts/check-web.sh.',
    ]);
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
});
