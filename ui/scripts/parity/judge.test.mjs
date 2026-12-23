import { spawnSync } from 'node:child_process';
import { chmodSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterAll, describe, expect, it } from 'vitest';

import {
  MODES,
  journeyKey,
  judge,
  markdown,
  passes,
  readCargo,
  readPlaywright,
  revisionsOf,
  scenarioKey,
  tripleOf,
} from './judge.mjs';

const UI = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
/** @type {import('./judge.mjs').Matrix} */
const real = JSON.parse(readFileSync(join(UI, 'e2e', 'parity.json'), 'utf8'));

/** A 64-bit little-endian ELF header with one program header: a PT_INTERP, if `loader`. */
function elf(/** @type {number} */ machine, /** @type {string | null} */ loader) {
  const bytes = Buffer.alloc(256);
  bytes.writeUInt32BE(0x7f454c46, 0);
  bytes[4] = 2;
  bytes[5] = 1;
  bytes.writeUInt16LE(machine, 18);
  bytes.writeBigUInt64LE(64n, 32);
  bytes.writeUInt16LE(56, 54);
  bytes.writeUInt16LE(1, 56);
  bytes.writeUInt32LE(loader === null ? 1 : 3, 64);
  bytes.writeBigUInt64LE(128n, 72);
  bytes.write(loader ?? '', 128);
  return bytes;
}

describe('the evidence in a binary', () => {
  it('reads the commit a build wrote, and tells none and several apart', () => {
    const stamp = `exograph-revision=${'a'.repeat(40)};`;
    expect(revisionsOf(Buffer.from(`\0text${stamp}more${stamp}`))).toEqual(['a'.repeat(40)]);
    expect(revisionsOf(Buffer.from('no stamp'))).toEqual([]);
    expect(revisionsOf(Buffer.from(`${stamp}exograph-revision=b;`))).toHaveLength(2);
  });

  it('reads the platform from the header', () => {
    expect(tripleOf(elf(62, '/lib64/ld-linux-x86-64.so.2'))).toBe('x86_64-unknown-linux-gnu');
    expect(tripleOf(elf(62, null))).toBe('x86_64-unknown-linux-musl');
    expect(tripleOf(elf(183, null))).toBe('aarch64-unknown-linux-musl');
    const mac = Buffer.alloc(64);
    mac.writeUInt32LE(0xfeedfacf, 0);
    mac.writeUInt32LE(0x0100000c, 4);
    expect(tripleOf(mac)).toBe('aarch64-apple-darwin');
    expect(tripleOf(Buffer.from(`#!/bin/sh\n${' '.repeat(80)}`))).toBeNull();
  });
});

describe('the verdict', () => {
  const target = 'rewrite-x86_64-unknown-linux-musl';
  const journey = { file: 'a.e2e.ts', title: 'group › does it', areas: ['search'] };
  const key = journeyKey(journey.file, journey.title);
  /** @type {import('./judge.mjs').Matrix} */
  const matrix = {
    targets: [target],
    areas: ['search'],
    journeys: [journey],
    scenarios: [{ test: 'ui_x', name: 'works', areas: ['search'] }],
    missing: [],
    omissions: [],
  };
  /** @returns {Map<string, import('./judge.mjs').Outcome>} */
  const allPass = () =>
    new Map([
      [`local ${key}`, { status: 'passed' }],
      [`hosted ${key}`, { status: 'passed' }],
      [`process ${scenarioKey('ui_x', 'works')}`, { status: 'passed' }],
    ]);

  it('passes when every journey passed in every mode', () => {
    expect(passes(judge(matrix, target, allPass(), []), false)).toBe(true);
  });

  it('fails when a journey did not run, in one mode or at all', () => {
    const outcomes = allPass();
    outcomes.delete(`hosted ${key}`);
    const verdict = judge(matrix, target, outcomes, []);
    expect(verdict.failed.map((i) => [i.how, i.status])).toEqual([['hosted', 'not run']]);
    expect(passes(verdict, true)).toBe(false);
    expect(passes(judge(matrix, target, new Map(), []), true)).toBe(false);
  });

  it('fails on a problem, an unlisted journey and an unknown target', () => {
    expect(passes(judge(matrix, target, allPass(), ['no report']), true)).toBe(false);
    const more = allPass().set('local ui/e2e/b.e2e.ts: new', { status: 'passed' });
    expect(judge(matrix, target, more, []).problems).toHaveLength(1);
    expect(judge(matrix, 'rewrite-other', allPass(), []).problems).toHaveLength(1);
  });

  it('reports an omission, which stops a release unless it is accepted', () => {
    const omission = { targets: [target], journeys: [key], why: 'later.', issues: [1] };
    const known = { ...matrix, omissions: [omission] };
    const outcomes = allPass().set(`local ${key}`, { status: 'failed', reason: 'no route' });
    const verdict = judge(known, target, outcomes, []);
    expect(verdict.failed).toEqual([]);
    expect(verdict.omitted).toHaveLength(1);
    expect(passes(verdict, false)).toBe(false);
    expect(passes(verdict, true)).toBe(true);
    // Another journey is not excused by it, and it must go once its journeys pass.
    outcomes.set(`process ${scenarioKey('ui_x', 'works')}`, { status: 'failed' });
    expect(passes(judge(known, target, outcomes, []), true)).toBe(false);
    expect(judge(known, target, allPass(), []).problems).toHaveLength(1);
  });

  it('never passes a run in which nothing passed, whatever is omitted', () => {
    const all = {
      targets: [target],
      journeys: /** @type {const} */ ('all'),
      why: 'x',
      issues: [1],
    };
    const verdict = judge({ ...matrix, omissions: [all] }, target, new Map(), []);
    expect(verdict.failed).toEqual([]);
    expect(passes(verdict, true)).toBe(false);
  });

  it('writes what was omitted and why', () => {
    const omission = { targets: [target], journeys: [key], why: 'later.', issues: [7] };
    const outcomes = allPass().set(`local ${key}`, { status: 'failed', reason: 'no route' });
    const verdict = judge({ ...matrix, omissions: [omission] }, target, outcomes, []);
    const run = {
      target,
      when: '2026-12-23',
      file: 'given',
      bytes: 1,
      sha256: 'f',
      version: 'exograph 0.1.0',
      revision: 'abc',
      evidence: 'read from the binary',
      harness: 'abc',
      host: 'linux x64',
      tools: 'Node',
      command: 'npm run parity',
    };
    const text = markdown(matrix, run, verdict, false);
    expect(text).toContain('**Not passed.**');
    expect(text).toContain('| search | 0 of 1 | 1 of 1 | 1 of 1 |');
    expect(text).toContain('## Omitted: later.');
    expect(text).toContain(`- **local** ${key} (failed): no route`);
  });
});

describe('the reports it reads', () => {
  it('takes only a test that ran and passed as passed', () => {
    const test = (/** @type {string} */ status, /** @type {object[]} */ results) => ({
      projectName: 'local',
      status,
      results,
      annotations: [],
    });
    const spec = (/** @type {string} */ title, /** @type {object} */ t) => ({
      file: 'a.e2e.ts',
      title,
      tests: [t],
    });
    const { outcomes, errors } = readPlaywright({
      suites: [
        {
          title: 'a.e2e.ts',
          specs: [spec('top', test('expected', [{ status: 'passed' }]))],
          suites: [
            {
              title: 'group',
              specs: [
                spec('fixme', test('skipped', [{ status: 'skipped' }])),
                spec('meant to fail', test('expected', [{ status: 'failed' }])),
                spec('bad', test('unexpected', [{ status: 'failed', error: { message: 'why' } }])),
                spec('never', test('skipped', [])),
              ],
            },
          ],
        },
      ],
      errors: [{ message: 'setup' }],
    });
    expect([...outcomes]).toEqual([
      ['local ui/e2e/a.e2e.ts: top', { status: 'passed' }],
      ['local ui/e2e/a.e2e.ts: group › fixme', { status: 'not run' }],
      ['local ui/e2e/a.e2e.ts: group › meant to fail', { status: 'failed' }],
      ['local ui/e2e/a.e2e.ts: group › bad', { status: 'failed', reason: 'why' }],
      ['local ui/e2e/a.e2e.ts: group › never', { status: 'not run' }],
    ]);
    expect(errors).toEqual(['setup']);
  });

  it('reads the tests cargo ran', () => {
    const read = readCargo(
      'ui_x',
      'running 3 tests\ntest a ... ok\ntest b ... FAILED\ntest c ... ignored\n',
    );
    expect([...read.values()].map((o) => o.status)).toEqual(['passed', 'failed', 'not run']);
  });
});

describe('ui/e2e/parity.json', () => {
  it('lists each journey of the suite once, and only those', { timeout: 60_000 }, () => {
    const env = { ...process.env };
    // It is part of a title: parity.mjs keeps it out too.
    delete env['E2E_FRAME_P95_MS'];
    const cli = join(UI, 'node_modules', '@playwright', 'test', 'cli.js');
    const args = [cli, 'test', '-c', 'e2e/playwright.config.ts', '--list', '--reporter=json'];
    const done = spawnSync(process.execPath, args, { cwd: UI, encoding: 'utf8', env });
    const suite = [...readPlaywright(JSON.parse(done.stdout)).outcomes.keys()];
    const listed = MODES.flatMap((mode) =>
      real.journeys.map((j) => `${mode} ${journeyKey(j.file, j.title)}`),
    );
    expect(suite.length).toBeGreaterThan(0);
    expect(listed.sort()).toEqual(suite.sort());
  });

  it('covers every area the issue names in both modes, and records omissions by target', () => {
    const areas = ['sign-in', 'graph', 'search', 'review', 'editing', 'attribution'];
    areas.push('live activity', 'keyboard');
    for (const area of areas) {
      expect(real.areas).toContain(area);
      expect(
        real.journeys.some((j) => j.areas.includes(area)),
        area,
      ).toBe(true);
    }
    for (const j of [...real.journeys, ...real.scenarios]) {
      for (const area of j.areas) expect(real.areas).toContain(area);
    }
    for (const omission of real.omissions) {
      expect(omission.issues.length).toBeGreaterThan(0);
      for (const target of omission.targets) expect(real.targets).toContain(target);
    }
    expect(MODES).toEqual(['local', 'hosted']);
  });

  it('names scenarios that exist', () => {
    for (const s of real.scenarios) {
      const source = readFileSync(join(UI, '..', 'tests', `${s.test}.rs`), 'utf8');
      expect(source).toContain(`fn ${s.name}()`);
    }
  });
});

describe('npm run parity', () => {
  const dir = mkdtempSync(join(tmpdir(), 'exograph-parity-'));
  afterAll(() => {
    rmSync(dir, { recursive: true, force: true });
  });
  const run = (/** @type {string[]} */ ...args) => {
    const done = spawnSync(process.execPath, [join(UI, 'scripts', 'parity.mjs'), ...args], {
      encoding: 'utf8',
      env: { ...process.env, INIT_CWD: dir },
    });
    return { status: done.status, err: done.stderr };
  };
  const program = (/** @type {string} */ name, /** @type {Buffer} */ bytes) => {
    writeFileSync(join(dir, name), bytes);
    chmodSync(join(dir, name), 0o755);
    return name;
  };

  it('fails without a binary to test', () => {
    expect(run()).toMatchObject({ status: 1, err: expect.stringContaining('--binary <path>') });
    expect(run('--binary', 'missing')).toMatchObject({
      status: 1,
      err: expect.stringContaining('no program at missing'),
    });
    expect(run('--binary', '.').status).toBe(1);
  });

  it('fails on a binary that names no commit, or another one', () => {
    const plain = program('plain', elf(62, null));
    expect(run('--binary', plain)).toMatchObject({
      status: 1,
      err: expect.stringContaining('does not say which commit'),
    });
    const other = 'b'.repeat(40);
    const stale = program(
      'stale',
      Buffer.concat([elf(62, null), Buffer.from(`exograph-revision=${other};`)]),
    );
    expect(run('--binary', stale)).toMatchObject({
      status: 1,
      err: expect.stringContaining(`built from ${other}`),
    });
  });
});
