// What a parity run means: the evidence in the binary's own bytes (the commit and the
// platform it was built for), and the verdict on each journey of ui/e2e/parity.json.
// No processes and no files here; ../parity.mjs runs them, judge.test.mjs checks this.

/** The two ways a person reaches the UI, as Playwright's projects name them. */
export const MODES = ['local', 'hosted'];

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
 * @typedef {{ status: 'passed' | 'failed' | 'not run', reason?: string }} Outcome
 * @typedef {Outcome & { key: string, name: string, how: string, areas: string[], omission?: Omission }} Item
 * @typedef {{ items: Item[], failed: Item[], omitted: Item[], problems: string[] }} Verdict
 */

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

/**
 * The outcome of every journey of a Playwright JSON report, by mode and key, and what
 * went wrong outside a journey (the setup, a worker).
 * @param {any} report
 */
export function readPlaywright(report) {
  /** @type {Map<string, Outcome>} */
  const outcomes = new Map();
  /** @type {string[]} */
  const errors = [];
  const setups = new Set();
  /** @param {any} suite @param {string[]} titles */
  const walk = (suite, titles) => {
    for (const spec of suite.specs ?? []) {
      const key = journeyKey(spec.file, [...titles, spec.title].join(' › '));
      for (const test of spec.tests) {
        const result = test.results.at(-1);
        // `expected` alone is no pass: a test marked to fail is `expected` when it fails.
        const passed = test.status === 'expected' && result?.status === 'passed';
        const ran = result !== undefined && result.status !== 'skipped';
        const why = result?.error?.message ?? test.annotations?.at(-1)?.description;
        // `setup <mode>` starts the UI in that mode before its journeys (mode.setup.ts).
        if (test.projectName.startsWith('setup ')) {
          setups.add(test.projectName);
          if (!passed) errors.push(`${test.projectName}: ${why ?? 'did not run'}`);
          continue;
        }
        outcomes.set(`${test.projectName} ${key}`, {
          status: passed ? 'passed' : ran ? 'failed' : 'not run',
          ...(passed || !why ? {} : { reason: String(why) }),
        });
      }
    }
    for (const inner of suite.suites ?? []) walk(inner, [...titles, inner.title]);
  };
  // The outermost suites are the files.
  for (const file of report.suites ?? []) walk(file, []);
  for (const mode of MODES) {
    if (!setups.has(`setup ${mode}`)) errors.push(`setup ${mode}: did not run`);
  }
  for (const e of report.errors ?? []) errors.push(String(e.message ?? e.value));
  return { outcomes, errors };
}

/**
 * The outcome of one test that a test program ran by itself (`--exact`), by the programs
 * the test started: `given`, the binary under test, or `other`, the one cargo built. A
 * test that started another, or passed with none, says nothing about the binary under
 * test. One that failed before it started any is a failure, and so is one whose program
 * did not end as its result says.
 * @param {string} name
 * @param {{ status: number | null, stdout: string | null }} done `stdout` is null when the
 *   program could not be started
 * @param {string[]} starts
 * @returns {Outcome}
 */
export function scenarioOutcome(name, done, starts) {
  const result = (done.stdout ?? '')
    .split('\n')
    .find((l) => l.startsWith(`test ${name} ... `))
    ?.slice(`test ${name} ... `.length);
  if (result === undefined) {
    return { status: 'failed', reason: `the test did not run (status ${done.status})` };
  }
  // How libtest ends after each result. Any other end is one that no started program explains.
  const end = result === 'ok' ? 0 : result === 'FAILED' ? 101 : undefined;
  if (done.status !== end) {
    return { status: 'failed', reason: `it ended with status ${done.status} after "${result}"` };
  }
  const passed = result === 'ok';
  if (starts.includes('other') || (passed && !starts.includes('given'))) {
    const reason = 'it does not run only the binary in EXOGRAPH_UI_TEST_BIN';
    return { status: 'not run', reason };
  }
  return { status: passed ? 'passed' : 'failed' };
}

/**
 * The tests a test program says it holds (`--list`), or null when it does not say.
 * @param {{ status: number | null, stdout: string | null }} done
 */
export function listedTests(done) {
  if (done.status !== 0 || done.stdout === null) return null;
  return Array.from(done.stdout.matchAll(/^(.+): test$/gm), (m) => m[1] ?? '');
}

/**
 * What is wrong with how Playwright ended, if no journey that failed and no error it
 * reported explains it.
 * @param {{ status: number | null, signal: string | null }} end
 * @param {Item[]} items @param {string[]} errors
 */
export function playwrightEnd(end, items, errors) {
  if (end.status === 0) return [];
  const failed = items.some((i) => i.how !== 'process' && i.status === 'failed');
  if (end.status === 1 && (failed || errors.length > 0)) return [];
  return [
    `Playwright ended with ${end.signal ?? `status ${end.status}`}, not explained by a journey`,
  ];
}

/** Whether a path is one the UI's server answers. */
const isUi = (/** @type {string} */ path) =>
  /^\/(api|assets|mcp|atlas|search|inspect|activity|review|status)\b/.test(path);

/**
 * The first line of a message, and the next if it ends in a colon, as a report may hold
 * it: without colours and without the credentials, hosts and file paths it recognises.
 * A message is free text, so this is no guarantee (docs/ui/PARITY.md). Paths of the UI's
 * own server stay.
 * @param {string} text
 */
export function clean(text) {
  const lines = text
    // eslint-disable-next-line no-control-regex -- Playwright colours its messages.
    .replace(/\u001b\[[0-9;]*m/g, '')
    .split('\n')
    .map((l) => l.trim())
    .filter((l) => l !== '');
  // A line that ends in a colon says what comes next.
  const line = lines.slice(0, lines[0]?.endsWith(':') ? 2 : 1).join(' ');
  const out = line
    // Nothing after a credential's label stays: what follows can take any form.
    .replace(/(\b(?:bearer|basic)\b\s*|token["']?\s*[=:]\s*).+/is, '$1<redacted>')
    .replace(/\b(ENOTFOUND|EAI_AGAIN)\s+\S+/g, '$1 <host>')
    // An IPv6 address: `::` somewhere, or all eight groups.
    .replace(
      /\[?(?<![\w:])(?=[\da-f:]*::|(?:[\da-f]{1,4}:){7})[\da-f:]{2,}[\da-f.]*(%\w+)?(?![\w:])\]?/gi,
      '<host>',
    )
    .replace(/\b(?!127\.0\.0\.1\b)\d{1,3}(\.\d{1,3}){3}\b/g, '<host>')
    .replace(/\bexg(ui)?_\w+/g, '<redacted>')
    // A path in quotes may hold spaces; any other ends at one. Only a loopback URL stays.
    .replace(/(["'`])(?:file:\/\/)?[/~](?!\w+\1)[^"'`]*\1/g, (all) =>
      isUi(all.slice(1)) ? all : '<path>',
    )
    .replace(/(\w+:\/\/[^\s"'`]+)|(?<![\w<>.-]|<\/)(-\w+)?[/~][^\s"'`,;)]+/g, (all, url, flag) => {
      if (url) return /^http:\/\/127\.0\.0\.1[:/]/.test(url) ? all : '<url>';
      return isUi(all) ? all : `${flag ?? ''}<path>`;
    });
  return out.length > 300 ? `${out.slice(0, 300)}…` : out;
}

/**
 * Holds the outcomes against the matrix. A journey of the matrix that did not pass is a
 * failure, unless an omission recorded for the target covers it. A result the matrix does
 * not list, and an omission whose journeys all pass, are problems: the matrix is wrong.
 * @param {Matrix} matrix @param {string} target
 * @param {Map<string, Outcome>} outcomes @param {string[]} problems
 * @returns {Verdict}
 */
export function judge(matrix, target, outcomes, problems) {
  problems = [...problems];
  if (!matrix.targets.includes(target)) {
    problems.push(`${target} is not a target of ui/e2e/parity.json`);
  }
  const omissions = matrix.omissions.filter((o) => o.targets.includes(target));
  /** @type {Item[]} */
  const items = [];
  const add = (
    /** @type {string} */ how,
    /** @type {string} */ key,
    /** @type {string[]} */ areas,
  ) => {
    const outcome = outcomes.get(`${how} ${key}`) ?? { status: 'not run' };
    const omission = omissions.find((o) =>
      typeof o.journeys === 'string'
        ? // Excuses what could not run, never a journey that ran and failed.
          outcome.status === 'not run' && (o.journeys === 'process') === (how === 'process')
        : o.journeys.includes(key),
    );
    items.push({
      ...outcome,
      key: `${how} ${key}`,
      name: key,
      how,
      areas,
      ...(omission && { omission }),
    });
  };
  for (const j of matrix.journeys) {
    const key = journeyKey(j.file, j.title);
    const modes = j.mode === undefined ? MODES : MODES.filter((m) => m === j.mode);
    if (modes.length === 0) problems.push(`its mode is not ${MODES.join(' or ')}: ${key}`);
    for (const mode of modes) add(mode, key, j.areas);
  }
  for (const s of matrix.scenarios) add('process', scenarioKey(s.test, s.name), s.areas);

  const listed = new Set(items.map((i) => i.key));
  for (const key of outcomes.keys()) {
    if (!listed.has(key)) problems.push(`not in ui/e2e/parity.json: ${clean(key)}`);
  }
  for (const omission of omissions) {
    const covered = items.filter((i) => i.omission === omission);
    if (covered.every((i) => i.status === 'passed')) {
      problems.push(`an omission recorded for ${target} is over, remove it: ${omission.why}`);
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
 * @typedef {{
 *   target: string, when: string, file: string, bytes: number, sha256: string,
 *   version: string, revision: string, evidence: string, harness: string, host: string,
 *   tools: string, command: string,
 * }} Run
 */

/**
 * The report of a run, in Markdown.
 * @param {Matrix} matrix @param {Run} run @param {Verdict} verdict @param {boolean} ok
 */
export function markdown(matrix, run, verdict, ok) {
  const count = (/** @type {Item[]} */ list) =>
    list.length === 0
      ? '—'
      : `${list.filter((i) => i.status === 'passed').length} of ${list.length}`;
  const cell = (/** @type {string} */ text) => text.replaceAll('|', '\\|').replaceAll('\n', ' ');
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
      const text = `${i.name} (${i.status})${i.reason ? `: ${i.reason}` : ''}`;
      hows.set(text, [...(hows.get(text) ?? []), i.how]);
    }
    return [...hows].map(([text, how]) => `- **${how.join(', ')}** ${text}`);
  };
  const out = [
    `# UI parity: ${run.target}`,
    '',
    `**${ok ? 'Passed' : 'Not passed'}.** ${count(verdict.items)} checks passed, ${verdict.failed.length} failed, ${verdict.omitted.length} omitted. Written by \`ui/scripts/parity.mjs\` (docs/ui/PARITY.md).`,
    '',
    '| | |',
    '|---|---|',
    `| When | ${run.when} |`,
    `| Command | \`${cell(run.command)}\` |`,
    `| Binary | ${cell(run.file)}, ${run.bytes} bytes, SHA-256 \`${run.sha256}\` |`,
    `| Says it is | ${cell(run.version)} |`,
    `| Revision | \`${run.revision}\` (${run.evidence}) |`,
    `| Journeys from | ${run.harness} |`,
    `| Machine | ${run.host}; ${run.tools} |`,
    '',
    '| Area | Local (`exograph ui`) | Hosted (`serve --http --ui`) | Process scenarios |',
    '|---|---|---|---|',
    ...rows,
    '',
    'A check can count in several areas.',
  ];
  if (verdict.problems.length) {
    out.push('', '## Problems', '', ...verdict.problems.map((p) => `- ${p}`));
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
