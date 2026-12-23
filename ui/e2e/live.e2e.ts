// Live agent reasoning (issue 34 M4; design spec 8.6 and 12): an agent's tool calls,
// over stdio and over HTTP, reach the open page within 500ms of the call finishing.
//
// Issue 34: "Live reasoning view displays tool calls from both stdio and HTTP agents in
// near real time (<500 ms latency) without slowing down MCP calls."
//
// The latency is measured twice per call, on the one clock of this machine: from the
// moment this process read the call's answer, and from the time the server recorded
// as the call's end (the event's `t`), to the moment the page's trace drawer showed it.
// Over HTTP the first can be negative: the event can reach the page before this process
// has read the answer's body.

import type { Page } from '@playwright/test';

import {
  HttpAgent,
  StdioAgent,
  issue,
  makeFixtureRoot,
  removeRoot,
  startForAgent,
  startUi,
} from './support/exograph.ts';
import { needs } from './support/features.ts';
import { expect, open, test } from './support/test.ts';

/** The budget of design spec section 12. */
const BUDGET_MS = 500;

interface SeenWindow {
  __seen?: Record<string, number>;
}

/** Records, in the page, when the trace drawer first shows each of `markers`. */
async function watchDrawer(page: Page, markers: string[]) {
  await page.evaluate((list) => {
    const w = window as SeenWindow;
    w.__seen = {};
    const check = () => {
      const text = document.querySelector('[data-trace-drawer]')?.textContent ?? '';
      for (const m of list)
        if (!(m in (w.__seen ?? {})) && text.includes(m)) (w.__seen ??= {})[m] = Date.now();
    };
    new MutationObserver(check).observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
    });
  }, markers);
}

async function seenAt(page: Page, marker: string): Promise<number> {
  await page.waitForFunction((m) => (window as SeenWindow).__seen?.[m] !== undefined, marker, {
    timeout: 10_000,
  });
  return page.evaluate((m) => (window as SeenWindow).__seen?.[m] ?? 0, marker);
}

/**
 * The time the server recorded as the end of the search for `marker`, from /api/trace.
 * The record is written after the call is answered, so a good answer without it is asked
 * for again; anything but a good answer fails.
 */
async function finishedAt(
  get: (
    route: string,
    query?: Record<string, string>,
  ) => Promise<{ status: number; body: unknown }>,
  marker: string,
) {
  const until = Date.now() + 10_000;
  for (;;) {
    const { status, body } = await get('trace', { limit: '50' });
    expect(status, `GET /api/trace: ${JSON.stringify(body)}`).toBe(200);
    const { events } = body as { events: Array<{ t: string; args_summary?: string }> };
    const event = events.find((e) => e.args_summary?.includes(marker));
    if (event) return Date.parse(event.t);
    if (Date.now() > until) throw new Error(`no traced call for ${marker}`);
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
}

/** Whether an MCP tools/call answer is a result, not an error. */
function answered(message: unknown): boolean {
  const m = message as { result?: { isError?: boolean }; error?: unknown } | null;
  return m?.result !== undefined && m.error === undefined && m.result.isError !== true;
}

async function connected(page: Page) {
  const drawer = page.locator('[data-trace-drawer]');
  await expect(drawer).toBeVisible();
  await expect(drawer).not.toContainText('Connecting to live activity');
  // Give the stream a moment past its first answer.
  await page.waitForTimeout(300);
}

test.describe('live agent activity', () => {
  test('a stdio agent’s calls show in the trace drawer within 500ms', async ({ page, world }) => {
    await open(page, world.alice, '/atlas');
    await connected(page);
    const agent = await StdioAgent.start(world.root, 'agent:alice-assistant', 'person:alice');
    const timings: string[] = [];
    try {
      for (let i = 0; i < 3; i++) {
        const marker = `stdiomarker${i}x${Date.now()}`;
        await watchDrawer(page, [marker]);
        await agent.call('search', { query: marker, scope: ['notes'] });
        const answered = Date.now();
        const seen = await seenAt(page, marker);
        const finished = await finishedAt((r, q) => world.alice.get(r, q), marker);
        timings.push(`answer→drawer ${seen - answered} ms, finish→drawer ${seen - finished} ms`);
        expect(seen - answered).toBeLessThan(BUDGET_MS);
        expect(seen - finished).toBeLessThan(BUDGET_MS);
      }
    } finally {
      await agent.stop();
      test.info().annotations.push({ type: 'latency (stdio)', description: timings.join('; ') });
    }
    // The drawer names the agent and the transport's call, and opens as the Live trace log.
    await page.locator('[data-trace-drawer] button').first().click();
    const log = page.getByRole('log', { name: 'Live trace' });
    await expect(log).toContainText('alice-assistant');
    await expect(log).toContainText('search');
  });

  test('an HTTP agent’s calls show in the trace drawer within 500ms', async ({ page, world }) => {
    const token = issue(world.root, 'agent:alice-assistant');
    const server = await startForAgent(world.root, world.alice);
    const agent = new HttpAgent(server.origin, token);
    const timings: string[] = [];
    try {
      await agent.initialize();
      await open(page, world.alice, '/atlas');
      await connected(page);
      for (let i = 0; i < 3; i++) {
        const marker = `httpmarker${i}x${Date.now()}`;
        await watchDrawer(page, [marker]);
        await agent.call('search', { query: marker, scope: ['notes'] });
        const answered = Date.now();
        const seen = await seenAt(page, marker);
        const finished = await finishedAt((r, q) => world.alice.get(r, q), marker);
        timings.push(`answer→drawer ${seen - answered} ms, finish→drawer ${seen - finished} ms`);
        expect(seen - answered).toBeLessThan(BUDGET_MS);
        expect(seen - finished).toBeLessThan(BUDGET_MS);
      }
    } finally {
      await server.stop();
      test.info().annotations.push({ type: 'latency (http)', description: timings.join('; ') });
    }
  });

  test('an agent’s calls through /api always show; the viewer’s own only when asked for', async ({
    page,
    world,
  }) => {
    // Anyone with a token can call /api/<tool>: the server marks those calls via ui, and
    // only the viewer's own are hidden until "Show my own calls" (spec 8.6).
    const token = issue(world.root, 'agent:alice-assistant');
    const server = await startForAgent(world.root, world.alice);
    try {
      await open(page, world.alice, '/atlas');
      await connected(page);
      const agents = `apiagentmarker${Date.now()}`;
      const own = `apiownmarker${Date.now()}`;
      await watchDrawer(page, [agents, own]);
      const response = await fetch(`${server.origin}/api/search`, {
        method: 'POST',
        headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
        body: JSON.stringify({ query: agents, scope: ['notes'] }),
      });
      expect(response.status).toBe(200);
      expect((await world.alice.api('search', { query: own, scope: ['notes'] })).status).toBe(200);
      await seenAt(page, agents);
      // The viewer's own call is recorded alongside, and stays out of the drawer.
      await finishedAt((r, q) => world.alice.get(r, { ...q, own: '1' }), own);
      await page.waitForTimeout(1000);
      expect(await page.evaluate((m) => (window as SeenWindow).__seen?.[m], own)).toBeUndefined();
      await page.locator('[data-trace-drawer] button').first().click();
      await page.getByRole('checkbox', { name: 'Show my own calls' }).check();
      await seenAt(page, own);
    } finally {
      await server.stop();
    }
  });

  test('watching does not slow MCP calls, over stdio or HTTP', async ({ page, world }) => {
    const token = issue(world.root, 'agent:alice-assistant');
    const server = await startForAgent(world.root, world.alice);
    const http = new HttpAgent(server.origin, token);
    const agents: Array<{ name: string; call: (query: string) => Promise<unknown> }> = [
      { name: 'HTTP', call: (query) => http.call('search', { query, scope: ['notes'] }) },
    ];
    let stdio: StdioAgent | null = null;
    const notes: string[] = [];
    try {
      await http.initialize();
      stdio = await StdioAgent.start(world.root, 'agent:alice-assistant', 'person:alice');
      const viaStdio = stdio;
      agents.push({
        name: 'stdio',
        call: (query) => viaStdio.call('search', { query, scope: ['notes'] }),
      });
      const quiet = new Map<string, number[]>(agents.map((a) => [a.name, []]));
      const watched = new Map<string, number[]>(agents.map((a) => [a.name, []]));
      const run = Date.now();
      const marker = (label: string, agent: string, i: number) => `${label}${agent}${i}x${run}`;
      /** Times `n` searches by each agent, taken in turns, into `into`. */
      const times = async (label: string, n: number, into: Map<string, number[]>) => {
        for (let i = 0; i < n; i++) {
          for (const agent of agents) {
            const t = performance.now();
            const answer = await agent.call(marker(label, agent.name, i));
            into.get(agent.name)?.push(performance.now() - t);
            // A fast error is no answer: each call must have searched.
            expect(answered(answer), `${agent.name} answered ${JSON.stringify(answer)}`).toBe(true);
          }
        }
      };
      const median = (v: number[]) => [...v].sort((a, b) => a - b)[Math.floor(v.length / 2)] ?? 0;
      await times('warmup', 5, new Map());
      // Blocks of five with nobody watching (a blank page) and five with the atlas and the
      // open trace drawer on the event stream, in turns, so that load from the other
      // worker falls on both alike.
      const log = page.getByRole('log', { name: 'Live trace' });
      for (let block = 0; block < 4; block++) {
        await page.goto('about:blank');
        await times(`quiet${block}x`, 5, quiet);
        await open(page, world.alice, '/atlas');
        await connected(page);
        const drawer = page.locator('[data-trace-drawer]');
        if ((await drawer.getAttribute('data-trace-drawer')) !== 'open') {
          await drawer.locator('button').first().click();
        }
        await expect(log).toBeVisible();
        // The page did watch: each transport's calls reached its drawer. The log follows
        // the session of the latest call, and two calls can arrive together, so each
        // transport counts once any of its five has shown.
        const label = `watched${block}x`;
        const markers = agents.flatMap(({ name }) =>
          [0, 1, 2, 3, 4].map((i) => marker(label, name, i)),
        );
        await watchDrawer(page, markers);
        await times(label, 5, watched);
        for (const { name } of agents) {
          const prefix = `${label}${name}`;
          await page.waitForFunction(
            (p) => Object.keys((window as SeenWindow).__seen ?? {}).some((m) => m.startsWith(p)),
            prefix,
            { timeout: 10_000 },
          );
        }
      }
      for (const { name } of agents) {
        const before = median(quiet.get(name) ?? []);
        const after = median(watched.get(name) ?? []);
        notes.push(
          `${name}: median ${before.toFixed(1)} ms unwatched, ${after.toFixed(1)} ms watched`,
        );
        // Within half again the unwatched median, and 10 ms for the noise of a short call.
        expect(after, `${name} search median while watched`).toBeLessThanOrEqual(before * 1.5 + 10);
      }
    } finally {
      await stdio?.stop();
      await server.stop();
      test.info().annotations.push({ type: 'MCP call time', description: notes.join('; ') });
    }
  });

  test('the atlas fires live: the Live firing toggle, l, lights the notes an agent touches', async ({
    page,
    world,
  }) => {
    await open(page, world.alice, '/atlas');
    const toggle = page.getByRole('button', { name: 'Live firing', exact: true });
    needs(
      (await toggle.count()) > 0,
      'live',
      'the atlas Live firing toggle and neural-firing mode (design spec 8.6: "Live firing", aria-pressed, key l)',
    );
    await expect(toggle).toHaveAttribute('aria-pressed', 'false');
    await page
      .getByRole('tree', { name: 'Vaults you can read' })
      .getByRole('treeitem')
      .first()
      .focus();
    await page.keyboard.press('l');
    await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  });
});

test.describe('evidence trails', () => {
  // A root of its own: the write here would change what other journeys read.
  test('a write on the atlas runs trails back to its evidence, looked up as the viewer', async ({
    page,
  }, testInfo) => {
    const root = makeFixtureRoot(`trail${testInfo.workerIndex}`, { atlasNotes: 3 });
    try {
      const alice = await startUi(root, 'person:alice');
      const agent = await StdioAgent.start(root, 'agent:alice-assistant', 'person:alice');
      try {
        const asked: Array<Record<string, unknown>> = [];
        const answered: Array<{ args: Record<string, unknown>; edges: unknown[] }> = [];
        page.on('response', (response) => {
          const request = response.request();
          if (request.method() !== 'POST' || !request.url().endsWith('/api/links')) return;
          const args = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>;
          asked.push(args);
          if (response.ok()) {
            void response.json().then((body: { edges?: unknown[] }) => {
              answered.push({ args, edges: body.edges ?? [] });
            });
          }
        });
        await open(page, alice, '/atlas?live=1');
        await expect(
          page.getByRole('button', { name: 'Live firing', exact: true }),
        ).toHaveAttribute('aria-pressed', 'true');
        await connected(page);
        const note = `trail-${Date.now()}.md`;
        // Evidence is what the writer was served before it wrote: the agent reads the
        // source first, then cites it.
        const read = (await agent.call('read', {
          vault: 'person/alice',
          note: 'sources/vendor-call.md',
        })) as { result?: { isError?: boolean } };
        expect(read.result?.isError).not.toBe(true);
        const written = (await agent.call('note_append', {
          vault: 'person/alice',
          note,
          title: 'Kestrelquill renewal',
          observations: [
            {
              category: 'fact',
              text: 'The kestrelquill renewal is due in March',
              provenance: 'inferred',
              sources: [{ title: 'Vendor call 2026-12-04' }],
            },
          ],
        })) as { result?: { isError?: boolean } };
        expect(written.result?.isError).not.toBe(true);
        // The page asks links for the new line's evidence, as alice, until the line is
        // indexed, and the answer names the source the agent cited.
        await expect
          .poll(() => answered.find((a) => a.args['note'] === note && a.edges.length > 0), {
            timeout: 20_000,
          })
          .toBeTruthy();
        const lookup = asked.find((a) => a['note'] === note);
        expect(lookup).toMatchObject({
          vault: 'person/alice',
          note,
          kind: ['evidence'],
          direction: 'out',
        });
        expect(typeof lookup?.['line_id']).toBe('string');
        const trail = answered.find((a) => a.args['note'] === note && a.edges.length > 0);
        expect(JSON.stringify(trail?.edges)).toContain('sources/vendor-call.md');
      } finally {
        await agent.stop();
        await alice.stop();
      }
    } finally {
      removeRoot(root);
    }
  });
});
