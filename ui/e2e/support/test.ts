// The suite's `test`: Playwright's, with the fixture root and its servers.
//
// - every worker serves the UI in its project's mode, `local` or `hosted`.
// - `world` (one per worker): the fixture vault set, indexed, with the UI served to alice
//   and to bob on the same root.
// - `open(page, server, path)`: the page signed in through a link with the person's token.
// - every test fails on an uncaught page error or a content-security-policy refusal, in
//   any page it opens (contexts it makes itself come from `newContext`).

import { AxeBuilder } from '@axe-core/playwright';
import {
  type Browser,
  type BrowserContext,
  type BrowserContextOptions,
  type Page,
  expect,
  test as base,
} from '@playwright/test';

import { type UiServer, makeFixtureRoot, removeRoot, setMode, startUis } from './exograph.ts';

export interface World {
  root: string;
  alice: UiServer;
  bob: UiServer;
}

interface Fixtures {
  /** Problems the page reported: uncaught errors and content-security-policy refusals. */
  pageProblems: string[];
}

/** Records a page's uncaught errors and content-security-policy refusals in `problems`. */
function watchPage(page: Page, problems: string[]) {
  page.on('pageerror', (error) => problems.push(`page error: ${error.message}`));
  page.on('console', (message) => {
    const text = message.text();
    if (message.type() === 'error' && /Content Security Policy|Refused to/i.test(text)) {
      problems.push(`policy: ${text}`);
    }
  });
}

/** The running test's problem list, for pages in contexts the test makes itself. */
const current: { problems: string[] | null } = { problems: null };

/**
 * `browser.newContext(options)` whose pages report their errors and policy refusals to
 * the running test, as its own `page` does.
 */
export async function newContext(
  browser: Browser,
  options: BrowserContextOptions,
): Promise<BrowserContext> {
  const context = await browser.newContext(options);
  const problems = current.problems;
  if (problems) {
    context.on('page', (page) => {
      watchPage(page, problems);
    });
  }
  return context;
}

export const test = base.extend<Fixtures, { mode: string; world: World }>({
  mode: [
    // eslint-disable-next-line no-empty-pattern -- Playwright requires the object pattern.
    async ({}, use, workerInfo) => {
      setMode(workerInfo.project.name);
      await use(workerInfo.project.name);
    },
    { scope: 'worker', auto: true },
  ],
  world: [
    // `mode` is asked for so that it is set before a server starts.
    async ({ mode }, use, workerInfo) => {
      const root = makeFixtureRoot(`${mode}${workerInfo.workerIndex}`);
      let servers: UiServer[] = [];
      try {
        servers = await startUis(root, ['person:alice', 'person:bob']);
        const [alice, bob] = servers;
        if (!alice || !bob) throw new Error('a server for each person');
        await use({ root, alice, bob });
      } finally {
        await Promise.all(servers.map((server) => server.stop()));
        removeRoot(root);
      }
    },
    { scope: 'worker', timeout: 120_000 },
  ],
  pageProblems: [
    async ({ page }, use) => {
      const problems: string[] = [];
      watchPage(page, problems);
      // Every other page this test opens, in this context or in one it makes.
      page.context().on('page', (other) => {
        watchPage(other, problems);
      });
      current.problems = problems;
      await use(problems);
      current.problems = null;
      expect(problems, 'the page reported no uncaught error and no policy refusal').toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };

/** Opens `path` signed in through the server's printed link; waits for the view's heading. */
export async function open(page: Page, server: UiServer, path = '/atlas'): Promise<void> {
  await page.goto(server.link(path));
  await expect(page.locator('h1').first()).toBeVisible();
}

/**
 * Violations found by this suite and routed to the stream that owns the view, each
 * with its owner. They are reported on every run (as an annotation) instead of failing
 * it, until the owner fixes them; `E2E_STRICT=1` fails on them too. Nothing else is
 * excused. docs/ui/ACCEPTANCE.md lists the same entries.
 */
const KNOWN: ReadonlyArray<{
  rule: string;
  page: RegExp;
  /** A CSS selector every element the violation names must match to be excused. */
  nodes: string;
  owner: string;
  what: string;
}> = [];

/** How long motion that ends may go on before a scan gives up. The longest takes little over a second. */
const SETTLE_MS = 10_000;

/**
 * What still moves on the page and will come to an end, each with the opening tag of its
 * element. Endless animations are left out: the page never looks any other way.
 */
function moving(page: Page): Promise<string[]> {
  return page.evaluate(() => {
    const tag = (el: Element | null | undefined) =>
      (el?.cloneNode(false) as Element | undefined)?.outerHTML.slice(0, 200) ?? 'no element';
    const names: string[] = [];
    for (const one of document.getAnimations()) {
      // A finished one is still listed when it holds its last frame.
      if (one.playState === 'finished') continue;
      if (one.effect?.getComputedTiming().endTime === Infinity) continue;
      const name =
        one instanceof CSSAnimation
          ? one.animationName
          : one instanceof CSSTransition
            ? `transition of ${one.transitionProperty}`
            : 'animation by a script';
      const effect = one.effect instanceof KeyframeEffect ? one.effect : null;
      names.push(
        `${name} (${one.playState}) on ${effect?.pseudoElement ?? ''}${tag(effect?.target)}`,
      );
    }
    // The connections of a selected note fade in and out frame by frame
    // (atlas/SelectionGraph.tsx), which the browser does not count as an animation.
    for (const graph of document.querySelectorAll<HTMLElement>('.local-graph')) {
      const labels = Number(graph.style.getPropertyValue('--labels'));
      // Closing starts at full sight, and ends with the graph gone.
      if (labels < 1 || graph.dataset['closing'] === 'true')
        names.push(`--labels at ${String(labels)} on ${tag(graph)}`);
    }
    return names;
  });
}

/**
 * Waits until everything on the page that moves and ends has ended, so that a scan reads the
 * colours people are left with, not those of a fade. Fails with what still moves after `timeout`.
 */
export async function settled(page: Page, what: string, timeout = SETTLE_MS): Promise<void> {
  await expect
    .poll(() => moving(page), {
      message: `still moving after ${String(timeout)} ms, before axe on ${what}`,
      timeout,
      intervals: [20],
    })
    .toEqual([]);
}

/**
 * Checks the page, once it is `settled`, against WCAG 2.2 AA with axe-core. Every violation
 * fails the test, listed with the elements it was found on, except a KNOWN one (see above).
 */
export async function expectAccessible(page: Page, what: string): Promise<void> {
  // Soft: one run reports the violations of every view and overlay, not only the first.
  expect.soft(await accessibilityFaults(page, what), `axe on ${what}`).toEqual([]);
}

/** The violations `expectAccessible` fails on. */
export async function accessibilityFaults(page: Page, what: string): Promise<string[]> {
  await settled(page, what);
  const results = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze();
  const strict = process.env['E2E_STRICT'] === '1';
  const found: string[] = [];
  for (const v of results.violations) {
    const path = new URL(page.url()).pathname;
    const known = KNOWN.find((k) => k.rule === v.id && k.page.test(path));
    let nodes = v.nodes;
    if (known && !strict) {
      // Excused only on the elements it was routed for; anywhere else it fails.
      const routed = await Promise.all(
        nodes.map((n) =>
          page.evaluate(
            ([selector, match]) => document.querySelector(selector)?.matches(match) ?? false,
            [String(n.target[0]), known.nodes] as const,
          ),
        ),
      );
      nodes = nodes.filter((_, i) => !routed[i]);
      if (nodes.length < v.nodes.length) {
        test.info().annotations.push({
          type: 'known a11y issue',
          description: `${what}: ${v.id}, routed to ${known.owner}: ${known.what}`,
        });
      }
      if (nodes.length === 0) continue;
    }
    found.push(
      `${v.id} (${v.impact ?? 'n/a'}): ${v.help}\n${nodes
        .slice(0, 5)
        .map((n) => `    ${n.target.join(' ')}`)
        .join('\n')}`,
    );
  }
  return found;
}

/** Every `/api/*` answer the page receives from here on, for leak checks. */
export interface ApiRecord {
  /** Waits for the bodies of every answer seen so far, each with its URL. */
  answers(): Promise<Array<{ url: string; body: string }>>;
}

/** Records the `/api/*` answers the page receives (not the event stream), with their bodies. */
export function recordApi(page: Page): ApiRecord {
  const pending: Array<Promise<{ url: string; body: string }>> = [];
  page.on('response', (response) => {
    const url = new URL(response.url());
    if (!url.pathname.startsWith('/api/') || url.pathname === '/api/events') return;
    const where = url.pathname + url.search;
    pending.push(
      response.text().then(
        (body) => ({ url: where, body }),
        // The page navigated away before the body was read: nothing reached it.
        () => ({ url: where, body: '' }),
      ),
    );
  });
  return { answers: () => Promise.all(pending) };
}
