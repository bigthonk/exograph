// The command behind tests/public-site/check. Its options and exit status are the interface.
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { baseOf, run, runLocal, Unable } from './run.mjs';

const usage = `Usage: tests/public-site/check --base-url URL [--no-external] [--allow-known]
       tests/public-site/check --local [FOLDER] [--allow-known]

  --base-url URL  check the site served at URL, such as https://exograph.ai/
  --local         serve FOLDER (default: site/) on this machine and check that, offline
  --no-external   do not read the links to other sites
  --allow-known   pass when the only failures are those in known-defects.json

Exit status: 0 passed, 1 a check failed, 2 the checks could not run.`;

async function main() {
  const flag = { type: 'boolean', default: false };
  let parsed;
  try {
    parsed = parseArgs({
      allowPositionals: true,
      options: {
        'base-url': { type: 'string' },
        local: flag,
        'no-external': flag,
        'allow-known': flag,
        help: flag,
      },
    });
  } catch (error) {
    throw new Unable(`${error.message}\n${usage}`);
  }
  const { values, positionals } = parsed;
  if (values.help) return console.log(usage);
  const url = values['base-url'];
  if ((url === undefined) !== values.local || positionals.length > (values.local ? 1 : 0)) {
    throw new Unable(usage);
  }
  const folder = positionals[0] ?? fileURLToPath(new URL('../../site', import.meta.url));
  const report = values.local
    ? await runLocal(folder)
    : await run({ base: baseOf(url), online: !values['no-external'] });
  const { text, code } = report.finish({ allowKnown: values['allow-known'] });
  console.log(text);
  process.exitCode = code;
}

main().catch((error) => {
  console.error(error instanceof Unable ? error.message : error);
  process.exitCode = 2;
});
