// Turns the benchmark's results into RESULTS.md (issue 423).
//
//   node src/atlas/perf/write-report.mjs                    write RESULTS.md from results.json
//   node src/atlas/perf/write-report.mjs --check            fail if RESULTS.md is not what results.json gives
//   node src/atlas/perf/write-report.mjs --results <file>   read another results file
//   node src/atlas/perf/write-report.mjs --baseline <file>  also list what got slower than that older run
//   node src/atlas/perf/write-report.mjs --out <file>       write somewhere else

import { readFileSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';

import { format, resolveConfig } from 'prettier';

import { here, loadModules } from './harness.mjs';

const argv = process.argv.slice(2);
const option = (name, fallback) => {
  const at = argv.indexOf(name);
  return at >= 0 && argv[at + 1] !== undefined ? argv[at + 1] : fallback;
};
const read = (path) => JSON.parse(readFileSync(resolve(path), 'utf8'));

const results = read(option('--results', join(here, 'results.json')));
const baseline = option('--baseline', null);
const out = resolve(option('--out', join(here, 'RESULTS.md')));

const modules = await loadModules();
let text;
try {
  const { renderReport } = await modules.load('/src/atlas/perf/report.ts');
  text = renderReport(results, baseline === null ? undefined : read(baseline));
} finally {
  await modules.close();
}
// Formatted as `npm run lint` wants the report beside this script, with the
// repository's own options, wherever this copy is written.
const styled = join(here, 'RESULTS.md');
text = await format(text, {
  ...(await resolveConfig(styled)),
  parser: 'markdown',
  filepath: styled,
});

if (argv.includes('--check')) {
  if (readFileSync(out, 'utf8') !== text) {
    console.error(`${out} is not what the results give; run write-report.mjs again`);
    process.exit(1);
  }
} else {
  writeFileSync(out, text);
  console.error(`wrote ${out}`);
}
