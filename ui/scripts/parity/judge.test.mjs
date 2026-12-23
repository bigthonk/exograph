import { execFileSync, spawnSync } from 'node:child_process';
import {
  chmodSync,
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterAll, describe, expect, it } from 'vitest';

import {
  MODES,
  clean,
  journeyKey,
  judge,
  listedTests,
  markdown,
  passes,
  playwrightEnd,
  readPlaywright,
  revisionsOf,
  scenarioKey,
  scenarioOutcome,
  tripleOf,
} from './judge.mjs';

const UI = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
/** @type {import('./judge.mjs').Matrix} */
const real = JSON.parse(readFileSync(join(UI, 'e2e', 'parity.json'), 'utf8'));

const LOADER = '/lib64/ld-linux-x86-64.so.2';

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
  bytes.writeBigUInt64LE(BigInt(loader?.length ?? 0), 96);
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
    expect(tripleOf(elf(62, LOADER))).toBe('x86_64-unknown-linux-gnu');
    // A static program is what its build wrote, never a guess from other text or from none.
    const still = (/** @type {number} */ machine, /** @type {string} */ text) =>
      tripleOf(Buffer.concat([elf(machine, null), Buffer.from(text)]));
    expect(still(62, 'glibc.malloc.arena_max exograph-libc=musl;')).toBe(
      'x86_64-unknown-linux-musl',
    );
    expect(still(183, 'exograph-libc=musl;')).toBe('aarch64-unknown-linux-musl');
    expect(still(62, 'exograph-libc=gnu;')).toBe('x86_64-unknown-linux-gnu');
    expect(still(62, 'glibc.malloc.arena_max')).toBeNull();
    expect(still(62, '')).toBeNull();
    expect(still(62, 'exograph-libc=gnu;exograph-libc=musl;')).toBeNull();
    const nix = `/nix/store/${'h'.repeat(32)}-glibc-2.40-123/lib/ld-linux-x86-64.so.2`;
    expect(tripleOf(elf(62, nix))).toBe('x86_64-unknown-linux-gnu');
    expect(tripleOf(elf(62, '/lib/ld-other.so'))).toBeNull();
    // What a program says of its loader goes before any text it holds.
    const text = Buffer.concat([
      elf(62, '/lib/ld-musl-x86_64.so.1'),
      Buffer.from('exograph-libc=gnu;'),
    ]);
    expect(tripleOf(text)).toBe('x86_64-unknown-linux-musl');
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

  it('asks for a journey of one mode in that mode only', () => {
    const local = { ...matrix, journeys: [{ ...journey, mode: 'local' }] };
    const outcomes = allPass();
    expect(judge(local, target, outcomes, []).problems).toHaveLength(1);
    outcomes.delete(`hosted ${key}`);
    expect(passes(judge(local, target, outcomes, []), false)).toBe(true);
    // No value of `mode` takes a journey out of the check, whatever is omitted.
    const omissions = /** @type {const} */ (['browser', 'process']).map((journeys) => ({
      targets: [target],
      journeys,
      why: 'x',
      issues: [1],
    }));
    for (const mode of ['', 'locale', 'process']) {
      const extra = { file: 'b.e2e.ts', title: 'missing', areas: ['search'], mode };
      const odd = { ...matrix, journeys: [journey, extra], omissions };
      const verdict = judge(odd, target, allPass(), []);
      expect(verdict.problems, mode).toContainEqual(expect.stringContaining('its mode is not'));
      expect(passes(verdict, true), mode).toBe(false);
    }
    outcomes.delete(`local ${key}`);
    expect(passes(judge(local, target, outcomes, []), true)).toBe(false);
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

  it('excuses by a blanket omission what could not run, not what ran and failed', () => {
    const all = {
      targets: [target],
      journeys: /** @type {const} */ ('browser'),
      why: 'x',
      issues: [1],
    };
    const outcomes = allPass().set(`local ${key}`, { status: 'failed' });
    outcomes.delete(`hosted ${key}`);
    const verdict = judge({ ...matrix, omissions: [all] }, target, outcomes, []);
    expect(verdict.failed.map((i) => i.how)).toEqual(['local']);
    expect(verdict.omitted.map((i) => i.how)).toEqual(['hosted']);
  });

  it('never passes a run in which nothing passed, whatever is omitted', () => {
    const all = {
      targets: [target],
      journeys: /** @type {const} */ ('browser'),
      why: 'x',
      issues: [1],
    };
    const verdict = judge({ ...matrix, omissions: [all] }, target, new Map(), []);
    expect(verdict.failed.map((i) => i.how)).toEqual(['process']);
    expect(verdict.omitted.map((i) => i.how)).toEqual(['local', 'hosted']);
    const both = { ...all, journeys: /** @type {const} */ ('process') };
    const none = judge({ ...matrix, omissions: [all, both] }, target, new Map(), []);
    expect(none.failed).toEqual([]);
    expect(passes(none, true)).toBe(false);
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
    expect(errors).toEqual(['setup local: did not run', 'setup hosted: did not run', 'setup']);
  });

  it('wants a setup that passed in each mode, and lists none as a journey', () => {
    const setup = (
      /** @type {string} */ mode,
      /** @type {string} */ status,
      /** @type {object} */ r,
    ) => ({
      projectName: `setup ${mode}`,
      status,
      results: [r],
    });
    const read = (/** @type {object[]} */ ...tests) =>
      readPlaywright({
        suites: [{ title: 'mode.setup.ts', specs: [{ file: 'mode.setup.ts', title: 'x', tests }] }],
      });
    const good = setup('local', 'expected', { status: 'passed' });
    const bad = { status: 'failed', error: { message: 'no UI' } };
    expect(read(good, setup('hosted', 'expected', { status: 'passed' })).errors).toEqual([]);
    expect(read(good, setup('hosted', 'unexpected', bad)).errors).toEqual(['setup hosted: no UI']);
    const skipped = setup('hosted', 'skipped', { status: 'skipped' });
    expect(read(good, skipped).errors).toEqual(['setup hosted: did not run']);
    expect(read(good).errors).toEqual(['setup hosted: did not run']);
    expect(read(good).outcomes.size).toBe(0);
  });

  it('counts a scenario only when it started the binary it was given, and no other', () => {
    const ran = (
      /** @type {number} */ status,
      /** @type {string} */ stdout,
      /** @type {string[]} */ starts = ['given', ''],
    ) => scenarioOutcome('a', { status, stdout }, starts).status;
    expect(ran(0, 'running 1 test\ntest a ... ok\n')).toBe('passed');
    expect(ran(0, 'test a ... ok\n', [''])).toBe('not run');
    expect(ran(0, 'test a ... ok\n', ['given', 'other', ''])).toBe('not run');
    expect(ran(101, 'test a ... FAILED\n', ['other', ''])).toBe('not run');
    expect(ran(101, 'test a ... FAILED\n')).toBe('failed');
    expect(ran(101, 'test a ... FAILED\n', [''])).toBe('failed');
    expect(ran(101, 'test a ... ok\n')).toBe('failed');
    expect(ran(101, 'test a ... ok\n', [''])).toBe('failed');
    // Another program explains a test that failed, not a test program that ended oddly.
    expect(ran(101, 'test a ... ok\n', ['other', ''])).toBe('failed');
    expect(ran(134, 'test a ... FAILED\n', ['other', ''])).toBe('failed');
    expect(ran(0, 'test a ... FAILED\n', ['other', ''])).toBe('failed');
    for (const result of ['ok', 'FAILED']) {
      const killed = { status: null, stdout: `test a ... ${result}\n` };
      expect(scenarioOutcome('a', killed, ['other']).status).toBe('failed');
    }
    expect(ran(0, 'running 0 tests\n')).toBe('failed');
  });

  it('takes the tests of a program from a listing that succeeded', () => {
    const stdout = 'a: test\nin::b: test\nc: benchmark\n\n2 tests, 1 benchmark\n';
    expect(listedTests({ status: 0, stdout })).toEqual(['a', 'in::b']);
    expect(listedTests({ status: 127, stdout: '' })).toBeNull();
    expect(listedTests({ status: null, stdout })).toBeNull();
    // As spawnSync answers for a program that cannot be started.
    const never = { status: null, stdout: null };
    expect(listedTests(never)).toBeNull();
    expect(scenarioOutcome('a', never, ['']).status).toBe('failed');
  });

  it('reports an end of Playwright that no journey explains', () => {
    const item = { key: 'k', name: 'k', areas: [] };
    /** @type {import('./judge.mjs').Item[]} */
    const items = [
      { ...item, how: 'local', status: 'passed' },
      { ...item, how: 'process', status: 'not run' },
    ];
    expect(playwrightEnd({ status: 0, signal: null }, items, [])).toEqual([]);
    expect(playwrightEnd({ status: 1, signal: null }, items, [])).toHaveLength(1);
    expect(playwrightEnd({ status: 1, signal: null }, items, ['setup'])).toEqual([]);
    items.push({ ...item, how: 'hosted', status: 'not run' });
    expect(playwrightEnd({ status: 1, signal: null }, items, [])).toHaveLength(1);
    items.push({ ...item, how: 'hosted', status: 'failed' });
    expect(playwrightEnd({ status: 1, signal: null }, items, [])).toEqual([]);
    expect(playwrightEnd({ status: null, signal: 'SIGKILL' }, items, [])).toHaveLength(1);
  });

  it('keeps credentials and file paths out of a message', () => {
    const red = '\u001b[31m';
    expect(clean(`\n${red}Command failed: /opt/company/build/exograph ui\nmore`)).toBe(
      'Command failed: <path> ui',
    );
    expect(clean('ui exited (2):\nunknown command\nusage')).toBe('ui exited (2): unknown command');
    expect(clean('Authorization: Bearer sample-credential')).toBe(
      'Authorization: Bearer <redacted>',
    );
    expect(clean('goto http://127.0.0.1:1/atlas#token=abc failed')).toBe(
      'goto http://127.0.0.1:1/atlas#token=<redacted>',
    );
    expect(clean('exgui_12ab at file:///x/y and ~/z')).toBe('<redacted> at <url> and <path>');
    expect(clean('error:/Users/example/private/file.rs')).toBe('error:<path>');
    expect(clean("open '/Users/example/My Files/a b.rs' failed")).toBe('open <path> failed');
    expect(clean('linker failed: -L/Users/example/private/lib')).toBe('linker failed: -L<path>');
    expect(clean('failed: -isystem/Users/example/include')).toBe('failed: -isystem<path>');
    expect(clean('getaddrinfo ENOTFOUND box.example.test')).toBe('getaddrinfo ENOTFOUND <host>');
    expect(clean('ECONNREFUSED 192.0.2.10:8080')).toBe('ECONNREFUSED <host>:8080');
    // Whatever form a credential takes after its label, none of it stays.
    for (const label of ['Bearer', 'Basic', 'token=', 'access_token: ', '"token":', "'token': "]) {
      for (const value of ['opaque-1', '"opaque-1"', "'an opaque-1' x", 'Bearer opaque-1']) {
        const text = clean(`sign-in ${label} ${value}`);
        expect(text).toMatch(/^sign-in .*<redacted>$/);
        expect(text).not.toContain('opaque');
      }
    }
    for (const end of ['\r', '\u2028', '\u2029']) {
      expect(clean(`token=first${end}access_token=opaque-1`)).toBe('token=<redacted>');
    }
    expect(clean('Invalid Bearer "token": "opaque-1"')).toBe('Invalid Bearer <redacted>');
    expect(clean("Invalid Basic access_token: 'opaque-1'")).toBe('Invalid Basic <redacted>');
    expect(clean('ECONNREFUSED [2001:db8::10]:8080')).toBe('ECONNREFUSED <host>:8080');
    for (const host of ['2001:db8::10:8080', 'fe80::1%eth0', '::ffff:192.0.2.1']) {
      expect(clean(`connect ECONNREFUSED ${host} - Local`)).toBe(
        'connect ECONNREFUSED <host> - Local',
      );
    }
    expect(clean('ECONNREFUSED 2001:db8:0:0:0:0:0:10')).toBe('ECONNREFUSED <host>');
    // Neither a time nor a Rust path is an address.
    expect(clean('at 12:30:45 in exo_cli::add::bar')).toBe('at 12:30:45 in exo_cli::add::bar');
    expect(clean('get https://build.example.test/x failed')).toBe('get <url> failed');
    expect(clean("goto '/atlas?vault=org' and /api/read")).toBe(
      "goto '/atlas?vault=org' and /api/read",
    );
    expect(clean('lacks an asset of its own page: /assets/a.js')).toContain('/assets/a.js');
  });
});

/**
 * The tests a Rust test file holds, whatever other attributes they have. It reads text, so
 * that `npm test` needs no build; parity.mjs asks the built program.
 */
function testsOf(/** @type {string} */ source) {
  // Raw strings, strings, characters and comments: none of them holds a test.
  const inert =
    /\br(#*)"[\s\S]*?"\1|"(?:\\[\s\S]|[^"\\])*"|'(?:\\.|[^'\\])'|\/\*[\s\S]*?\*\/|\/\/.*/g;
  const code = source.replace(inert, ' ');
  return [...code.matchAll(/#\[test\][\s\S]*?\bfn (\w+)/g)].map((m) => m[1]);
}

describe('ui/e2e/parity.json', () => {
  it('lists each journey of the suite once, and only those', { timeout: 60_000 }, () => {
    const env = { ...process.env };
    // It is part of a title: parity.mjs keeps it out too.
    delete env['E2E_FRAME_P95_MS'];
    const cli = join(UI, 'node_modules', '@playwright', 'test', 'cli.js');
    const args = [cli, 'test', '-c', 'e2e/playwright.config.ts', '--list', '--reporter=json'];
    const done = spawnSync(process.execPath, args, { cwd: UI, encoding: 'utf8', env });
    const suite = [...readPlaywright(JSON.parse(done.stdout)).outcomes.keys()];
    const listed = real.journeys.flatMap((j) =>
      (j.mode === undefined ? MODES : [j.mode]).map(
        (mode) => `${mode} ${journeyKey(j.file, j.title)}`,
      ),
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
        real.journeys.some((j) => !j.mode && j.areas.includes(area)),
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

  it('lists every scenario of tests/ui_acceptance.rs, and no other', () => {
    const source = `//! Uses #[test].
      fn no() {}
      /* As #[test] */ fn no() {} // #[test]
      /*
      #[test]
      fn no() {}
      */
      const NO: (&str, &str, char) = ("#[test] /*", r#"a " #[test]"#, '"');
      #[test]
      #[allow(unused)]
      fn a() {}
      fn no() {}
      #[cfg(unix)] #[test]
      fn b() {}
      #[cfg(unix)] /* Unix only */ #[test] // why
      fn c() {}`;
    expect(testsOf(source)).toEqual(['a', 'b', 'c']);
    // Named here, not taken from the matrix: a matrix without scenarios is wrong too.
    const written = testsOf(readFileSync(join(UI, '..', 'tests', 'ui_acceptance.rs'), 'utf8'));
    expect(written.length).toBeGreaterThan(0);
    const listed = real.scenarios.map((s) => scenarioKey(s.test, s.name));
    expect(listed.sort()).toEqual(written.map((n) => scenarioKey('ui_acceptance', n)).sort());
  });
});

describe('npm run parity', () => {
  const dir = mkdtempSync(join(tmpdir(), 'exograph-parity-'));
  afterAll(() => {
    rmSync(dir, { recursive: true, force: true });
  });
  // Without the caller's GIT_DIR and the like, which can name another repository.
  const env = Object.fromEntries(
    Object.entries(process.env).filter(([name]) => !name.startsWith('GIT_')),
  );
  const run = (/** @type {string[]} */ ...args) => {
    const done = spawnSync(process.execPath, [join(UI, 'scripts', 'parity.mjs'), ...args], {
      encoding: 'utf8',
      env: { ...env, INIT_CWD: dir },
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

  it('sees an untracked file, whatever git is configured to show', () => {
    const repo = join(dir, 'repo');
    const scripts = join(repo, 'ui', 'scripts');
    mkdirSync(join(scripts, 'parity'), { recursive: true });
    mkdirSync(join(repo, 'ui', 'public'));
    for (const file of ['parity.mjs', 'parity/judge.mjs']) {
      copyFileSync(join(UI, 'scripts', file), join(scripts, file));
    }
    const git = (/** @type {string[]} */ ...args) =>
      execFileSync('git', ['-c', 'user.name=t', '-c', 'user.email=t@example.test', ...args], {
        cwd: repo,
        env,
      });
    git('init', '-q');
    git('config', 'status.showUntrackedFiles', 'no');
    git('add', '.');
    git('-c', 'commit.gpgsign=false', 'commit', '-q', '-m', 'x');
    writeFileSync(join(repo, 'ui', 'public', 'extra.svg'), '<svg/>');
    const args = [join(scripts, 'parity.mjs'), '--original'];
    const done = spawnSync(process.execPath, args, { encoding: 'utf8', env });
    expect(done.status).toBe(1);
    expect(done.stderr).toContain('needs a checkout without uncommitted changes');
  });

  it('follows a link before the .. after it', () => {
    mkdirSync(join(dir, 'v3', 'bin'), { recursive: true });
    symlinkSync(join('v3', 'bin'), join(dir, 'current'));
    program('exograph', elf(62, LOADER));
    program(
      join('v3', 'exograph'),
      Buffer.concat([elf(62, LOADER), Buffer.from('exograph-revision=v3;')]),
    );
    expect(run('--binary', 'current/../exograph').err).toContain('built from v3');
  });

  it('fails on a binary that names no commit, or another one', () => {
    const plain = program('plain', elf(62, LOADER));
    expect(run('--binary', plain)).toMatchObject({
      status: 1,
      err: expect.stringContaining('does not say which commit'),
    });
    const other = 'b'.repeat(40);
    const stale = program(
      'stale',
      Buffer.concat([elf(62, LOADER), Buffer.from(`exograph-revision=${other};`)]),
    );
    expect(run('--binary', stale)).toMatchObject({
      status: 1,
      err: expect.stringContaining(`built from ${other}`),
    });
  });
});
