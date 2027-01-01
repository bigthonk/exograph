// Never print error messages, attachments or stack traces. They can hold the
// sign-in link of a server started by a journey, even when setup itself fails.
import { readFileSync } from 'node:fs';
import { basename } from 'node:path';

const report = new URL('../../target/ui-e2e/results.json', import.meta.url);
const status = Number(process.argv[2]);
/** @type {import('@playwright/test/reporter').JSONReport} */
let results;
try {
  results = JSON.parse(readFileSync(report, 'utf8'));
} catch {
  console.error('Playwright produced no readable report. Reproduce with ui/scripts/check-web.sh.');
  process.exit(status || 1);
}

/** @param {{file: string, line: number} | undefined} source */
function location(source) {
  return source?.file ? `${basename(source.file)}:${source.line}` : 'location unavailable';
}

// Only a fixed assertion name and finite numbers can cross from the private report.
// Never forward even the description of an annotation verbatim.
/** @param {string} description */
function atlasBudget(description) {
  let data;
  try {
    data = JSON.parse(description);
  } catch {
    return;
  }
  const names = [
    'minZoom',
    'maxZoom',
    'draws',
    'drawP95Ms',
    'events',
    'samples',
    'scriptMs',
    'scriptPerEventMs',
    'longMs',
  ];
  const { assertion, drawP95Ms, drawMaxMs, scriptPerEventMs, longMs } = data ?? {};
  if (
    !names.includes(assertion) ||
    ![drawP95Ms, drawMaxMs, scriptPerEventMs].every(Number.isFinite) ||
    !Array.isArray(longMs) ||
    !longMs.every(Number.isFinite)
  )
    return;
  console.error(
    `${assertion} drawP95Ms=${drawP95Ms} drawMaxMs=${drawMaxMs} scriptPerEventMs=${scriptPerEventMs} longMs=[${longMs.join(',')}]`,
  );
}

/** @param {import('@playwright/test/reporter').JSONReportSuite} suite */
function summarize(suite) {
  for (const spec of suite.specs) {
    if (!spec.ok) {
      console.error('Failed', location(spec));
      for (const test of spec.tests) {
        if (test.status !== 'unexpected') continue;
        for (const result of test.results) {
          const line = result.error?.location?.line;
          if (Number.isSafeInteger(line)) console.error('Assertion line', line);
        }
        if (spec.file === 'motion-a11y.e2e.ts') {
          for (const { type, description } of test.annotations) {
            if (
              type === 'font-overflow' &&
              description &&
              /^(div|main|aside|button|input|select|section|nav|ul|ol|form)\(\d{1,5}(x\d{1,5})?>\d{1,5}(x\d{1,5})?\)$/.test(
                description,
              )
            )
              console.error('Overflow', description);
          }
          const state = test.annotations.findLast((note) => note.type === 'font-check');
          const details = state?.description;
          if (
            details &&
            /^(16|20|24)px (390|1280)px (Briefing|Search|Inspector|Setup|Atlas|Status|Review|Activity|Palette|Map)$/.test(
              details,
            )
          )
            console.error('Font check', details);
        }
        if (spec.file !== 'atlas.e2e.ts') continue;
        for (const note of test.annotations) {
          if (note.type === 'atlas-budget' && note.description) atlasBudget(note.description);
        }
      }
    } else if (spec.tests.some((test) => test.status === 'skipped')) {
      console.error('Skipped', location(spec));
    }
  }
  suite.suites?.forEach(summarize);
}

const { stats, suites, errors } = results;
console.log(stats);
if (errors.length) console.error('Errors outside journeys:', errors.length);
suites.forEach(summarize);
for (const error of errors) console.error(location(error.location));
if (status || errors.length || stats.skipped || stats.unexpected || !stats.expected) {
  console.error('Playwright did not pass every journey. Reproduce with ui/scripts/check-web.sh.');
  process.exitCode = status || 1;
}
