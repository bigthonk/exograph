import { execFileSync, spawn, spawnSync } from 'node:child_process';
import {
  chmodSync,
  copyFileSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  readdirSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs';
import { constants, tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import { afterAll, describe, expect, it, vi } from 'vitest';

import {
  ACCEPTANCE,
  MODES,
  PROBLEMS,
  REASONS,
  assess,
  journeyKey,
  judge,
  listedJourneys,
  listedTests,
  passes,
  readBrowser,
  revisionsOf,
  scenarioKey,
  scenarioOutcome,
  tripleOf,
  playwrightEnv,
} from './judge.mjs';
import { runGroup } from './run.mjs';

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

/** Ended: gone, or on Linux dead and only not yet reaped, as where process 1 reaps none. */
const ended = (/** @type {number} */ pid) => {
  try {
    process.kill(pid, 0);
  } catch {
    return true;
  }
  if (process.platform !== 'linux') return false;
  try {
    return /\) [ZX] /.test(readFileSync(`/proc/${pid}/stat`, 'utf8'));
  } catch {
    return true;
  }
};

/** The environment without a caller's GIT_DIR and the like, which can name another repository. */
const env = Object.fromEntries(
  Object.entries(process.env).filter(([name]) => !name.startsWith('GIT_')),
);

/**
 * A repository of its own that holds the runner and `files`, in one commit.
 * @param {Record<string, string>} [files]
 */
function checkout(files = {}) {
  const repo = mkdtempSync(join(tmpdir(), 'exograph-checkout-'));
  const scripts = join(repo, 'ui', 'scripts');
  mkdirSync(join(scripts, 'parity'), { recursive: true });
  mkdirSync(join(repo, 'ui', 'public'));
  for (const file of ['parity.mjs', 'parity/judge.mjs', 'parity/run.mjs']) {
    copyFileSync(join(UI, 'scripts', file), join(scripts, file));
  }
  for (const [file, text] of Object.entries(files)) writeFileSync(join(repo, file), text);
  const git = (/** @type {string[]} */ ...args) =>
    execFileSync('git', ['-c', 'user.name=t', '-c', 'user.email=t@example.test', ...args], {
      cwd: repo,
      env,
    });
  git('init', '-q');
  writeFileSync(join(repo, '.git', 'info', 'exclude'), '/target\n');
  git('add', '.');
  git('-c', 'commit.gpgsign=false', 'commit', '-q', '-m', 'x');
  return { repo, git, script: join(scripts, 'parity.mjs') };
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

const target = 'rewrite-x86_64-unknown-linux-musl';
const journey = { file: 'a.e2e.ts', title: 'group › does it', areas: ['search'] };
const key = journeyKey(journey.file, journey.title);
const works = `process ${scenarioKey(ACCEPTANCE, 'works')}`;
/** @type {import('./judge.mjs').Matrix} */
const matrix = {
  targets: [target],
  areas: ['search'],
  journeys: [journey],
  scenarios: [{ test: ACCEPTANCE, name: 'works', areas: ['search'] }],
  missing: [],
  omissions: [],
};

describe('the verdict', () => {
  const lists = { browser: [`local ${key}`, `hosted ${key}`], process: [works] };
  const every = [...lists.browser, ...lists.process];
  /** @typedef {import('./judge.mjs').Outcome} Outcome */
  /** @returns {Map<string, Outcome>} */
  const allPass = () => new Map(every.map((k) => [k, { status: 'passed' }]));
  /** @type {Outcome} */
  const failed = { status: 'failed', reason: 'failed' };
  /** @type {(journeys: 'browser' | 'process' | string[]) => import('./judge.mjs').Omission} */
  const omit = (journeys) => ({ targets: [target], journeys, why: 'later.', issues: [1] });
  const blanket = [omit('browser'), omit('process')];
  const codes = (/** @type {import('./judge.mjs').Verdict} */ v) => v.problems.map((p) => p.code);

  it('passes when every journey passed in every mode', () => {
    expect(passes(judge(matrix, target, lists, allPass()), false)).toBe(true);
  });

  it('fails when a journey did not run, in one mode or at all', () => {
    const outcomes = allPass();
    outcomes.delete(`hosted ${key}`);
    const verdict = judge(matrix, target, lists, outcomes);
    expect(verdict.failed).toMatchObject([{ how: 'hosted', reason: 'no-result' }]);
    expect(passes(verdict, true)).toBe(false);
    expect(passes(judge(matrix, target, lists, new Map()), true)).toBe(false);
  });

  it('asks for a journey of one mode in that mode only', () => {
    const local = { ...matrix, journeys: [{ ...journey, mode: 'local' }] };
    const one = { ...lists, browser: [`local ${key}`] };
    const outcomes = allPass();
    outcomes.delete(`hosted ${key}`);
    expect(passes(judge(local, target, one, outcomes), false)).toBe(true);
    // The suite holds it in the other mode too.
    expect(codes(judge(local, target, lists, allPass()))).toEqual(['not-in-matrix']);
    // No value of `mode` takes a journey out of the check, whatever is omitted.
    for (const mode of ['', 'locale', 'process']) {
      const extra = { file: 'b.e2e.ts', title: 'missing', areas: ['search'], mode };
      const odd = { ...matrix, journeys: [journey, extra], omissions: blanket };
      const verdict = judge(odd, target, lists, allPass());
      expect(codes(verdict), mode).toContain('unknown-mode');
      expect(passes(verdict, true), mode).toBe(false);
    }
  });

  it('fails on a problem and on an unknown target', () => {
    const dirty = judge(matrix, target, lists, allPass(), [{ code: 'dirty-checkout' }]);
    expect(passes(dirty, true)).toBe(false);
    expect(codes(judge(matrix, 'rewrite-other', lists, allPass()))).toEqual(['unknown-target']);
  });

  it('fails when a suite holds other tests than the matrix lists, whatever is omitted', () => {
    const omitted = { ...matrix, omissions: blanket };
    for (const suite of /** @type {const} */ (['browser', 'process'])) {
      const more = { ...lists, [suite]: [...lists[suite], 'local new', 'local newer'] };
      const extra = judge(omitted, target, more, allPass());
      expect(extra.problems).toContainEqual({ code: 'not-in-matrix', of: `${suite}, 2` });
      expect(passes(extra, true)).toBe(false);
      const less = judge(omitted, target, { ...lists, [suite]: [] }, new Map());
      expect(codes(less)).toContain('not-in-suite');
      expect(less.failed[0]).toMatchObject({ reason: 'not-in-suite' });
      expect(passes(less, true)).toBe(false);
    }
  });

  it('fails a suite whose list cannot be read, and only that one, whatever is omitted', () => {
    for (const omissions of [blanket, [omit([key, scenarioKey(ACCEPTANCE, 'works')])]]) {
      const omitted = { ...matrix, omissions };
      const verdict = judge(omitted, target, { ...lists, process: null }, allPass());
      expect(verdict.problems).toContainEqual({ code: 'list-unreadable', of: 'process' });
      expect(verdict.failed).toMatchObject([{ how: 'process', reason: 'list-unreadable' }]);
      expect(verdict.items.filter((i) => i.status === 'passed')).toHaveLength(2);
      expect(passes(verdict, true)).toBe(false);
      const browser = judge(omitted, target, { ...lists, browser: null }, allPass());
      expect(browser.failed.map((i) => i.how)).toEqual(MODES);
      const gone = judge(omitted, target, { ...lists, browser: [] }, allPass());
      expect(gone.failed.map((i) => i.how)).toEqual(MODES);
    }
  });

  it('fails when more ran than the suite said it holds', () => {
    for (const [suite, name] of [
      ['browser', 'local ui/e2e/c.e2e.ts: extra'],
      ['process', 'process extra'],
    ]) {
      const verdict = judge(matrix, target, lists, allPass().set(String(name), failed));
      expect(verdict.problems).toEqual([{ code: 'not-in-matrix', of: `${suite}, 1` }]);
      expect(passes(verdict, true)).toBe(false);
    }
  });

  it('reports an omission, which stops a release unless it is accepted', () => {
    const known = { ...matrix, omissions: [omit([key])] };
    const outcomes = allPass().set(`local ${key}`, failed);
    const verdict = judge(known, target, lists, outcomes);
    expect(verdict.failed).toEqual([]);
    expect(verdict.omitted).toHaveLength(1);
    expect(passes(verdict, false)).toBe(false);
    expect(passes(verdict, true)).toBe(true);
    // Another journey is not excused by it, and it must go once its journeys pass.
    expect(passes(judge(known, target, lists, outcomes.set(works, failed)), true)).toBe(false);
    expect(codes(judge(known, target, lists, allPass()))).toEqual(['omission-over']);
  });

  it('excuses by a blanket omission what could not run, not what ran and failed', () => {
    const outcomes = allPass().set(`local ${key}`, failed);
    outcomes.delete(`hosted ${key}`);
    const known = { ...matrix, omissions: [omit('browser')] };
    const verdict = judge(known, target, lists, outcomes);
    expect(verdict.failed.map((i) => i.how)).toEqual(['local']);
    expect(verdict.omitted.map((i) => i.how)).toEqual(['hosted']);
    // It is over when its checks pass, not when they fail.
    expect(codes(judge(known, target, lists, allPass()))).toEqual(['omission-over']);
    outcomes.set(`hosted ${key}`, failed);
    expect(codes(judge(known, target, lists, outcomes))).toEqual([]);
  });

  it('reports an omission that is malformed or names no check, and excuses nothing by it', () => {
    const outcomes = allPass();
    outcomes.delete(`hosted ${key}`);
    for (const journeys of [key, 'Browser', '', [], [key, 'ui/e2e/a.e2e.ts: nobody wrote it']]) {
      const bad = /** @type {never} */ (journeys);
      const known = { ...matrix, omissions: [omit(bad)] };
      const verdict = judge(known, target, lists, outcomes);
      expect(verdict.omitted).toEqual([]);
      expect(verdict.failed).toHaveLength(1);
      expect(codes(verdict)).toEqual(['bad-omission']);
      // One of another target is as wrong.
      const apart = { ...known, omissions: [{ ...omit(bad), targets: ['another'] }] };
      expect(codes(judge(apart, target, lists, allPass()))).toEqual(['bad-omission']);
    }
  });

  it('counts a check that is listed twice once, and says so', () => {
    const twice = {
      ...matrix,
      journeys: [...matrix.journeys, ...matrix.journeys],
      scenarios: [...matrix.scenarios, ...matrix.scenarios],
    };
    const verdict = judge(twice, target, lists, allPass());
    expect(verdict.items).toHaveLength(3);
    expect(new Set(codes(verdict))).toEqual(new Set(['listed-twice']));
    expect(passes(verdict, true)).toBe(false);
  });

  it('never passes a run in which nothing passed, whatever is omitted', () => {
    const none = judge({ ...matrix, omissions: blanket }, target, lists, new Map());
    expect(none.failed).toEqual([]);
    expect(none.omitted).toHaveLength(3);
    expect(passes(none, true)).toBe(false);
  });
});

/** A Playwright test as its JSON report writes it. */
const played = (
  /** @type {string} */ projectName,
  /** @type {string} */ status,
  /** @type {object[]} */ results,
) => ({ projectName, status, results, annotations: [] });
const setupsPass = {
  title: 'mode.setup.ts',
  specs: [
    {
      file: 'mode.setup.ts',
      title: 'serves',
      tests: MODES.map((m) => played(`setup ${m}`, 'expected', [{ status: 'passed' }])),
    },
  ],
};
/** @param {object[]} suites @param {object[]} [errors] */
const report = (suites, errors = []) =>
  JSON.stringify({ config: { version: '1.66.1' }, suites, errors });

describe('what the suites say', () => {
  it('takes only a test that ran and passed as passed', () => {
    const spec = (/** @type {string} */ title, /** @type {object} */ t) => ({
      file: 'a.e2e.ts',
      title,
      tests: [t],
    });
    const suite = {
      title: 'a.e2e.ts',
      specs: [spec('top', played('local', 'expected', [{ status: 'passed' }]))],
      suites: [
        {
          title: 'group',
          specs: [
            spec('fixme', played('local', 'skipped', [{ status: 'skipped' }])),
            spec('meant to fail', played('local', 'expected', [{ status: 'failed' }])),
            spec('slow', played('local', 'unexpected', [{ status: 'timedOut' }])),
            spec('never', played('local', 'skipped', [])),
          ],
        },
      ],
    };
    const { outcomes, problems } = readBrowser({ status: 1, report: report([setupsPass, suite]) });
    expect([...outcomes]).toEqual([
      ['local ui/e2e/a.e2e.ts: top', { status: 'passed' }],
      ['local ui/e2e/a.e2e.ts: group › fixme', { status: 'not run', reason: 'no-result' }],
      ['local ui/e2e/a.e2e.ts: group › meant to fail', { status: 'failed', reason: 'failed' }],
      ['local ui/e2e/a.e2e.ts: group › slow', { status: 'failed', reason: 'timed-out' }],
      ['local ui/e2e/a.e2e.ts: group › never', { status: 'not run', reason: 'no-result' }],
    ]);
    expect(problems).toEqual([]);
  });

  it('wants a setup that passed in each mode, and lists none as a journey', () => {
    const setup = (/** @type {object[]} */ ...tests) =>
      readBrowser({
        status: 1,
        report: report([{ specs: [{ file: 'mode.setup.ts', title: 'x', tests }] }]),
      });
    const good = played('setup local', 'expected', [{ status: 'passed' }]);
    const missing = [{ code: 'setup-failed', of: 'hosted' }];
    const bad = played('setup hosted', 'unexpected', [{ status: 'failed' }]);
    expect(setup(good, bad).problems).toEqual(missing);
    const skipped = played('setup hosted', 'skipped', [{ status: 'skipped' }]);
    expect(setup(good, skipped).problems).toEqual(missing);
    expect(setup(good).problems).toEqual(missing);
    expect(setup(good).outcomes.size).toBe(0);
  });

  it('reports an end of Playwright that nothing explains', () => {
    const run = (/** @type {number | null} */ status, /** @type {string | null} */ text) =>
      readBrowser({ status, report: text }).problems.map((p) => p.code);
    const local = (/** @type {string} */ status) => ({
      specs: [
        { file: 'a.e2e.ts', title: 'a', tests: [played('local', 'unexpected', [{ status }])] },
      ],
    });
    expect(run(0, report([setupsPass]))).toEqual([]);
    expect(run(1, report([setupsPass]))).toEqual(['browser-exit']);
    expect(run(1, report([setupsPass, local('skipped')]))).toEqual(['browser-exit']);
    expect(run(1, report([setupsPass, local('failed')]))).toEqual([]);
    expect(run(null, report([setupsPass, local('failed')]))).toEqual(['browser-exit']);
    expect(run(1, report([setupsPass], [{ message: 'x' }]))).toEqual(['browser-error']);
    for (const text of [null, '', '{}', 'no JSON']) expect(run(1, text)).toEqual(['no-report']);
  });

  it('counts a scenario only when it started the binary it was given, and no other', () => {
    const ran = (
      /** @type {number | null} */ status,
      /** @type {string | null} */ stdout,
      /** @type {string[]} */ starts = ['given', ''],
    ) => {
      const outcome = scenarioOutcome('a', { status, stdout }, starts);
      return outcome.status === 'passed' ? 'passed' : outcome.reason;
    };
    expect(ran(0, 'running 1 test\ntest a ... ok\n')).toBe('passed');
    expect(ran(0, 'test a ... ok\n', [''])).toBe('other-program');
    expect(ran(0, 'test a ... ok\n', ['given', 'other', ''])).toBe('other-program');
    expect(ran(101, 'test a ... FAILED\n', ['other', ''])).toBe('other-program');
    expect(ran(101, 'test a ... FAILED\n')).toBe('failed');
    expect(ran(101, 'test a ... FAILED\n', [''])).toBe('failed');
    // Another program explains a test that failed, not a test program that ended oddly.
    for (const starts of [['given', ''], ['other', ''], ['']]) {
      expect(ran(101, 'test a ... ok\n', starts)).toBe('odd-exit');
      expect(ran(134, 'test a ... FAILED\n', starts)).toBe('odd-exit');
      expect(ran(0, 'test a ... FAILED\n', starts)).toBe('odd-exit');
      expect(ran(null, 'test a ... ok\n', starts)).toBe('odd-exit');
    }
    expect(ran(0, 'running 0 tests\n')).toBe('no-result');
    expect(ran(null, null)).toBe('not-started');
    // One that was stopped at its time limit, whatever it had said by then.
    const error = Object.assign(new Error('spawnSync'), { code: 'ETIMEDOUT' });
    for (const stdout of ['running 1 test\n', 'test a ... ok\n']) {
      const done = { status: null, stdout, error };
      expect(scenarioOutcome('a', done, ['given'])).toEqual({
        status: 'failed',
        reason: 'timed-out',
      });
    }
  });

  it('reads the lists of the suites, or says that it cannot', () => {
    const stdout = 'a: test\nin::b: test\n\n2 tests, 0 benchmarks\n';
    expect(listedTests({ status: 0, stdout })).toEqual(['a', 'in::b']);
    const suite = {
      title: 'a.e2e.ts',
      specs: [{ file: 'a.e2e.ts', title: 'a', tests: MODES.map((m) => played(m, 'skipped', [])) }],
    };
    const list = report([setupsPass, suite]);
    expect(listedJourneys({ status: 0, stdout: list })).toEqual([
      'local ui/e2e/a.e2e.ts: a',
      'hosted ui/e2e/a.e2e.ts: a',
    ]);
    // An exit by a program that cannot load, a signal, and one that cannot be started.
    for (const read of [listedTests, listedJourneys]) {
      expect(read({ status: 127, stdout: '' })).toBeNull();
      expect(read({ status: null, stdout: list })).toBeNull();
      expect(read({ status: null, stdout: null })).toBeNull();
      expect(read(null)).toBeNull();
    }
    expect(listedJourneys({ status: 0, stdout: 'no JSON' })).toBeNull();
    expect(listedJourneys({ status: 0, stdout: report([suite, suite]) })).toBeNull();
    // A line that is not read, and a listing cut short.
    for (const said of [
      'a: test\nb: TEST\n\n2 tests, 0 benchmarks\n',
      'a: test\nb: TEST\n\n1 test, 0 benchmarks\n',
      'a: test\na: test\n\n2 tests, 0 benchmarks\n',
      'a: test\n\n1 test, 0 benchmarks\nb: test\n\n1 test, 0 benchmarks\n',
      'a: test\n',
      '',
    ]) {
      expect(listedTests({ status: 0, stdout: said })).toBeNull();
    }
    expect(listedTests({ status: 0, stdout: 'a: test\n\n1 test, 0 benchmarks\n' })).toEqual(['a']);
    expect(listedJourneys({ status: 0, stdout: report([suite], [{ message: 'x' }]) })).toBeNull();
  });
});

describe('the report', () => {
  /**
   * A run in which every program and the browser say `text` wherever they can say anything.
   * @param {string} text @returns {import('./judge.mjs').Raw}
   */
  const saying = (text) => {
    // A listing has a test a line, and no space in a name.
    const more = `more-${text.replace(/\s/g, '-')}`;
    const said = {
      status: 'failed',
      error: { message: text, stack: text, value: text },
      errors: [{ message: text }],
      stdout: [{ text }],
      attachments: [{ name: text, path: text }],
    };
    const note = [{ type: text, description: text }];
    const failing = { ...played('local', 'unexpected', [said]), annotations: note };
    const suites = [
      {
        title: 'mode.setup.ts',
        specs: [
          {
            file: 'mode.setup.ts',
            title: text,
            tests: [{ ...failing, projectName: 'setup local' }],
          },
        ],
      },
      {
        title: 'a.e2e.ts',
        suites: [
          { title: 'group', specs: [{ file: 'a.e2e.ts', title: 'does it', tests: [failing] }] },
          {
            title: text,
            specs: [
              { file: text, title: text, tests: [failing, { ...failing, projectName: text }] },
            ],
          },
        ],
      },
    ];
    const browser = JSON.stringify({
      config: { version: text },
      suites,
      errors: [{ message: text }],
    });
    const list = JSON.stringify({ suites, errors: [] });
    return {
      builtHere: false,
      triple: 'x86_64-unknown-linux-musl',
      revision: 'a'.repeat(40),
      head: 'b'.repeat(40),
      clean: false,
      acceptOmissions: false,
      version: `exograph ${text}`,
      node: text,
      scenarioList: {
        status: 0,
        stdout: `works: test\n${more}: test\n\n2 tests, 0 benchmarks\n`,
      },
      scenarioRuns: new Map([
        [
          'works',
          {
            done: { status: 101, stdout: `${text}\ntest works ... FAILED\n${text}` },
            starts: [text],
          },
        ],
        [more, { done: { status: 1, stdout: text }, starts: [text] }],
      ]),
      browserList: { status: 0, stdout: list },
      browser: { status: 7, report: browser },
    };
  };
  const written = (/** @type {import('./judge.mjs').Raw} */ raw) => {
    const { markdown, ...rest } = assess(matrix, raw);
    return `${markdown}\n${JSON.stringify(rest)}`;
  };

  it('is the same whatever the programs and the browser say', () => {
    const plain = written(saying('a-marker'));
    expect(plain).not.toContain('a-marker');
    for (const text of [
      'token=opaque-1',
      'Bearer opaque-1',
      '/home/someone/file: no\r\nsuch file',
      '`|<b>x</b>\u2028',
      '1.2.3 and more',
      '1.2.3\n1.2.3',
    ]) {
      expect(written(saying(text)), text).toBe(plain);
    }
    // And everything they said was looked at.
    for (const code of /** @type {const} */ ([
      'not-in-matrix',
      'setup-failed',
      'browser-error',
      'browser-exit',
    ])) {
      expect(plain).toContain(PROBLEMS[code]);
    }
  });

  it('takes a version only in its own form', () => {
    const run = (/** @type {string} */ version) =>
      assess(matrix, { ...saying('x'), version }).run.exograph;
    expect(run('exograph 0.1.0\n')).toBe('0.1.0');
    expect(run('exograph 0.2.0-rc.1\n')).toBe('0.2.0-rc.1');
    for (const text of [
      '0.1.0',
      'exograph 0.1.0 /home/x',
      'exograph 0.1.0-token',
      'exograph 0.2.0-rc.1-token',
      'exograph 0.2.0-rc.1.token',
      'exograph 0.2.0-rc.',
      'exograph 0.2.0-rc.12345',
      '',
      'exograph',
    ]) {
      expect(run(text)).toBe('unrecognised');
    }
  });

  it('shows the version of a prerelease, which changes no verdict', () => {
    const suite = {
      title: 'a.e2e.ts',
      specs: [
        {
          file: 'a.e2e.ts',
          title: 'group › does it',
          tests: MODES.map((m) => played(m, 'expected', [{ status: 'passed' }])),
        },
      ],
    };
    const browser = { status: 0, report: report([setupsPass, suite]) };
    /** @type {import('./judge.mjs').Raw} */
    const passing = {
      ...saying('x'),
      clean: true,
      scenarioList: { status: 0, stdout: 'works: test\n\n1 test, 0 benchmarks\n' },
      scenarioRuns: new Map([
        ['works', { done: { status: 0, stdout: 'test works ... ok\n' }, starts: ['given'] }],
      ]),
      browserList: { status: 0, stdout: browser.report },
      browser,
    };
    for (const [raw, passed] of /** @type {const} */ ([
      [passing, true],
      [saying('x'), false],
    ])) {
      const { ok, verdict } = assess(matrix, { ...raw, version: 'exograph 0.2.0\n' });
      const rc = assess(matrix, { ...raw, version: 'exograph 0.2.0-rc.1\n' });
      expect(rc.run.exograph).toBe('0.2.0-rc.1');
      expect(rc.markdown).toContain('| Versions | exograph 0.2.0-rc.1, Node ');
      expect(ok).toBe(passed);
      expect({ ok: rc.ok, verdict: rc.verdict }).toEqual({ ok, verdict });
    }
  });

  it('names what failed and what was omitted, each with its code', () => {
    const omissions = [{ targets: [target], journeys: [key], why: 'later.', issues: [7] }];
    const { markdown } = assess({ ...matrix, omissions }, saying('x'));
    expect(markdown).toContain('**Not passed.**');
    expect(markdown).toContain('| search | 0 of 1 | 0 of 1 | 0 of 1 |');
    expect(markdown).toContain('## Omitted: later.');
    // The journeys are of another commit than the binary.
    expect(markdown).toContain(`--binary <path> --revision ${'a'.repeat(40)}\``);
    expect(markdown).toContain(`- **local** ${key} (failed: \`failed\`)`);
    expect(markdown).toContain(
      `- **process** ${scenarioKey(ACCEPTANCE, 'works')} (failed: \`failed\`)`,
    );
  });

  it('has every code explained in the guide', () => {
    const guide = readFileSync(join(UI, '..', 'docs', 'ui', 'PARITY.md'), 'utf8');
    for (const code of REASONS) expect(guide).toContain(`| \`${code}\` |`);
  });

  it('leaves what was said in a folder that git ignores', () => {
    const { repo, git } = checkout();
    // By this repository's own rules alone.
    writeFileSync(join(repo, '.git', 'info', 'exclude'), '');
    copyFileSync(join(UI, '..', '.gitignore'), join(repo, '.gitignore'));
    // The traces and the report of the browser can hold a token as the log can.
    for (const file of ['raw.log', 'results.json', 'artifacts/x/trace.zip']) {
      const path = `target/ui-parity/rewrite-x/${file}`;
      const said = git('-c', 'core.excludesFile=/dev/null', 'check-ignore', path);
      expect(said.toString().trim()).toBe(path);
    }
    rmSync(repo, { recursive: true });
  });
});

describe('a program that the runner supervises', () => {
  // It waits for a child, whose number that child `says`, as a scenario waits for the binary.
  const waiting = (/** @type {string} */ says) => {
    const child = JSON.stringify(`setInterval(() => {}, 1000); ${says}`);
    return `require('node:child_process').execFileSync(process.execPath, ['-e', ${child}], { stdio: 'inherit' })`;
  };
  const gone = async (/** @type {number} */ pid) => {
    expect(pid).toBeGreaterThan(0);
    await vi.waitFor(() => {
      expect(ended(pid)).toBe(true);
    });
  };

  it('ends at its time limit with everything it started', async () => {
    const done = await runGroup(process.execPath, ['-e', waiting('console.log(process.pid)')], {
      timeout: 3000,
    });
    expect(done.error).toMatchObject({ code: 'ETIMEDOUT' });
    await gone(Number(done.stdout));
  });

  it.each(
    /** @type {const} */ ([
      ['SIGINT', '{ timeout: 60_000 }'],
      ['SIGTERM', '{ timeout: 60_000 }'],
      // As the journeys run: what they say goes to a file.
      ['SIGTERM', '{ timeout: 60_000, out: 2, err: 2 }'],
    ]),
  )(
    'ends so too on %s, run with %s',
    async (signal, options) => {
      // Another runner, which is interrupted once the child has written its number.
      const said = join(mkdtempSync(join(tmpdir(), 'exograph-run-')), 'pid');
      const says = `require('node:fs').writeFileSync(${JSON.stringify(said)}, String(process.pid))`;
      const run = pathToFileURL(join(UI, 'scripts', 'parity', 'run.mjs')).href;
      const script = `
      import { runGroup } from ${JSON.stringify(run)};
      await runGroup(process.execPath, ['-e', ${JSON.stringify(waiting(says))}], ${options});`;
      const runner = spawn(process.execPath, ['--input-type=module', '-e', script]);
      const end = new Promise((done) =>
        runner.on('exit', (code) => {
          done(code);
        }),
      );
      const pid = await vi.waitFor(() => {
        const text = readFileSync(said, 'utf8');
        expect(text).not.toBe('');
        return Number(text);
      }, 10_000);
      runner.kill(signal);
      expect(await end).toBe(128 + constants.signals[signal]);
      await gone(pid);
      rmSync(dirname(said), { recursive: true });
    },
    20_000,
  );

  it('gives what it said when it ends by itself, or that it did not start', async () => {
    const args = ['-e', 'console.log(1); process.exit(3)'];
    const done = await runGroup(process.execPath, args, { timeout: 30_000 });
    expect(done).toEqual({ status: 3, stdout: '1\n', stderr: '' });
    const none = await runGroup(join(UI, 'no-such-program'), [], { timeout: 30_000 });
    expect(none).toMatchObject({ status: null, stdout: null });
  });
});

describe('the environment of the journeys', () => {
  it('keeps nothing of how the caller set up Playwright but its browsers', () => {
    const kept = { PATH: '/bin', PWD: '/here', PLAYWRIGHT_BROWSERS_PATH: '/browsers' };
    const theirs = {
      PLAYWRIGHT_JSON_OUTPUT_FILE: 'results.json',
      PLAYWRIGHT_HTML_OUTPUT_DIR: 'report',
      PLAYWRIGHT_HTML_OPEN: 'always',
      PW_TEST_HTML_REPORT_OPEN: 'always',
      PWDEBUG: '1',
      PWTEST_WATCH: '1',
      SELENIUM_REMOTE_URL: 'http://127.0.0.1:1',
      E2E_FRAME_P95_MS: '100',
    };
    expect(playwrightEnv({ ...theirs, ...kept })).toEqual(kept);
  });
});

describe('ui/e2e/parity.json', () => {
  it('lists each journey of the suite once, and only those', { timeout: 60_000 }, () => {
    const env = playwrightEnv(process.env);
    const cli = join(UI, 'node_modules', '@playwright', 'test', 'cli.js');
    const args = [cli, 'test', '-c', 'e2e/playwright.config.ts', '--list', '--reporter=json'];
    const suite = listedJourneys(
      spawnSync(process.execPath, args, {
        cwd: UI,
        encoding: 'utf8',
        env,
        timeout: 50_000,
        killSignal: 'SIGKILL',
      }),
    );
    const listed = real.journeys.flatMap((j) =>
      (j.mode === undefined ? MODES : [j.mode]).map((m) => `${m} ${journeyKey(j.file, j.title)}`),
    );
    expect(suite?.length).toBeGreaterThan(0);
    expect(listed.sort()).toEqual(suite?.sort());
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
      for (const t of omission.targets) expect(real.targets).toContain(t);
    }
    expect(MODES).toEqual(['local', 'hosted']);
  });
});

describe('npm run parity', () => {
  const dir = mkdtempSync(join(tmpdir(), 'exograph-parity-'));
  afterAll(() => {
    rmSync(dir, { recursive: true, force: true });
  });
  const { repo: ours, script } = checkout();
  afterAll(() => {
    rmSync(ours, { recursive: true, force: true });
  });
  const run = (/** @type {string[]} */ ...args) => {
    const done = spawnSync(process.execPath, [script, ...args], {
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
    const { repo, git, script } = checkout();
    git('config', 'status.showUntrackedFiles', 'no');
    writeFileSync(join(repo, 'ui', 'public', 'extra.svg'), '<svg/>');
    const args = [script, '--build'];
    const done = spawnSync(process.execPath, args, { encoding: 'utf8', env });
    expect(done.status).toBe(1);
    expect(done.stderr).toContain('needs a checkout without uncommitted changes');
    // The build takes these in although git ignores them. Nothing else is left to find: the
    // runner's own folder is ignored here as in this repository.
    rmSync(join(repo, 'ui', 'public', 'extra.svg'));
    writeFileSync(
      join(repo, '.git', 'info', 'exclude'),
      'extra.svg\nvite.config.js\nscratch*/\n.DS_Store\ndist/\nnode_modules/\n__pycache__/\n/target\n/tests/ui/target/\n/examples/import/target/\n',
    );
    for (const name of [
      join('ui', 'public', 'extra.svg'),
      join('ui', 'vite.config.js'),
      join('examples', 'resume', 'fixture', 'scratch-a', 'note.md'),
      join('ui', 'public', '__pycache__', 'icons.pyc'),
      join('ui', 'public', '.DS_Store'),
      join('examples', 'resume', 'fixture', '__pycache__', 'a.pyc'),
    ]) {
      mkdirSync(dirname(join(repo, name)), { recursive: true });
      writeFileSync(join(repo, name), 'x');
      expect(git('status', '--porcelain', '--untracked-files=all').toString()).toBe('');
      const ignored = spawnSync(process.execPath, args, { encoding: 'utf8', env });
      expect(ignored.stderr, name).toContain('needs a checkout without uncommitted changes');
      rmSync(join(repo, name));
      // With the folder that git ignores as a whole.
      rmSync(join(repo, 'examples'), { recursive: true, force: true });
      rmSync(join(repo, 'ui', 'public'), { recursive: true });
      mkdirSync(join(repo, 'ui', 'public'));
    }
    // What the tools leave is no change: this gets as far as the UI's build.
    for (const left of [
      'ui/dist',
      'ui/node_modules/x',
      'eval/handoff/__pycache__',
      'examples/import/target/debug',
      'tests/ui/target/debug',
      'examples/import/exposure/__pycache__',
    ]) {
      mkdirSync(join(repo, left), { recursive: true });
      writeFileSync(join(repo, left, 'x'), 'x');
    }
    writeFileSync(join(repo, 'ui', '.DS_Store'), 'x');
    const built = spawnSync(process.execPath, args, { encoding: 'utf8', env });
    expect(built.stderr).toContain('the UI does not build');
    // Git says nothing of a change to a file that is marked so.
    const judge = join('ui', 'scripts', 'parity', 'judge.mjs');
    git('update-index', '--assume-unchanged', judge);
    writeFileSync(join(repo, judge), `${readFileSync(join(repo, judge), 'utf8')}\n// changed\n`);
    expect(git('status', '--porcelain', '--untracked-files=all').toString()).toBe('');
    const marked = spawnSync(process.execPath, args, { encoding: 'utf8', env });
    expect(marked.stderr).toContain('needs a checkout without uncommitted changes');
    git('update-index', '--no-assume-unchanged', judge);
    // Nor does it take the state of another repository for its own.
    const other = join(dir, 'other');
    mkdirSync(other);
    execFileSync('git', ['init', '-q', other], { env });
    const misled = { ...env, GIT_DIR: join(other, '.git'), GIT_WORK_TREE: other };
    const again = spawnSync(process.execPath, args, { encoding: 'utf8', env: misled });
    expect(again.stderr).toContain('needs a checkout without uncommitted changes');
    rmSync(repo, { recursive: true });
  });

  it('interrupted in a build, ends it and leaves no build of its own', async () => {
    // A UI build that makes something in the run's cargo folder, says its number and waits.
    const wait = `
      const fs = require('node:fs');
      const out = '../target/ui-parity/';
      fs.mkdirSync(out + fs.readdirSync(out)[0] + '/cargo');
      fs.writeFileSync('../target/pid', String(process.pid));
      setInterval(() => {}, 1000);`;
    const { repo, script } = checkout({
      'ui/package.json': JSON.stringify({ scripts: { build: 'node wait.cjs' } }),
      'ui/wait.cjs': wait,
    });
    const runner = spawn(process.execPath, [script, '--build'], { env, stdio: 'ignore' });
    const end = new Promise((done) => runner.on('exit', done));
    const pid = await vi.waitFor(() => {
      const text = readFileSync(join(repo, 'target', 'pid'), 'utf8');
      expect(text).not.toBe('');
      return Number(text);
    }, 20_000);
    runner.kill('SIGTERM');
    expect(await end).toBe(143);
    await vi.waitFor(() => {
      expect(ended(pid)).toBe(true);
    });
    const out = join(repo, 'target', 'ui-parity');
    expect(readdirSync(join(out, readdirSync(out)[0] ?? ''))).toEqual(['raw.log']);
    rmSync(repo, { recursive: true });
  }, 40_000);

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
