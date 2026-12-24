// The command behind tests/public-site/check. README.md says what it covers.
import { stat } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { launch } from './browser.mjs';
import { checkRedirects } from './links.mjs';
import { checkJourneys } from './journeys.mjs';
import { checkOtherSites, checkPages, checkSections, crawl } from './pages.mjs';
import { Report } from './report.mjs';
import { pagesIn, serve } from './serve.mjs';

const usage = `Usage: tests/public-site/check --base-url URL [--no-external] [--allow-known]
       tests/public-site/check --local [FOLDER] [--allow-known]

  --base-url URL  check the site served at URL, such as https://exograph.ai/
  --local         serve FOLDER (default: site/) on this machine and check that, offline
  --no-external   do not read the links to other sites
  --allow-known   pass when the only failures are those in known-defects.json

Exit status: 0 passed, 1 a check failed, 2 the checks could not run.`;

/** The checks could not run, which says nothing about the site. */
class Unable extends Error {}

const parts = ['crawl', 'redirects', 'sections', 'pages', 'journeys', 'others'];

/** Runs the checks on the site at `base`. Never writes to it. The tests leave out parts. */
export async function run({ base, online = false, extra, options = {}, only = parts }) {
  let tools;
  try {
    tools = await launch();
  } catch (error) {
    throw new Unable(
      `Chromium did not start. In ui/, run npm ci, then npx playwright install ` +
        `chromium-headless-shell.\n${error.message}`,
    );
  }
  const site = { ...tools, base, online, options, report: new Report(base) };
  try {
    const { pages, others } = await crawl(site, extra);
    if (only.includes('redirects')) await checkRedirects(site);
    if (only.includes('sections')) await checkSections(site, pages);
    if (only.includes('pages')) await checkPages(site, pages);
    if (only.includes('journeys')) await checkJourneys(site);
    if (only.includes('others')) await checkOtherSites(site, others);
  } finally {
    await tools.browser.close();
  }
  return site.report;
}

/** Serves `folder` and runs the checks without reading any other site. */
export async function runLocal(folder, { only } = {}) {
  const found = await stat(folder).catch(() => undefined);
  if (!found?.isDirectory()) throw new Unable(`${folder} is not a folder.`);
  const extra = await pagesIn(folder);
  const server = await serve(folder);
  try {
    return await run({ base: server.base, online: false, extra, only });
  } finally {
    server.close();
  }
}

/** The address to check, ending in a slash, so that the pages' own addresses can follow it. */
export function baseOf(text) {
  const url = URL.canParse(text) ? new URL(text) : undefined;
  if (!url || !/^https?:$/.test(url.protocol)) throw new Unable(`${text} is not a web address.`);
  if (url.username || url.password || url.search || url.hash) {
    throw new Unable('Give the address without a sign-in, a query or a section.');
  }
  const onThisMachine = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  if (url.protocol === 'http:' && !onThisMachine) throw new Unable('Give the https address.');
  return url.href.replace(/\/*$/, '/');
}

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

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error instanceof Unable ? error.message : error);
    process.exitCode = 2;
  });
}
