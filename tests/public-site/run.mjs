// Runs the checks on one site. README.md says what they cover.
import { stat } from 'node:fs/promises';
import { launch } from './browser.mjs';
import { checkRedirects } from './links.mjs';
import { checkJourneys } from './journeys.mjs';
import { checkOtherSites, checkPages, checkSections, crawl } from './pages.mjs';
import { Report } from './report.mjs';
import { pagesIn, serve } from './serve.mjs';

/** The checks could not run, which says nothing about the site. */
export class Unable extends Error {}

const parts = ['crawl', 'redirects', 'sections', 'pages', 'journeys', 'others'];

/** Runs the checks on the site at `base`. Never writes to it. The tests leave out parts. */
export async function run({ base, online = false, extra, options = {}, only = parts }) {
  let tools;
  try {
    tools = await launch(base);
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
