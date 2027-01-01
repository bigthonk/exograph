// Live on the Atlas as one story (issue 698), in the real browser against the real server:
// two assistants write and one reads, the map tells each call once, a write that backs a
// claim with a source of its own reinforces it, and Live turned off leaves nothing behind.

import { writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Page } from '@playwright/test';

import { startWalk } from './support/atlas-walk.ts';
import {
  makeFixtureRoot,
  removeRoot,
  StdioAgent,
  startUi,
  sync,
  type UiServer,
} from './support/exograph.ts';
import { expect, expectAccessible, test } from './support/classic.ts';

/** The p95 frame cost the spec sets for pan and zoom at 1,000 notes, as in atlas.e2e.ts. */
const FRAME_P95_MS = Number(process.env['E2E_FRAME_P95_MS'] ?? 16.7);
const VAULT = 'person/alice';
const VISIT = 'Second vendor call';

interface MarkWindow {
  __marks?: Record<string, number>;
}

/** Counts, in the page, each mark the map shows: a mark is one however many frames it is in. */
async function countMarks(page: Page) {
  await page.evaluate(() => {
    const seen: Record<string, number> = {};
    (window as MarkWindow).__marks = seen;
    const known = new WeakSet<Element>();
    const look = () => {
      for (const mark of document.querySelectorAll('[data-testid=trail-overlay] [data-kind]')) {
        if (known.has(mark)) continue;
        known.add(mark);
        const { kind, shape } = (mark as SVGElement).dataset;
        const name = `${kind ?? ''} ${shape ?? ''}`;
        seen[name] = (seen[name] ?? 0) + 1;
      }
    };
    new MutationObserver(look).observe(document.body, { subtree: true, childList: true });
  });
}

const marks = (page: Page) => page.evaluate(() => (window as MarkWindow).__marks ?? {});

const panel = (page: Page) => page.getByRole('region', { name: 'Live activity' });
const summary = (page: Page) => page.getByRole('button', { name: /^Live: / });

async function answerOf(call: Promise<unknown>): Promise<Record<string, unknown>> {
  const { result } = (await call) as {
    result?: { isError?: boolean; content?: Array<{ text?: string }> };
  };
  const text = result?.content?.[0]?.text ?? '{}';
  expect(result?.isError, text).not.toBe(true);
  return JSON.parse(text) as Record<string, unknown>;
}

function observation(text: string, source: string, category = 'fact') {
  return { category, text, provenance: 'inferred', sources: [{ title: source }] };
}

interface Stage {
  root: string;
  alice: UiServer;
  /** Alice's three assistants, each in a session of its own. */
  writer: StdioAgent;
  other: StdioAgent;
  reader: StdioAgent;
}

/** A root of its own: what is written here would change what other journeys read. */
async function onStage(name: string, notes: number, play: (stage: Stage) => Promise<void>) {
  const root = makeFixtureRoot(name, { atlasNotes: notes });
  writeFileSync(
    join(root, 'vaults', VAULT, 'sources', 'second-call.md'),
    `---\ntitle: ${VISIT}\ntype: source\n---\n\n# ${VISIT}\n\nThe vendor named March again.\n`,
  );
  sync(root);
  const stops: Array<() => Promise<void>> = [];
  try {
    const alice = await startUi(root, 'person:alice');
    stops.push(() => alice.stop());
    const start = async () => {
      const agent = await StdioAgent.start(root, 'agent:alice-assistant', 'person:alice');
      stops.push(() => agent.stop());
      return agent;
    };
    await play({
      root,
      alice,
      writer: await start(),
      other: await start(),
      reader: await start(),
    });
  } finally {
    for (const stop of stops.reverse()) await stop();
    removeRoot(root);
  }
}

async function openLive(page: Page, server: UiServer, path = '/atlas?live=1') {
  await page.goto(server.link(path));
  await expect(page.getByRole('button', { name: 'Live firing', exact: true })).toHaveAttribute(
    'aria-pressed',
    'true',
  );
  await expect(summary(page)).toHaveText('Live: no recent agent');
}

// Playwright's trace snapshots the page on its main thread, where frames are timed below.
test.use({ trace: 'off' });

test.describe('live on the atlas', () => {
  test('two writers and a reader are one story, each call told once', async ({
    page,
  }, testInfo) => {
    await onStage(`story${testInfo.workerIndex}`, 3, async ({ alice, writer, other, reader }) => {
      await openLive(page, alice, `/atlas?live=1&vault=${encodeURIComponent(VAULT)}`);
      await expect(page.getByRole('button', { name: /preview growth/i })).toHaveCount(0);
      await countMarks(page);

      // One reads. It is a read on the map, and nothing is asked of the server for it.
      const asked: string[] = [];
      page.on('request', (request) => {
        if (/\/api\/(links|read)$/.test(new URL(request.url()).pathname)) asked.push(request.url());
      });
      await answerOf(reader.call('read', { vault: VAULT, note: 'vendors.md' }));
      await expect(summary(page)).toHaveText('Live: 1 recent agent');
      await expect.poll(() => marks(page)).toEqual({ 'read ring': 1 });
      expect(asked).toEqual([]);

      // One writes a claim from the first call, the other backs it from the second.
      const claim = await answerOf(
        writer.call('note_append', {
          vault: VAULT,
          note: 'renewal.md',
          title: 'Kestrelquill renewal',
          observations: [observation('The renewal is due in March', 'Vendor call 2026-12-04')],
        }),
      );
      const [line] = (claim['written'] ?? []) as Array<{ line_id: string }>;
      const id = line?.line_id;
      expect(id, JSON.stringify(claim)).toMatch(/^[0-9a-f]{12}$/);
      await answerOf(
        other.call('note_append', {
          vault: VAULT,
          note: 'second-look.md',
          title: 'Second look',
          observations: [
            observation(
              `The second call says so too [[Kestrelquill renewal#^${id ?? ''}]]`,
              VISIT,
              'endorsed',
            ),
          ],
        }),
      );
      await expect(page.getByTestId('reinforced-mark')).toBeVisible({ timeout: 25_000 });

      await summary(page).focus();
      await page.keyboard.press('Enter');
      const claims = panel(page).getByRole('region', { name: 'Reinforced claims' });
      const news = claims.getByRole('button', { name: /Reinforced by 2 separate origins/ });
      await expect(news).toContainText('renewal.md in person/alice');
      await news.press('Enter');
      await expect(claims).toContainText('It does not show that the claim is true');
      await expect(claims.getByRole('button', { name: /Reinforced by/ })).toHaveCount(1);
      await expectAccessible(page, 'the atlas with live activity open');

      // New notes bloom once the index has them (growth), and are not ringed as well.
      const told = await marks(page);
      expect(told['read ring']).toBe(1);
      expect(told['write ring'] ?? 0).toBe(0);

      await page.keyboard.press('Escape');
      await expect(claims).toHaveCount(0);
      await expect(summary(page)).toBeFocused();
    });
  });

  test('turned off, it leaves nothing on the map and asks nothing more', async ({
    page,
  }, testInfo) => {
    await onStage(`storyoff${testInfo.workerIndex}`, 3, async ({ alice, writer, reader }) => {
      await openLive(page, alice);
      const { checksum } = await answerOf(
        reader.call('read', { vault: VAULT, note: 'vendors.md' }),
      );
      await expect(page.locator('[data-presence-marker]')).toHaveCount(1);
      await page.getByRole('button', { name: 'Live firing', exact: true }).click();
      await expect(page.getByTestId('live-overlay')).toHaveCount(0);
      const asked: string[] = [];
      page.on('request', (request) => {
        if (request.url().endsWith('/api/links')) asked.push(request.url());
      });
      await answerOf(
        writer.call('note_append', {
          vault: VAULT,
          note: 'vendors.md',
          expected_checksum: checksum ?? (await loaded(reader)),
          observations: [observation('The renewal was moved to May', 'Vendor call 2026-12-04')],
        }),
      );
      // The drawer below still lists it: the frame's one stream goes on.
      await expect(page.locator('[data-trace-drawer]')).toContainText('note_append');
      await page.waitForTimeout(1_500);
      expect(asked).toEqual([]);
      await expect(page.locator('[data-kind], [data-presence-marker]')).toHaveCount(0);
    });
  });

  test('another person sees nothing of what they may not read', async ({ page }, testInfo) => {
    await onStage(`storybob${testInfo.workerIndex}`, 3, async ({ root, writer, reader }) => {
      const bob = await startUi(root, 'person:bob');
      try {
        await openLive(page, bob);
        await countMarks(page);
        await answerOf(reader.call('read', { vault: VAULT, note: 'vendors.md' }));
        await answerOf(
          writer.call('note_append', {
            vault: VAULT,
            note: 'secret-price.md',
            title: 'Secret price',
            observations: [
              observation('Kestrelquill gave a lower price', 'Vendor call 2026-12-04'),
            ],
          }),
        );
        await page.waitForTimeout(2_000);
        expect(await marks(page)).toEqual({});
        await summary(page).click();
        await expect(panel(page)).toContainText('No recent agent activity.');
        await expect(page.locator('body')).not.toContainText(
          /kestrelquill|secret-price|vendors\.md/i,
        );
      } finally {
        await bob.stop();
      }
    });
  });

  test('with reduced motion the same calls are told, and nothing moves', async ({
    page,
  }, testInfo) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await onStage(`storystill${testInfo.workerIndex}`, 3, async ({ alice, reader }) => {
      await openLive(page, alice, `/atlas?live=1&vault=${encodeURIComponent(VAULT)}`);
      await answerOf(reader.call('read', { vault: VAULT, note: 'vendors.md' }));
      const ring = page.locator('[data-testid=trail-overlay] [data-kind=read] path').first();
      const shape = await ring.getAttribute('d');
      await page.waitForTimeout(300);
      expect(await ring.getAttribute('d')).toBe(shape);
    });
  });
});

/** The checksum of vendors.md, when the plain answer leaves it out. */
async function loaded(reader: StdioAgent): Promise<unknown> {
  const answer = await answerOf(
    reader.call('read', { vault: VAULT, note: 'vendors.md', verbosity: 'detailed' }),
  );
  return (answer['loc'] as { checksum?: string } | undefined)?.checksum;
}

test.describe('live at 1,200 notes', () => {
  test('panning and zooming stay within the frame budget while agents work', async ({
    page,
    world,
  }) => {
    const agents = await Promise.all(
      [0, 1, 2].map(() => StdioAgent.start(world.root, 'agent:alice-assistant', 'person:alice')),
    );
    let working = true;
    let work: Array<Promise<void>> = [];
    try {
      const vault = encodeURIComponent('team/platform');
      await openLive(page, world.alice, `/atlas?live=1&perf=1&vault=${vault}`);
      await expect(page.getByText(/1,?200 of [\d,]+ notes loaded/)).toBeVisible({
        timeout: 30_000,
      });
      work = agents.map(async (agent, i) => {
        while (working) {
          await agent.call('search', { query: `platformword ${i}`, scope: ['notes'] });
          await new Promise((resolve) => setTimeout(resolve, 150));
        }
      });
      await expect(page.locator('[data-presence-marker]').first()).toBeAttached();
      const box = await page.getByTestId('atlas-canvas').boundingBox();
      if (!box) throw new Error('no canvas');
      const centre = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
      const walk = await page.evaluateHandle(startWalk);
      for (let step = 0; step < 6; step++) {
        await page.mouse.move(centre.x, centre.y);
        for (let i = 0; i < 6; i++) {
          await page.mouse.wheel(0, step < 3 ? -80 : 80);
          await page.waitForTimeout(16);
        }
        await page.mouse.down();
        for (let i = 1; i <= 20; i++) {
          await page.mouse.move(centre.x + i * 8, centre.y + i * 4);
          await page.waitForTimeout(16);
        }
        await page.mouse.up();
      }
      const { frames } = await walk.evaluate((read) => read());
      working = false;
      await Promise.all(work);
      work = [];
      const sorted = [...frames].sort((a, b) => a - b);
      const p95 = sorted[Math.floor(0.95 * sorted.length)] ?? Infinity;
      test.info().annotations.push({
        type: 'frames',
        description: `${frames.length} draws, p95 ${p95.toFixed(2)} ms`,
      });
      expect(frames.length).toBeGreaterThan(50);
      expect(p95, 'p95 cost of drawing a frame').toBeLessThanOrEqual(FRAME_P95_MS);
    } finally {
      working = false;
      await Promise.allSettled(work);
      for (const agent of agents) await agent.stop();
    }
  });
});
