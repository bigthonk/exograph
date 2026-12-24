// A visitor's browser. It may only read the site under test: a request that would write,
// or that goes to any other host (a server on this machine too), is stopped and reported.
import { createRequire } from 'node:module';

const phone = { viewport: { width: 390, height: 844 }, isMobile: true, deviceScaleFactor: 2 };
const desktop = { viewport: { width: 1280, height: 800 } };

export const modes = [
  { name: 'phone, light', options: { ...phone, colorScheme: 'light' }, keyboard: false },
  { name: 'phone, dark', options: { ...phone, colorScheme: 'dark' }, keyboard: true },
  { name: 'desktop, light', options: { ...desktop, colorScheme: 'light' }, keyboard: false },
  { name: 'desktop, dark', options: { ...desktop, colorScheme: 'dark' }, keyboard: true },
];

/**
 * Playwright and axe as ui/ pins them, so that the repository has one copy to update.
 * The browser finds no host but that of `base`, wherever a redirect of the site leads.
 */
export async function launch(base) {
  const require = createRequire(new URL('../../ui/package.json', import.meta.url));
  const { chromium } = require('@playwright/test');
  const { default: Axe } = require('@axe-core/playwright');
  const rules = `MAP * ~NOTFOUND, EXCLUDE ${new URL(base).hostname}`;
  const browser = await chromium.launch({ args: [`--host-resolver-rules=${rules}`] });
  return { browser, Axe };
}

const firstLine = (error) => String(error.message ?? error).split('\n')[0];

/** Waits up to 3 s for `problem` to answer nothing, then gives its last answer. */
export async function settle(problem) {
  const end = Date.now() + 3000;
  for (;;) {
    const observed = await problem();
    if (!observed || Date.now() > end) return observed;
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
}

/** Ends the current check: what comes after it depends on what failed. */
class Stop extends Error {}

/**
 * Opens `url` as a new visitor and hands the page to `use(page, expect)`.
 * `expect(what, action)` runs one step. The action returns what is wrong, or nothing.
 * The first step that fails is reported and ends the visit. Errors of the page and
 * requests that fail are reported however far the visit gets.
 */
export async function visit(site, mode, check, url, use) {
  const { browser, base, report } = site;
  const { origin } = new URL(base);
  const context = await browser.newContext({
    ...mode.options,
    reducedMotion: 'reduce',
    serviceWorkers: 'block',
    permissions: ['clipboard-read', 'clipboard-write'],
  });
  context.setDefaultTimeout(5000);
  context.setDefaultNavigationTimeout(20_000);
  const page = await context.newPage();
  const here = () => (page.url().startsWith('http') ? page.url() : url);
  const fail = (kind, expected, observed) =>
    report.fail(kind, here(), expected, observed, mode.name);

  const allowed = 'only reads, and only of this site';
  await context.route('**/*', (route) => {
    const request = route.request();
    const reads = ['GET', 'HEAD'].includes(request.method());
    if (reads && new URL(request.url()).origin === origin) return route.continue();
    fail('request', allowed, `${request.method()} ${request.url()}`);
    return route.abort('blockedbyclient');
  });
  await context.routeWebSocket(/.*/, (socket) => {
    fail('request', allowed, `a WebSocket to ${socket.url()}`);
    return socket.close();
  });
  page.on('request', (request) => {
    // The stops above do not see where a redirect of the site leads. The browser finds no
    // other host (see launch), so it remains to tell.
    if (!request.redirectedFrom() || new URL(request.url()).origin === origin) return;
    fail('request', allowed, `a redirect to ${request.url()}`);
  });
  page.on('response', (response) => {
    const document = response.request().isNavigationRequest();
    if (response.status() < 400 || document) return;
    fail('request', 'every file of the page', `HTTP ${response.status()} for ${response.url()}`);
  });
  page.on('requestfailed', (request) => {
    // Leaving a page cuts off what it was still loading. A stopped request is told above.
    if (new URL(request.url()).origin !== origin) return;
    const reason = request.failure()?.errorText;
    if (reason === 'net::ERR_ABORTED' || reason === 'net::ERR_BLOCKED_BY_CLIENT') return;
    fail('request', 'every file of the page', `${reason} for ${request.url()}`);
  });
  page.on('pageerror', (error) => fail('console', 'no errors', firstLine(error)));
  page.on('console', (message) => {
    // The browser's own line about a failed request, which is told above with its address.
    if (message.type() !== 'error' || message.text().startsWith('Failed to load resource')) return;
    fail('console', 'no errors', message.text().split('\n')[0]);
  });

  const expect = async (expected, action) => {
    let observed;
    try {
      observed = await action();
    } catch (error) {
      observed = firstLine(error);
    }
    if (!observed) return;
    fail(check, expected, observed);
    throw new Stop();
  };
  try {
    await expect('the page', async () => {
      const response = await page.goto(url);
      // Following a link within the same page brings no response.
      if (response && response.status() !== 200) return `HTTP ${response.status()}`;
    });
    await use(page, expect);
  } catch (error) {
    if (!(error instanceof Stop)) fail(check, 'the check to finish', firstLine(error));
  } finally {
    await context.close();
  }
}
