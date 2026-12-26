// Scratch, never merged. Of a private Playwright report: which journeys did not pass and the start of why,
// with everything that could be a sign-in secret taken out.
import { readFileSync } from 'node:fs';
const clean = (t) => t.replace(/\x1b\[[0-9;]*m/g, '').replace(/token=\S+/g, 'token=...').replace(/Bearer \S+/g, 'Bearer ...').replace(/[A-Za-z0-9_-]{41,}/g, '<long>');
const report = JSON.parse(readFileSync(process.argv[2], 'utf8'));
const tally = {};
const walk = (suite) => {
  for (const spec of suite.specs ?? []) for (const test of spec.tests) {
    const key = `${test.projectName}: ${spec.title}`;
    (tally[key] ??= [0, 0])[test.status === 'expected' ? 0 : 1] += 1;
    if (test.status !== 'expected') {
      console.log(`${test.status.toUpperCase()} ${key} (${spec.file}:${spec.line})`);
      for (const r of test.results) for (const e of r.errors ?? []) console.log(clean(e.message ?? '').split('\n').slice(0, 14).map((l) => `    ${l.slice(0, 200)}`).join('\n') + `\n    at line ${e.location?.line}`);
    }
  }
  for (const s of suite.suites ?? []) walk(s);
};
report.suites.forEach(walk);
if (process.argv[3] === '--tally') for (const [k, [p, f]] of Object.entries(tally)) console.log(`${p} passed, ${f} not: ${k}`);
console.log(JSON.stringify(report.stats));
