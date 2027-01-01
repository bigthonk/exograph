// The first five minutes (issue 766). First the published quickstart, in a clean profile:
// record, correct, restart and a cited recall, then the Atlas. Then the Atlas open from the
// start: its panel for an empty memory goes when the first note is saved, with no reload.
// The same for a memory made with a repository, which stays in reach beside that panel.
// Last, memories that are there already: nothing on their Atlas asks for a first note.
//
// The server, its files and the browser are real. No model runs: a step marked "simulated
// client" is a tool call this file makes in the assistant's place.

import type { Locator, Page, Request } from '@playwright/test';

import { noteLines, vaultDigest } from '../support/disk.ts';
import {
  StdioAgent,
  answered,
  removeRoot,
  run,
  startLocal,
  startUi,
  syncWithRepositories,
  tempRoot,
  type UiServer,
} from '../support/exograph.ts';
import { expect, expectAccessible, open, test } from '../support/classic.ts';
import { makeRepository } from '../support/tidepool.ts';
import { PROMPTS, Profile, command } from './guide.ts';
import { Splits } from './splits.ts';

const VAULT = 'person/alice';
const NOTE = 'builds.md';
const AT = { vault: VAULT, note: NOTE };
const ORIGINAL =
  'At v0.2.0 the download used portable Rust, while the repository root still built the SQLite implementation.';
const CURRENT = 'After PR #1555 the repository root builds portable Rust too.';
/** The index looks at the files every few seconds, and the page reads for 15 after a write. */
const SHOWN = { timeout: 30_000 };
const EMPTY = 'No notes on the map yet';
/** Words that ask for a first note: they are for an empty memory alone. */
const SEEDING = /Ask your assistant to save one|Copy prompt|See a sample decision|first one/;

interface Place {
  vault: string;
  note: string;
}
interface Line {
  provenance: string;
  author: { chain: string[] };
  loc: Place & { line_id: string; lines: [number, number] };
}
interface Read {
  loc: { checksum: string };
  lines: Line[];
  text: string;
}
interface Hit {
  loc: Place & { line_id: string };
  superseded_by?: Array<{ line_id: string }>;
}

interface Painted extends Window {
  __titles: string[];
}

/** Keeps the words of the map's latest frame, which are nowhere else to be read. */
async function watchCanvas(page: Page) {
  await page.addInitScript(() => {
    const titles: string[] = [];
    Object.assign(window, { __titles: titles });
    const { prototype } = CanvasRenderingContext2D;
    const text = Reflect.get(prototype, 'fillText') as (...args: unknown[]) => void;
    const fill = Reflect.get(prototype, 'fillRect') as (...args: unknown[]) => void;
    prototype.fillText = function (...args) {
      if (this.canvas.closest('[data-testid="atlas-canvas"]')) titles.push(args[0]);
      Reflect.apply(text, this, args);
    };
    // A frame starts by painting over the whole of the last one.
    prototype.fillRect = function (...args) {
      if (this.canvas.closest('[data-testid="atlas-canvas"]') && args[0] === 0 && args[1] === 0)
        titles.length = 0;
      Reflect.apply(fill, this, args);
    };
  });
}

/** The words on the map, once the frame that has them was shown. */
const drawnTitles = (page: Page) =>
  page.evaluate(
    () =>
      new Promise<string[]>((resolve) => {
        requestAnimationFrame(() => {
          setTimeout(() => {
            resolve([...(window as unknown as Painted).__titles]);
          });
        });
      }),
  );

/** A tool call in the assistant's place; its answer. */
async function calls<T>(client: StdioAgent, tool: string, args: object): Promise<T> {
  const message = await client.call(tool, args);
  expect(answered(message), JSON.stringify(message)).toBe(true);
  return (message as { result: { structuredContent: T } }).result.structuredContent;
}

const STATED = { provenance: 'stated', unsourced: 'Alice said so' };

/** The guide's first message, as an assistant carries it out. It is read back. */
async function record(client: StdioAgent): Promise<Read> {
  await calls(client, 'note_append', {
    ...AT,
    title: 'Exograph builds',
    observations: [{ ...STATED, category: 'fact', text: ORIGINAL }],
  });
  const note = await readBack(client, 1);
  expect(note.lines[0]?.loc).toMatchObject({ ...AT, lines: [12, 12] });
  expect(note.text.split('\n')[11]).toContain(ORIGINAL);
  return note;
}

/** `read` in detail, once the server has the note. */
async function readBack(client: StdioAgent, lines: number, at: Place = AT): Promise<Read> {
  let note: Read | undefined;
  await expect(async () => {
    note = await calls<Read>(client, 'read', {
      vault: at.vault,
      note: at.note,
      verbosity: 'detailed',
    });
    expect(note.lines).toHaveLength(lines);
  }).toPass(SHOWN);
  if (!note) throw new Error('the note was never read');
  return note;
}

/** The guide's second message: the new build replaces the original in the same note. Both are read back. */
async function correct(client: StdioAgent, { loc, lines }: Read) {
  const [original] = lines;
  await calls(client, 'note_append', {
    ...AT,
    expected_checksum: loc.checksum,
    observations: [
      {
        ...STATED,
        category: 'supersedes',
        text: `${CURRENT} Replaces [[Exograph builds#^${original?.loc.line_id ?? ''}]]`,
      },
    ],
  });
  const { text } = await readBack(client, 2);
  expect(text).toContain(ORIGINAL);
  expect(text).toContain(CURRENT);
}

/**
 * Search with a phrase from the fresh chat question. The note, the lines and what they
 * say all come from the answers.
 */
async function recall(client: StdioAgent) {
  let old: Hit | undefined;
  await expect(async () => {
    const { hits } = await calls<{ hits: Hit[] }>(client, 'search', {
      scope: ['notes'],
      query: 'repository root',
    });
    old = hits.find((hit) => hit.superseded_by?.length);
    expect(old).toBeDefined();
  }).toPass(SHOWN);
  if (!old) throw new Error('no replaced line was found');
  const { lines, text } = await readBack(client, 2, old.loc);
  expect(old.loc.line_id).toBe(lines[0]?.loc.line_id);
  expect(old.superseded_by?.[0]?.line_id).toBe(lines[1]?.loc.line_id);
  const file = text.split('\n');
  return lines.map(({ loc, provenance, author }) => ({
    cites: `${loc.vault}/${loc.note}:${String(loc.lines[0])}`,
    says: /^- \[(?:fact|supersedes)\] (.*?)(?: Replaces | #stated )/.exec(
      file[loc.lines[0] - 1] ?? '',
    )?.[1],
    provenance,
    chain: author.chain,
  }));
}

const RECALLED = [
  { cites: 'person/alice/builds.md:12', says: ORIGINAL },
  { cites: 'person/alice/builds.md:13', says: CURRENT },
].map((line) => ({
  ...line,
  provenance: 'stated',
  chain: ['person:alice', 'agent:claude-code'],
}));

/** Keeps what the panel over the map was, in order, from the page's first moment on. */
async function watchPanel(page: Page): Promise<() => Promise<string[]>> {
  await page.addInitScript(() => {
    const seen: string[] = [];
    Object.assign(window, { seenPanels: seen });
    const look = () => {
      const panel = document.querySelector('[data-onboarding]');
      const kind = panel?.getAttribute('data-onboarding') ?? 'none';
      if (seen.at(-1) !== kind) seen.push(kind);
    };
    new MutationObserver(look).observe(document, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['data-onboarding'],
    });
  });
  return () => page.evaluate(() => (window as unknown as { seenPanels: string[] }).seenPanels);
}

/** Whether the page asks for the notes of `VAULT`. */
const listsVault = (request: Request) => {
  const { pathname, searchParams } = new URL(request.url());
  return pathname === '/api/graph' && searchParams.get('vault') === VAULT;
};

/** Whether the page's last reading of the map from here on is over, with the notes of `VAULT`. */
function watchReadings(page: Page): () => boolean {
  // Requests and their ends, in order.
  const asked = new Map<Request, { from: number; to: number }>();
  let step = 0;
  let quiet = 0;
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === '/api/graph')
      asked.set(request, { from: (step += 1), to: Infinity });
  });
  const end = (request: Request) => {
    const at = asked.get(request);
    if (!at) return;
    at.to = step += 1;
    quiet = Date.now() + 500;
  };
  page.on('requestfinished', end);
  page.on('requestfailed', end);
  return () => {
    const all = [...asked];
    if (all.some(([, { to }]) => to === Infinity)) return false;
    // A reading starts with the counts of all vaults, and lists each vault after that.
    const counts = all.findLast(([r]) => !new URL(r.url()).searchParams.has('vault'))?.[1];
    const listings = all.filter(([request]) => listsVault(request)).map(([, at]) => at);
    if (!counts) return false;
    if (listings.some(({ from }) => from > counts.to)) return true;
    // It leaves out a vault that is still being listed for the reading before it. One whose
    // listing ended just then can be listed again, which the pause would show.
    return listings.some(({ to }) => to > counts.from) && Date.now() > quiet;
  };
}

/** Keeps the live event of a write from the page until the returned call. */
async function holdWrites(page: Page): Promise<() => Promise<void>> {
  await page.addInitScript(() => {
    let release = () => {};
    const released = new Promise<void>((resolve) => (release = resolve));
    Object.assign(window, { releaseWrites: release });
    const ask = window.fetch.bind(window);
    window.fetch = async (...args) => {
      const answer = await ask(...args);
      if (!answer.body || new URL(answer.url).pathname !== '/api/events') return answer;
      // Whole events only, however the network cuts them. A blank line ends one.
      let rest = '';
      const held = new TransformStream<string, string>({
        async transform(chunk, controller) {
          const events = (rest + chunk).split('\n\n');
          rest = events.pop() ?? '';
          for (const event of events) {
            if (event.includes('note_append')) await released;
            controller.enqueue(`${event}\n\n`);
          }
        },
      });
      const words = answer.body.pipeThrough(new TextDecoderStream()).pipeThrough(held);
      return new Response(words.pipeThrough(new TextEncoderStream()), answer);
    };
  });
  return () =>
    page.evaluate(() => {
      (window as unknown as { releaseWrites: () => void }).releaseWrites();
    });
}

/** Fails if the page is loaded again after this. */
function forbidReload(page: Page) {
  let loads = 0;
  page.on('load', () => (loads += 1));
  return () => {
    expect(loads, 'the page was loaded again').toBe(0);
  };
}

/** Presses Tab until `target` has the focus; how many times. */
async function tabTo(page: Page, target: Locator): Promise<number> {
  let presses = 0;
  await expect(async () => {
    await page.keyboard.press('Tab');
    presses += 1;
    await expect(target).toBeFocused({ timeout: 100 });
  }).toPass({ intervals: [0], timeout: 20_000 });
  return presses;
}

const panel = (page: Page) => page.locator('[data-onboarding]');
const heading = (page: Page, name: string) => page.getByRole('heading', { name, exact: true });

/** The panel is in the window from side to side, and nothing in it is cut off there. */
async function expectPanelFits(page: Page) {
  const box = await panel(page)
    .locator('section')
    .first()
    .evaluate((section) => {
      const { left, right } = section.getBoundingClientRect();
      return { left, right, over: section.scrollWidth - section.clientWidth, window: innerWidth };
    });
  expect(box.left).toBeGreaterThanOrEqual(0);
  expect(box.right).toBeLessThanOrEqual(box.window);
  expect(box.over).toBeLessThanOrEqual(0);
}

// `exograph ui` is the guide's own way in, so this runs on a local root alone, as the other
// journeys of "an empty root" do.
test.describe('the published quickstart, from an empty root', () => {
  test('record, correct, restart and a cited recall, then the note on the Atlas', async ({
    page,
  }, info) => {
    const splits = new Splits();
    const profile = new Profile();
    let client: StdioAgent | undefined;
    let ui: UiServer | undefined;
    try {
      // Word for word: the calls below do what these ask, and no more is known of them.
      expect(PROMPTS).toEqual([
        `Save my statement in Exograph under ${VAULT} in ${AT.note}, titled “Exograph builds”. ${ORIGINAL} Read it back and cite the line.`,
        `Update the same Exograph note. ${CURRENT} Record this as the current state, link it to the line it supersedes and keep the original as history.`,
        'Check Exograph for the build history. What changed at the repository root? Did the download change at the same time? Cite both entries.',
      ]);

      await splits.time('connect', 'guide command', () => {
        expect(profile.type(command('--version'))).toMatch(/^exograph \d/);
        expect(() => profile.type(command('claude mcp get'))).toThrow();
        profile.sample = profile.type(command('mktemp')).trim();
        expect(profile.type(command('--client claude-code'))).toMatch(
          /Claude Code\s+registered \(user scope\)/,
        );
        expect(profile.type(command('claude mcp get'))).toContain(profile.sample);
        expect(profile.registered()).toEqual(profile.expected());
        expect(() => profile.type('claude mcp get user')).toThrow();
      });

      let original: Read | undefined;
      client = await splits.time('record', 'simulated client', async () => {
        const chat = await profile.startClient();
        original = await record(chat);
        return chat;
      });
      await splits.time('correct', 'simulated client', async () => {
        if (client && original) await correct(client, original);
      });
      const written = noteLines(profile.sample, VAULT, NOTE).filter((line) => /^- \[/.test(line));
      expect(written).toHaveLength(2);

      // A new chat: the old process is gone, and the new one is told nothing.
      const recalled = await splits.time('restart and recall', 'simulated client', async () => {
        await client?.stop();
        client = await profile.startClient();
        return recall(client);
      });
      expect(recalled).toEqual(RECALLED);
      await client.stop();
      client = undefined;

      const files = vaultDigest(profile.sample);
      const seen = await watchPanel(page);
      await splits.time('find it in Atlas', 'browser', async () => {
        expect(command('" ui ')).toBe('"$exo" ui --root "${sample:?}" --as person:alice');
        // As printed, but on a port of its own: other journeys run beside this one.
        ui = await startLocal(profile.sample, 'person:alice', '0', profile.place());
        await open(page, ui, '/');
        await page.getByRole('textbox', { name: 'Search notes on this map' }).fill('builds');
        await page.keyboard.press('Enter');
        await expect(
          page.getByText(`1 matching note for “builds” in ${VAULT}`, { exact: true }),
        ).toBeVisible();
      });
      // A memory with a note in it: no welcome, no first steps, and nothing written.
      expect(await seen()).toEqual(['none']);
      await expect(heading(page, 'Welcome to Exograph')).toHaveCount(0);
      expect(vaultDigest(profile.sample)).toEqual(files);
    } finally {
      await client?.stop();
      await ui?.stop();
      await splits.attach(info, page);
      profile.remove();
    }
  });
});

/** The windows of issue 810, a tablet, and small phones with their browser's bars. */
const WINDOWS = [
  [1920, 950],
  [1440, 900],
  [1440, 780],
  [1536, 730],
  [1280, 720],
  [1366, 650],
  [1280, 650],
  [768, 1024],
  [390, 844],
  [390, 664],
  [375, 667],
  [360, 640],
] as const;

/** Whether all of `target` is in sight: in the window, with nothing over it, faded or cut. */
const inSight = (target: Locator) =>
  target.evaluate((node) => {
    const more = document.querySelector('[data-testid="more-below"]')?.getBoundingClientRect();
    // One box for each line of a link that wraps.
    const boxes = [...node.getClientRects()];
    return (
      more !== undefined &&
      boxes.length > 0 &&
      boxes.every(
        ({ left, top, bottom, width, height }) =>
          height > 0 &&
          bottom <= more.top &&
          // From edge to edge both ways; 8 pixels in, past the rounded corners.
          [1, height / 4, height / 2, (3 * height) / 4, height - 1].every((y) =>
            [8, width / 4, width / 2, (3 * width) / 4, width - 8].every((x) =>
              node.contains(document.elementFromPoint(left + x, top + y)),
            ),
          ),
      )
    );
  });

test.describe('the first steps in windows of many sizes', () => {
  test('the prompt and its button are in sight, and it is plain that more follows', async ({
    page,
  }) => {
    const root = tempRoot('first-steps');
    let ui: UiServer | undefined;
    try {
      run(['init', '--root', root, '--name', 'alice', '--no-clients']);
      ui = await startUi(root, 'person:alice');
      await page.context().grantPermissions(['clipboard-read', 'clipboard-write']);
      for (const [width, height] of WINDOWS) {
        await test.step(`${String(width)}x${String(height)}`, async () => {
          await page.setViewportSize({ width, height });
          if (ui) await open(page, ui, '/');
          await page.getByRole('button', { name: 'Open Atlas' }).click();
          const section = panel(page).locator('section').first();
          const copy = panel(page).getByRole('button', { name: 'Copy prompt' });
          const prompt = panel(page).getByRole('textbox', { name: 'Prompt for your assistant' });
          await expect(copy).toBeVisible();
          // Nothing was scrolled.
          expect(await section.evaluate((node) => node.scrollTop)).toBe(0);
          await expect
            .poll(() => inSight(heading(page, '1 of 3. Ask your assistant to save one')))
            .toBe(true);
          await expect.poll(() => inSight(copy)).toBe(true);
          await expect.poll(() => inSight(prompt)).toBe(true);
          // All of its words, with nothing to scroll inside the field.
          expect(
            await prompt.evaluate((node) => [
              node.scrollHeight - node.clientHeight,
              node.scrollWidth - node.clientWidth,
            ]),
          ).toEqual([0, 0]);
          await expectPanelFits(page);
          // What does not fit fades out along the lower edge of the panel.
          const edge = () =>
            section.evaluate((node) => {
              const more = node.querySelector('[data-testid="more-below"]');
              const last = more?.previousElementSibling;
              if (!more || !last) throw new Error('no lower edge');
              const { top, bottom } = more.getBoundingClientRect();
              return {
                gap: Math.round(node.getBoundingClientRect().bottom - bottom),
                fades: getComputedStyle(more).backgroundImage.startsWith('linear-gradient'),
                over: last.getBoundingClientRect().bottom > top,
              };
            });
          const more = await section.evaluate((node) => node.scrollHeight > node.clientHeight);
          expect(await edge()).toEqual({ gap: 1, fades: true, over: more });

          await copy.click();
          const said = panel(page).getByText('Copied. Paste it into your assistant.');
          await expect.poll(() => inSight(said)).toBe(true);
          expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
            await prompt.inputValue(),
          );

          // By keyboard, no stop is left under the fading edge, and at the end nothing is.
          const stops = await section.locator('a, button, textarea').count();
          await panel(page).getByRole('button', { name: 'Hide the steps' }).focus();
          for (let i = 1; i < stops; i++) {
            await page.keyboard.press('Tab');
            await expect.poll(() => inSight(page.locator(':focus'))).toBe(true);
          }
          await expect(page.getByRole('link', { name: 'See a sample decision' })).toBeFocused();
          await section.evaluate((node) => {
            node.scrollTop = node.scrollHeight;
          });
          expect(await edge()).toEqual({ gap: 1, fades: true, over: false });
        });
      }
      expect(vaultDigest(root)).toEqual({});
    } finally {
      await ui?.stop();
      removeRoot(root);
    }
  });
});

test.describe('a first note that is on the map before its live event', () => {
  test('is told of at once, then named and selected when the event comes', async ({ page }) => {
    const root = tempRoot('first-ahead');
    let client: StdioAgent | undefined;
    let ui: UiServer | undefined;
    try {
      run(['init', '--root', root, '--name', 'alice', '--no-clients']);
      ui = await startUi(root, 'person:alice');
      const seen = await watchPanel(page);
      await watchCanvas(page);
      const release = await holdWrites(page);
      const listening = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/events');
      await open(page, ui, '/');
      await page.getByRole('button', { name: 'Open Atlas' }).click();
      await expect(heading(page, EMPTY)).toBeVisible();
      await listening;

      client = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
      await record(client);
      // Once the page's own server has it, one check finds it.
      const server = ui;
      await expect
        .poll(async () => JSON.stringify((await server.get('graph', { vault: VAULT })).body), SHOWN)
        .toContain(NOTE);
      // A reading of the page's own can be first, and then there is nothing left to press.
      await expect(async () => {
        if ((await panel(page).count()) === 0) return;
        await panel(page).getByRole('button', { name: 'Check again' }).click({ timeout: 500 });
      }).toPass(SHOWN);
      await expect(panel(page)).toHaveCount(0, SHOWN);
      const said = (words: string) => page.getByRole('status').filter({ hasText: words });
      await expect(said(`The first note is on the map, in ${VAULT}.`)).toHaveCount(1);
      await expect.poll(() => drawnTitles(page), SHOWN).toContain('Exograph builds');
      // That it is the note just written, only the event says. Nothing is waited for.
      await expect(page).not.toHaveURL(/[?&]note=/);
      expect(await seen()).toEqual(['none', 'empty', 'none']);

      await release();
      await expect(said(`The first note is on the map: ${NOTE}, in ${VAULT}.`)).toHaveCount(1);
      await expect(page).toHaveURL(/[?&]note=builds\.md/);
      await expect(page.getByRole('complementary', { name: 'Exograph builds' })).toContainText(
        ORIGINAL,
      );
      expect(await seen()).toEqual(['none', 'empty', 'none']);
    } finally {
      await client?.stop();
      await ui?.stop();
      removeRoot(root);
    }
  });
});

test('a look at the map while “Check again” lists the vaults leaves the first note its steps', async ({
  page,
}) => {
  const root = tempRoot('first-overlap');
  let client: StdioAgent | undefined;
  let ui: UiServer | undefined;
  try {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    ui = await startUi(root, 'person:alice');
    const seen = await watchPanel(page);
    await watchCanvas(page);
    const listening = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/events');
    await open(page, ui, '/');
    await page.getByRole('button', { name: 'Open Atlas' }).click();
    await expect(heading(page, EMPTY)).toBeVisible();
    await listening;

    // The listing that the check asks for is held while the page reads the map once more.
    let answer = () => {};
    const answered = new Promise<void>((resolve) => (answer = resolve));
    const ofVault = (url: URL) =>
      url.pathname === '/api/graph' && url.searchParams.get('vault') === VAULT;
    await page.route(ofVault, async (route) => {
      await answered;
      await route.continue();
    });
    const read = watchReadings(page);
    const held = page.waitForRequest(listsVault);
    await panel(page).getByRole('button', { name: 'Check again' }).click();
    await held;
    const counts = page.waitForResponse((r) => {
      const { pathname, searchParams } = new URL(r.url());
      return pathname === '/api/graph' && !searchParams.has('vault');
    });
    await page.evaluate(() => window.dispatchEvent(new Event('focus')));
    await (await counts).finished();
    expect(read()).toBe(false);
    answer();
    await expect.poll(read, { timeout: 5000 }).toBe(true);

    client = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
    await record(client);
    await expect(panel(page)).toHaveCount(0, SHOWN);
    await expect.poll(() => drawnTitles(page), SHOWN).toContain('Exograph builds');
    expect(await seen()).toEqual(['none', 'empty', 'first-write', 'none']);
  } finally {
    await client?.stop();
    await ui?.stop();
    removeRoot(root);
  }
});

for (const [device, viewport] of [
  ['a desktop', { width: 1280, height: 800 }],
  ['a phone', { width: 390, height: 844 }],
] as const) {
  test.describe(`the Atlas of a new memory on ${device}`, () => {
    test.use({ viewport });

    test('by keyboard alone, the first note takes the place of the steps, with no reload', async ({
      page,
    }, info) => {
      const splits = new Splits();
      const root = tempRoot('first-five');
      let client: StdioAgent | undefined;
      let ui: UiServer | undefined;
      try {
        run(['init', '--root', root, '--name', 'alice', '--no-clients']);
        ui = await startUi(root, 'person:alice');
        const seen = await watchPanel(page);
        await watchCanvas(page);
        // On a past date nothing asks for a note. The way back leads to the first screen.
        const welcome = heading(page, 'Welcome to Exograph');
        await open(page, ui, '/atlas?as_of=2001-01-01');
        await expect(heading(page, 'No notes on the map at this date')).toBeVisible();
        await expect(panel(page)).not.toContainText(SEEDING);
        // Tab goes through the tree of vaults first, and would choose one.
        await panel(page).getByRole('button', { name: 'Back to now' }).focus();
        await page.keyboard.press('Enter');
        await expect(welcome).toBeFocused();
        expect(await seen()).not.toContain('empty');

        // A call made before the page listens is history to it, not a first write.
        const listening = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/events');
        await splits.time('open the steps', 'browser', async () => {
          if (ui) await open(page, ui, '/');
          await expect(welcome).toBeVisible();
          await tabTo(page, page.getByRole('button', { name: 'Open Atlas' }));
          await page.keyboard.press('Enter');
          await expect(heading(page, EMPTY)).toBeVisible();
        });
        await listening;
        const stayed = forbidReload(page);
        await expect(panel(page)).toContainText(`vaults/${VAULT}/`);
        await expectAccessible(page, `the first steps on ${device}`);
        await expectPanelFits(page);
        // Nothing to move, search or go back to yet; the vaults stay in reach.
        const bars = [
          page.getByRole('group', { name: 'Atlas controls' }),
          page.getByRole('search', { name: 'Search notes on this map' }),
          page.getByLabel('Date to view'),
        ];
        for (const bar of bars) await expect(bar).toBeHidden();
        await page.screenshot({ path: info.outputPath('steps.png') });

        // Every stop of the panel is reached, and reading and checking write nothing.
        for (const name of ['Hide the steps', 'Copy prompt', 'Check again']) {
          const button = panel(page).getByRole('button', { name });
          const presses = await tabTo(page, button);
          info.annotations.push({
            type: 'keyboard',
            description: `${String(presses)} Tab presses on to “${name}”`,
          });
          await expect(button).toBeInViewport({ ratio: 1 });
        }
        // The check lists the vaults again after it has said that. A listing asked for before the
        // note is saved can be answered after it, and then the note is there ahead of its event.
        const read = watchReadings(page);
        await page.keyboard.press('Enter');
        await expect(page.getByText('Checked. Nothing new yet.')).toBeVisible();
        await expect.poll(read, SHOWN).toBe(true);
        expect(vaultDigest(root)).toEqual({});

        client = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
        const agent = client;
        const original = await splits.time(
          'record, until it is on the map',
          'simulated client',
          async () => {
            const saved = await record(agent);
            await expect(panel(page)).toHaveCount(0, SHOWN);
            // Drawn, and not only counted: its title is on the canvas.
            await expect.poll(() => drawnTitles(page), SHOWN).toContain('Exograph builds');
            return saved;
          },
        );
        for (const bar of bars) await expect(bar).toBeVisible();
        // The note is on the map, and the focus went on.
        await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeFocused();
        expect((await seen()).slice(1)).toEqual(['empty', 'first-write', 'none']);
        const beside = page.getByRole('complementary', { name: 'Exograph builds' });
        if (viewport.width < 768) {
          // Nothing covers the map until the person chooses the note, here in the tree.
          await expect(beside).toHaveCount(0);
          await page.screenshot({ path: info.outputPath('first-note.png') });
          await tabTo(page, page.getByRole('button', { name: 'Vaults' }));
          await page.keyboard.press('Enter');
          const row = page.getByRole('treeitem', { name: /^Exograph builds, / });
          await tabTo(page, page.getByRole('tree').first().locator('[tabindex="0"]'));
          await expect(async () => {
            await page.keyboard.press('ArrowDown');
            await expect(row).toBeFocused({ timeout: 100 });
          }).toPass({ timeout: 10_000 });
        }
        // Selected, with its line beside the map.
        await expect(page).toHaveURL(/[?&]note=builds\.md/, SHOWN);
        await expect(beside).toContainText(ORIGINAL, SHOWN);
        await expectAccessible(page, `the first note on ${device}`);
        if (viewport.width < 768) {
          // The panel is short here. It scrolls as one, with no second scroller inside it.
          const inner = await beside.evaluate(
            (panel) =>
              [...panel.querySelectorAll('*')].filter(
                (e) =>
                  /auto|scroll/.test(getComputedStyle(e).overflowY) &&
                  e.scrollHeight > e.clientHeight,
              ).length,
          );
          expect(inner).toBe(0);
          await tabTo(page, beside.getByRole('button', { name: 'New observation' }));
          await expect(beside.getByRole('button', { name: 'New observation' })).toBeInViewport({
            ratio: 1,
          });
        }
        if (viewport.width >= 768) {
          await page.screenshot({ path: info.outputPath('first-note.png') });
        }

        await splits.time('correct, until it is beside the map', 'simulated client', async () => {
          await correct(agent, original);
          await expect(beside).toContainText(CURRENT, SHOWN);
        });
        const recalled = await splits.time('restart and recall', 'simulated client', async () => {
          await client?.stop();
          client = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
          return recall(client);
        });
        expect(recalled).toEqual(RECALLED);
        stayed();

        // Opened again, it is a memory like any other.
        await open(page, ui, '/');
        await expect.poll(() => drawnTitles(page), SHOWN).toContain('Exograph builds');
        expect(await seen()).toEqual(['none']);
      } finally {
        await client?.stop();
        await ui?.stop();
        await splits.attach(info, page);
        removeRoot(root);
      }
    });

    test('made with a repository, it has the steps beside the code, until the first note', async ({
      page,
    }, info) => {
      const root = tempRoot('first-code');
      let client: StdioAgent | undefined;
      let ui: UiServer | undefined;
      try {
        const repository = makeRepository(root);
        run(['init', '--root', root, '--name', 'alice', '--no-clients', '--repo', repository]);
        syncWithRepositories(root);
        ui = await startUi(root, 'person:alice');
        const seen = await watchPanel(page);
        await watchCanvas(page);
        const listening = page.waitForResponse((r) => new URL(r.url()).pathname === '/api/events');
        await open(page, ui, '/');
        await expect(heading(page, EMPTY)).toBeVisible();
        await listening;
        const stayed = forbidReload(page);
        await expect(panel(page).getByRole('button', { name: 'Copy prompt' })).toBeVisible();
        // Hosted, whoever runs the server connects an assistant.
        if (info.project.name === 'local')
          await expect(panel(page).getByRole('link', { name: 'Open Setup' })).toBeVisible();
        await expect(
          panel(page).getByRole('link', { name: 'See a sample decision' }),
        ).toBeVisible();
        await expectAccessible(page, `the first steps beside a repository on ${device}`);
        await expectPanelFits(page);
        await page.screenshot({ path: info.outputPath('steps-with-code.png') });

        const phone = viewport.width < 768;
        if (!phone) {
          // The whole map is beside the steps, with the repository drawn on it.
          const box = async (at: Locator) => {
            const { x = 0, width = 0 } = (await at.boundingBox()) ?? {};
            return { left: x, right: x + width };
          };
          const map = await box(page.getByTestId('atlas-canvas'));
          const steps = await box(panel(page).locator('section').first());
          expect(map.right - map.left).toBeGreaterThan(300);
          expect(map.right).toBeLessThanOrEqual(steps.left + 1);
          await expect.poll(() => drawnTitles(page), SHOWN).toContain('tidepool');
        }

        // In a low window, and in one too narrow for both, the prompt can be copied at once.
        const windows = phone
          ? [{ width: 360, height: 640 }]
          : [
              { width: 1280, height: 650 },
              { width: 1100, height: 650 },
              { width: 1024, height: 700 },
            ];
        for (const size of windows) {
          await page.setViewportSize(size);
          for (const part of [
            panel(page).getByRole('button', { name: 'Copy prompt' }),
            panel(page).getByRole('textbox', { name: 'Prompt for your assistant' }),
          ]) {
            await expect.poll(() => inSight(part)).toBe(true);
          }
        }
        await page.setViewportSize(viewport);

        // Its code opens from the list, and the steps are as they were on the way back.
        await panel(page).getByRole('button', { name: 'Hide the steps' }).click();
        if (phone) await page.getByRole('button', { name: 'Repositories' }).click();
        const entry = page.getByRole('list', { name: /^Repositories/ }).getByRole('button');
        await entry.click();
        await expect(page.getByRole('navigation', { name: 'Code path' })).toBeVisible();
        await page.goBack();
        await expect(page.getByRole('navigation', { name: 'Code path' })).toBeHidden();
        const show = panel(page).getByRole('button', { name: 'Show how to save the first one' });
        await show.click();
        await expect(panel(page).getByRole('button', { name: 'Copy prompt' })).toBeVisible();
        expect(vaultDigest(root)).toEqual({});

        client = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
        await record(client);
        await expect(panel(page)).toHaveCount(0, SHOWN);
        // With the repository in it, a phone's map is too far out for the titles of notes.
        await expect
          .poll(() => drawnTitles(page), SHOWN)
          .toContain(phone ? '1 note' : 'Exograph builds');
        expect((await seen()).slice(1)).toEqual(['empty', 'first-write', 'none']);
        const beside = page.getByRole('complementary', { name: 'Exograph builds' });
        if (phone) await expect(beside).toHaveCount(0);
        else await expect(beside).toContainText(ORIGINAL, SHOWN);
        await page.screenshot({ path: info.outputPath('first-note-with-code.png') });
        stayed();
      } finally {
        await client?.stop();
        await ui?.stop();
        removeRoot(root);
      }
    });

    test('a memory that has notes is left as it is, and hidden notes never ask for a first one', async ({
      page,
      world,
    }) => {
      const files = vaultDigest(world.root);
      const seen = await watchPanel(page);
      await watchCanvas(page);
      const listed = page.waitForResponse((response) => listsVault(response.request()));
      await open(page, world.alice, '/atlas?vault=person%2Falice');
      await (await listed).finished();
      await expect.poll(() => drawnTitles(page), SHOWN).not.toEqual([]);
      expect(await seen()).toEqual(['none']);

      // Hidden by a filter.
      if (viewport.width < 768) await page.getByRole('button', { name: 'Vaults' }).click();
      const filters = page.getByRole('region', { name: 'Atlas filters' });
      const boxes = filters.getByRole('group', { name: 'Vault' }).getByRole('checkbox');
      for (const box of await boxes.all()) await box.uncheck();
      if (viewport.width < 768) await page.getByRole('button', { name: 'Vaults' }).click();
      await expect(heading(page, 'No notes match these filters')).toBeVisible();
      await expect(panel(page)).not.toContainText(SEEDING);
      await expectAccessible(page, `every note filtered out on ${device}`);
      const clear = panel(page).getByRole('button', { name: 'Clear filters' });
      await clear.focus();
      await page.keyboard.press('Enter');
      await expect(panel(page)).toHaveCount(0);
      await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeFocused();

      // On a date before all of them the server still lists the notes, without their lines.
      await open(page, world.alice, '/atlas?as_of=2001-01-01');
      await expect(page.getByText(/^Viewing lines valid on 2001-01-01\./)).toBeVisible();
      await expect(panel(page)).toHaveCount(0);
      expect(await seen()).toEqual(['none']);

      // A search that finds nothing says so, and no more.
      await open(page, world.alice, '/atlas?q=zyzzyva');
      await expect(page.getByText('No notes match “zyzzyva”')).toBeVisible();
      await expect(page.locator('#main')).not.toContainText(SEEDING);
      expect(await seen()).not.toContain('empty');
      expect(vaultDigest(world.root)).toEqual(files);
    });
  });
}
