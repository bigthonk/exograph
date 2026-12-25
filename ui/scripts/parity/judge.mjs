// What a parity run means: the evidence in the binary's own bytes (the commit and the
// platform it was built for), and the verdict on each journey of ui/e2e/parity.json.
// No processes and no files here; ../parity.mjs runs them, judge.test.mjs checks this.
//
// A report is committed, so it holds no text of a program or a browser: only text of the
// matrix and of this file, counts, commits, and versions of a fixed form.

/** The two ways a person reaches the UI, as Playwright's projects name them. */
export const MODES = ['local', 'hosted'];

/** The test file in tests/ whose tests run the binary as a process. */
export const ACCEPTANCE = 'ui_acceptance';

/** Why a check did not pass. A report says the code; docs/ui/PARITY.md explains each. */
export const REASONS = /** @type {const} */ ([
  'failed',
  'timed-out',
  'no-result',
  'odd-exit',
  'not-started',
  'other-program',
  'not-in-suite',
  'list-unreadable',
]);

/** What can be wrong with a run besides its checks. */
export const PROBLEMS = {
  'dirty-checkout': 'the checkout has uncommitted changes, or changed during the run',
  'unknown-target': 'the target is not in ui/e2e/parity.json',
  'unknown-mode': 'a journey in ui/e2e/parity.json has a mode that does not exist',
  'listed-twice': 'ui/e2e/parity.json lists a check twice',
  'bad-omission': 'an omission covers neither a suite nor checks that ui/e2e/parity.json lists',
  'omission-over': 'an omission is over, remove it',
  'list-unreadable': 'the suite does not say which tests it holds',
  'not-in-matrix': 'tests of the suite that ui/e2e/parity.json lacks',
  'not-in-suite': 'ui/e2e/parity.json names a test the suite does not hold',
  'setup-failed':
    'the check before the journeys of this mode did not pass: of the browser, the build of the UI and what the binary serves (raw.log says which)',
  'no-report': 'the browser journeys left no report',
  'browser-error': 'errors of Playwright outside a journey',
  'browser-exit': 'Playwright ended in a way no journey explains',
};

/**
 * @typedef {{ file: string, title: string, areas: string[], mode?: string }} Journey
 * @typedef {{ targets: string[], journeys: 'browser' | 'process' | string[], why: string, issues: number[] }} Omission
 * @typedef {{
 *   targets: string[],
 *   areas: string[],
 *   journeys: Journey[],
 *   scenarios: Array<{ test: string, name: string, areas: string[] }>,
 *   missing: Array<{ area: string, what: string, checked_by: string }>,
 *   omissions: Omission[],
 * }} Matrix
 * @typedef {(typeof REASONS)[number]} Reason
 * @typedef {{ status: 'passed' } | { status: 'failed' | 'not run', reason: Reason }} Outcome
 * @typedef {{ code: keyof typeof PROBLEMS, of?: string | number }} Problem `of` is a suite, a
 *   mode, a count, or text of the matrix: never what a program or a browser said
 * @typedef {Outcome & { name: string, how: string, areas: string[], omission?: Omission }} Item
 * @typedef {{ items: Item[], failed: Item[], omitted: Item[], problems: Problem[] }} Verdict
 * @typedef {{ status: number | null, stdout: string | null, error?: Error & { code?: string } }} Done what `spawnSync` returns;
 *   no `stdout` for a program that could not be started
 * @typedef {{
 *   original: boolean, triple: string, revision: string, head: string, clean: boolean,
 *   acceptOmissions: boolean, version: string, node: string,
 *   scenarioList: Done | null,
 *   scenarioRuns: Map<string, { done: Done, starts: string[] }>,
 *   browserList: Done | null,
 *   browser: { status: number | null, report: string | null } | null,
 * }} Raw what a run saw, as it saw it
 */

/**
 * The environment for Playwright here: without the caller's own settings of it, which can
 * send its reports elsewhere, open them or start its debugger, but for where the browsers are.
 * @param {NodeJS.ProcessEnv} env @returns {NodeJS.ProcessEnv}
 */
export function playwrightEnv(env) {
  const own = Object.entries(env).filter(
    ([name]) =>
      !/^(PLAYWRIGHT_|PW|SELENIUM_REMOTE_)/.test(name) ||
      ['PWD', 'PLAYWRIGHT_BROWSERS_PATH'].includes(name),
  );
  // The budget of the design spec, whatever the caller's shell loosened it to. It is part
  // of a title too.
  return Object.fromEntries(own.filter(([name]) => name !== 'E2E_FRAME_P95_MS'));
}

/** The key of a journey: what an omission names and a result is matched by. */
export const journeyKey = (/** @type {string} */ file, /** @type {string} */ title) =>
  `ui/e2e/${file}: ${title}`;
export const scenarioKey = (/** @type {string} */ test, /** @type {string} */ name) =>
  `tests/${test}.rs: ${name}`;

/**
 * The commits a binary says it was built from: normally one, none without the crate's
 * feature `revision`.
 * @param {Buffer} bytes
 */
export function revisionsOf(bytes) {
  const found = bytes.toString('latin1').matchAll(/exograph-revision=([^;\0]{1,80});/g);
  return [...new Set([...found].map((m) => m[1] ?? ''))];
}

/**
 * The platform a binary was built for, as a Rust target triple, from its header; null
 * for a file that is no 64-bit ELF or Mach-O program, or does not say which libc it has.
 * @param {Buffer} bytes
 */
export function tripleOf(bytes) {
  if (bytes.length < 64) return null;
  if (bytes.readUInt32BE(0) === 0x7f454c46 && bytes[4] === 2 && bytes[5] === 1) {
    const arch = { 62: 'x86_64', 183: 'aarch64' }[bytes.readUInt16LE(18)];
    if (!arch) return null;
    // A program that asks for a loader names its libc by it. A static one, as the released
    // musl builds are, does not: its build writes it, with the crate's feature `revision`.
    let libc = '';
    const at = Number(bytes.readBigUInt64LE(32));
    for (let i = 0; i < bytes.readUInt16LE(56); i++) {
      const header = at + i * bytes.readUInt16LE(54);
      if (header + 56 > bytes.length || bytes.readUInt32LE(header) !== 3) continue;
      const from = Number(bytes.readBigUInt64LE(header + 8));
      const loader = bytes.toString(
        'latin1',
        from,
        from + Number(bytes.readBigUInt64LE(header + 32)),
      );
      libc = /\/ld-linux-/.test(loader) ? 'gnu' : /\/ld-musl-/.test(loader) ? 'musl' : '';
      if (libc === '') return null;
    }
    if (libc === '') {
      const said = bytes.toString('latin1').matchAll(/exograph-libc=(gnu|musl);/g);
      const names = new Set([...said].map((m) => m[1] ?? ''));
      if (names.size !== 1) return null;
      [libc = ''] = names;
    }
    return `${arch}-unknown-linux-${libc}`;
  }
  if (bytes.readUInt32LE(0) === 0xfeedfacf) {
    const arch = { 0x01000007: 'x86_64', 0x0100000c: 'aarch64' }[bytes.readUInt32LE(4)];
    return arch ? `${arch}-apple-darwin` : null;
  }
  return null;
}

/** A list of tests, or null for one that names a test twice. @param {string[]} names */
const unique = (names) => (new Set(names).size === names.length ? names : null);

/**
 * The tests a test program says it holds (`--list`), or null when it does not say: every
 * line has to be a test's or the count of them that ends the list.
 * @param {Done | null} done
 */
export function listedTests(done) {
  if (!done || done.status !== 0 || done.stdout === null) return null;
  const lines = done.stdout.split('\n').filter((l) => l !== '');
  const count = /^(\d+) tests?, 0 benchmarks$/.exec(lines.pop() ?? '')?.[1];
  const names = lines.map((l) => /^(\S+): test$/.exec(l)?.[1] ?? '');
  return count === String(names.length) && !names.includes('') ? unique(names) : null;
}

/**
 * Every test of a Playwright JSON report, with the titles that lead to it.
 * @param {any} report
 * @returns {Array<{ project: string, key: string, test: any }>}
 */
function testsOf(report) {
  /** @type {(suite: any, titles: string[]) => Array<{ project: string, key: string, test: any }>} */
  const walk = (suite, titles) => [
    ...(suite.specs ?? []).flatMap((/** @type {any} */ spec) =>
      spec.tests.map((/** @type {any} */ test) => ({
        project: String(test.projectName),
        key: journeyKey(spec.file, [...titles, spec.title].join(' › ')),
        test,
      })),
    ),
    ...(suite.suites ?? []).flatMap((/** @type {any} */ s) => walk(s, [...titles, s.title])),
  ];
  // The outermost suites are the files.
  return (report.suites ?? []).flatMap((/** @type {any} */ file) => walk(file, []));
}

/** `setup <mode>` starts the UI in that mode before its journeys (mode.setup.ts). */
const isSetup = (/** @type {string} */ project) => project.startsWith('setup ');

/**
 * The journeys Playwright says it holds (`--list --reporter=json`), each as
 * `<mode> <key>`, or null when it does not say.
 * @param {Done | null} done
 */
export function listedJourneys(done) {
  if (!done || done.status !== 0 || done.stdout === null) return null;
  try {
    const report = JSON.parse(done.stdout);
    if (report.errors.length > 0) return null;
    const tests = testsOf(report).filter((t) => !isSetup(t.project));
    return unique(tests.map((t) => `${t.project} ${t.key}`));
  } catch {
    return null;
  }
}

/**
 * How a test of a Playwright report ended.
 * @param {any} test @returns {Outcome}
 */
function journeyOutcome(test) {
  const result = test.results.at(-1);
  if (result === undefined || result.status === 'skipped') {
    return { status: 'not run', reason: 'no-result' };
  }
  // `expected` alone is no pass: a test marked to fail is `expected` when it fails.
  if (test.status === 'expected' && result.status === 'passed') return { status: 'passed' };
  return { status: 'failed', reason: result.status === 'timedOut' ? 'timed-out' : 'failed' };
}

/**
 * The outcome of every journey, by `<mode> <key>`, and what went wrong outside one.
 * @param {{ status: number | null, report: string | null }} browser
 */
export function readBrowser(browser) {
  /** @type {Map<string, Outcome>} */
  const outcomes = new Map();
  /** @type {Problem[]} */
  const problems = [];
  let version = '';
  try {
    const report = JSON.parse(browser.report ?? '');
    version = String(report.config.version);
    const setups = new Set();
    for (const { project, key, test } of testsOf(report)) {
      const outcome = journeyOutcome(test);
      if (!isSetup(project)) outcomes.set(`${project} ${key}`, outcome);
      else if (outcome.status === 'passed') setups.add(project);
    }
    for (const mode of MODES) {
      if (!setups.has(`setup ${mode}`)) problems.push({ code: 'setup-failed', of: mode });
    }
    const errors = report.errors?.length ?? 0;
    if (errors > 0) problems.push({ code: 'browser-error', of: errors });
  } catch {
    problems.push({ code: 'no-report' });
  }
  // Status 1 is Playwright's word for a test that failed.
  const failed = [...outcomes.values()].some((o) => o.status === 'failed');
  const explained = browser.status === 1 && (failed || problems.length > 0);
  if (browser.status !== 0 && !explained) problems.push({ code: 'browser-exit' });
  return { outcomes, problems, version };
}

/**
 * The outcome of one test that a test program ran by itself (`--exact`), by the programs
 * the test started: `given`, the binary under test, or `other`, the one cargo built. A
 * test that started another, or passed with none, says nothing about the binary under
 * test. One that failed before it started any is a failure, and so is one whose program
 * did not end as its result says.
 * @param {string} name @param {Done} done @param {string[]} starts
 * @returns {Outcome}
 */
export function scenarioOutcome(name, done, starts) {
  if (done.error?.code === 'ETIMEDOUT') return { status: 'failed', reason: 'timed-out' };
  if (done.stdout === null) return { status: 'failed', reason: 'not-started' };
  const said = `test ${name} ... `;
  const line = done.stdout.split('\n').find((l) => l.startsWith(said));
  if (line === undefined) return { status: 'failed', reason: 'no-result' };
  const result = line.slice(said.length);
  // How libtest ends after each result. Any other end is one that no started program explains.
  const end = result === 'ok' ? 0 : result === 'FAILED' ? 101 : undefined;
  if (done.status !== end) return { status: 'failed', reason: 'odd-exit' };
  const passed = result === 'ok';
  if (starts.includes('other') || (passed && !starts.includes('given'))) {
    return { status: 'not run', reason: 'other-program' };
  }
  return passed ? { status: 'passed' } : { status: 'failed', reason: 'failed' };
}

/**
 * Holds what the suites hold, and how it ended, against the matrix. A check of the matrix
 * that did not pass is a failure, unless an omission recorded for the target covers it. A
 * suite whose list cannot be read fails whole. A list that differs from the matrix, and an
 * omission whose checks all pass, are problems: the matrix is wrong.
 * @param {Matrix} matrix @param {string} target
 * @param {{ process: string[] | null, browser: string[] | null }} lists the checks of each
 *   suite, as `<how> <key>`
 * @param {Map<string, Outcome>} outcomes @param {Problem[]} [others]
 * @returns {Verdict}
 */
export function judge(matrix, target, lists, outcomes, others = []) {
  const problems = [...others];
  if (!matrix.targets.includes(target)) problems.push({ code: 'unknown-target' });
  const all = new Set([
    ...matrix.journeys.map((j) => journeyKey(j.file, j.title)),
    ...matrix.scenarios.map((s) => scenarioKey(s.test, s.name)),
  ]);
  // One that is not right as a whole covers nothing.
  const right = matrix.omissions.filter(({ journeys }) =>
    Array.isArray(journeys)
      ? journeys.length > 0 && journeys.every((name) => all.has(name))
      : ['browser', 'process'].includes(journeys),
  );
  const omissions = right.filter((o) => o.targets.includes(target));
  /** @param {Omission} o @param {{ how: string, name: string }} item */
  const names = (o, { how, name }) =>
    Array.isArray(o.journeys)
      ? o.journeys.includes(name)
      : o.journeys === (how === 'process' ? 'process' : 'browser');

  /** @type {Item[]} */
  const items = [];
  /** @type {(how: string, name: string, areas: string[]) => void} */
  const add = (how, name, areas) => {
    if (items.some((i) => i.how === how && i.name === name)) {
      problems.push({ code: 'listed-twice', of: `${how} ${name}` });
      return;
    }
    const list = how === 'process' ? lists.process : lists.browser;
    /** @type {Outcome} */
    let outcome = outcomes.get(`${how} ${name}`) ?? { status: 'not run', reason: 'no-result' };
    if (list === null) outcome = { status: 'failed', reason: 'list-unreadable' };
    else if (!list.includes(`${how} ${name}`)) {
      outcome = { status: 'failed', reason: 'not-in-suite' };
      problems.push({ code: 'not-in-suite', of: `${how} ${name}` });
    }
    // An omission is of the target. It never excuses a list that is wrong, nor does a
    // blanket one excuse a check that ran and failed.
    const wrong =
      outcome.status === 'failed' &&
      (outcome.reason === 'list-unreadable' || outcome.reason === 'not-in-suite');
    const omission = omissions.find(
      (o) =>
        !wrong &&
        names(o, { how, name }) &&
        (Array.isArray(o.journeys) || outcome.status === 'not run'),
    );
    items.push({ ...outcome, name, how, areas, ...(omission && { omission }) });
  };
  for (const j of matrix.journeys) {
    const name = journeyKey(j.file, j.title);
    const modes = j.mode === undefined ? MODES : MODES.filter((m) => m === j.mode);
    if (modes.length === 0) problems.push({ code: 'unknown-mode', of: name });
    for (const mode of modes) add(mode, name, j.areas);
  }
  for (const s of matrix.scenarios) add('process', scenarioKey(s.test, s.name), s.areas);

  const known = new Set(items.map((i) => `${i.how} ${i.name}`));
  for (const suite of /** @type {const} */ (['browser', 'process'])) {
    const list = lists[suite];
    if (list === null) problems.push({ code: 'list-unreadable', of: suite });
    // What ran counts beside what the suite said it holds: a run can hold more.
    const ran = [...outcomes.keys()].filter(
      (k) => k.startsWith('process ') === (suite === 'process'),
    );
    const more = [...new Set([...(list ?? []), ...ran])].filter((k) => !known.has(k)).length;
    if (more > 0) problems.push({ code: 'not-in-matrix', of: `${suite}, ${more}` });
  }
  for (const omission of matrix.omissions) {
    if (!right.includes(omission)) problems.push({ code: 'bad-omission', of: omission.why });
  }
  for (const omission of omissions) {
    if (items.filter((i) => names(omission, i)).every((i) => i.status === 'passed')) {
      problems.push({ code: 'omission-over', of: omission.why });
    }
  }
  const missed = items.filter((i) => i.status !== 'passed');
  return {
    items,
    failed: missed.filter((i) => !i.omission),
    omitted: missed.filter((i) => i.omission),
    problems,
  };
}

/**
 * Whether a release may go out on this verdict. Omissions stop it too, unless whoever
 * runs the check accepts them.
 * @param {Verdict} verdict @param {boolean} acceptOmissions
 */
export function passes(verdict, acceptOmissions) {
  return (
    verdict.items.some((i) => i.status === 'passed') &&
    verdict.failed.length === 0 &&
    verdict.problems.length === 0 &&
    (acceptOmissions || verdict.omitted.length === 0)
  );
}

/**
 * The first group of `form` in what a program said, which has to be all it said.
 * @param {string} text @param {RegExp} form
 */
const only = (text, form) => form.exec(text.trim())?.[1] ?? 'unrecognised';

/**
 * The verdict on a run, and its report: everything from what the run saw to what may be
 * committed goes through here.
 * @param {Matrix} matrix @param {Raw} raw
 */
export function assess(matrix, raw) {
  const tests = listedTests(raw.scenarioList);
  const lists = {
    process: tests && tests.map((name) => `process ${scenarioKey(ACCEPTANCE, name)}`),
    browser: listedJourneys(raw.browserList),
  };
  const browser = raw.browser && readBrowser(raw.browser);
  /** @type {Map<string, Outcome>} */
  const outcomes = new Map(browser?.outcomes);
  for (const [name, { done, starts }] of raw.scenarioRuns) {
    outcomes.set(`process ${scenarioKey(ACCEPTANCE, name)}`, scenarioOutcome(name, done, starts));
  }
  const target = `${raw.original ? 'original' : 'rewrite'}-${raw.triple}`;
  const verdict = judge(matrix, target, lists, outcomes, [
    ...(raw.clean ? [] : [/** @type {const} */ ({ code: 'dirty-checkout' })]),
    ...(browser?.problems ?? []),
  ]);
  const ok = passes(verdict, raw.acceptOmissions);
  const commit = /^([0-9a-f]{40})$/;
  const run = {
    target,
    original: raw.original,
    accept_omissions: raw.acceptOmissions,
    revision: only(raw.revision, commit),
    harness: only(raw.head, commit),
    exograph: only(raw.version, /^exograph (\d{1,4}\.\d{1,4}\.\d{1,4}(?:-rc\.\d{1,4})?)$/),
    node: only(raw.node, /^v(\d{1,4}\.\d{1,4}\.\d{1,4})$/),
    playwright: only(browser?.version ?? '', /^(\d{1,4}\.\d{1,4}\.\d{1,4})$/),
  };
  return { ok, run, verdict, markdown: markdown(matrix, run, verdict, ok) };
}

/**
 * @typedef {{
 *   target: string, original: boolean, accept_omissions: boolean, revision: string,
 *   harness: string, exograph: string, node: string, playwright: string,
 * }} Run
 */

/**
 * The report of a run, in Markdown.
 * @param {Matrix} matrix @param {Run} run @param {Verdict} verdict @param {boolean} ok
 */
function markdown(matrix, run, verdict, ok) {
  const count = (/** @type {Item[]} */ list) =>
    list.length === 0
      ? '—'
      : `${list.filter((i) => i.status === 'passed').length} of ${list.length}`;
  const rows = matrix.areas.map((area) => {
    const of = verdict.items.filter((i) => i.areas.includes(area));
    const by = [...MODES, 'process'].map((how) => count(of.filter((i) => i.how === how)));
    return `| ${area} | ${by.join(' | ')} |`;
  });
  // A journey that ended the same way in both modes takes one line.
  const lines = (/** @type {Item[]} */ list) => {
    /** @type {Map<string, string[]>} */
    const hows = new Map();
    for (const i of list) {
      const text = i.status === 'passed' ? i.name : `${i.name} (${i.status}: \`${i.reason}\`)`;
      hows.set(text, [...(hows.get(text) ?? []), i.how]);
    }
    return [...hows].map(([text, how]) => `- **${how.join(', ')}** ${text}`);
  };
  const options = [
    run.original ? '--original' : '--binary <path>',
    ...(run.revision === run.harness ? [] : [`--revision ${run.revision}`]),
    ...(run.accept_omissions ? ['--accept-omissions'] : []),
  ].join(' ');
  const out = [
    `# UI parity: ${run.target}`,
    '',
    `**${ok ? 'Passed' : 'Not passed'}.** ${count(verdict.items)} checks passed, ${verdict.failed.length} failed, ${verdict.omitted.length} omitted. Written by \`ui/scripts/parity.mjs\` (docs/ui/PARITY.md, which explains the codes).`,
    '',
    '| | |',
    '|---|---|',
    `| Command | \`npm run parity -- ${options}\` |`,
    `| Revision | \`${run.revision}\` (${run.original ? 'built from it by this run' : 'read from the binary'}) |`,
    `| Journeys from | \`${run.harness}\` |`,
    `| Versions | exograph ${run.exograph}, Node ${run.node}, Playwright ${run.playwright} |`,
    '',
    '| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |',
    '|---|---|---|---|',
    ...rows,
    '',
    'A check can count in several areas.',
  ];
  if (verdict.problems.length) {
    const said = verdict.problems.map(
      ({ code, of }) => `- ${PROBLEMS[code]}${of === undefined ? '' : `: ${of}`}`,
    );
    out.push('', '## Problems', '', ...said);
  }
  if (verdict.failed.length) out.push('', '## Failed', '', ...lines(verdict.failed));
  for (const omission of new Set(verdict.omitted.map((i) => i.omission))) {
    if (!omission) continue;
    const of = verdict.omitted.filter((i) => i.omission === omission);
    out.push(
      '',
      `## Omitted: ${omission.why}`,
      '',
      `Tracked in ${omission.issues.map((n) => `#${n}`).join(', ')}. ${of.length} checks:`,
      '',
      ...lines(of),
    );
  }
  out.push('', '## Journeys nobody has written', '');
  out.push(...matrix.missing.map((m) => `- **${m.area}**: ${m.what} Checked by ${m.checked_by}.`));
  return `${out.join('\n')}\n`;
}
