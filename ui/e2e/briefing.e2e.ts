// The Briefing after a night of agent work (issue 695; design spec 8.9): the recap of the
// whole memory above the project. An evening's recap is marked as seen, two agents write
// through the real server, and the browser comes back ten hours later: only its clock is
// moved. eval/briefing/README.md asks the question (briefing-5).
//
// Below it, the two optional parts under the recap (issue 702; briefing-6 and briefing-7):
// something older worth a look, and the private review with its public picture. They run over
// the invented Tern ferry of ../src/briefing/discover/fixture/root, on the day of its story.

import { cpSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Locator, Page } from '@playwright/test';

import {
  type UiServer,
  StdioAgent,
  answered,
  makeFixtureRoot,
  REPO,
  removeRoot,
  run,
  startUi,
  startUis,
  sync,
  tempRoot,
} from './support/exograph.ts';
import { expect, expectAccessible, newContext, open, recordApi, test } from './support/test.ts';

const SCOUT = 'agent:alice-assistant';
const LEDGER = 'agent:bob-assistant';
const NIGHT_MS = 10 * 3_600_000;

/** What the agents write overnight, each line found by its words. */
const LINES = {
  scout: 'The canary stage waits for the on-call engineer',
  ledger: 'A blocked canary costs the finance team one report',
  runbook: 'Roll back a canary with the previous image',
  secret: 'Kestrelquill offered a second discount',
} as const;

interface Night {
  root: string;
  alice: UiServer;
  bob: UiServer;
}

async function withNight(name: string, run: (night: Night) => Promise<void>) {
  const root = makeFixtureRoot(name, { atlasNotes: 48 });
  let servers: UiServer[] = [];
  try {
    servers = await startUis(root, ['person:alice', 'person:bob']);
    const [alice, bob] = servers;
    if (!alice || !bob) throw new Error('a server for each person');
    await run({ root, alice, bob });
  } finally {
    await Promise.all(servers.map((server) => server.stop()));
    removeRoot(root);
  }
}

const line = (text: string, provenance = 'inferred') => ({
  category: 'fact',
  text,
  provenance,
  sources: [{ title: 'Release notes' }],
});

/**
 * Two agents at work: both write to one new note of the handbook, one adds to an old note
 * of alice's own and links the new one. Returns once alice's server has indexed it all.
 */
async function overnight({ root, alice }: Night) {
  const note = 'handbook/canary.md';
  const scout = await StdioAgent.start(root, SCOUT, 'person:alice');
  const ledger = await StdioAgent.start(root, LEDGER, 'person:bob');
  const append = async (agent: StdioAgent, args: Record<string, unknown>) => {
    const answer = await agent.call('note_append', args);
    expect(answered(answer), JSON.stringify(answer)).toBe(true);
  };
  try {
    await append(scout, {
      vault: 'org',
      note,
      title: 'Canary releases',
      observations: [line(LINES.scout), line(LINES.runbook)],
      relations: [{ type: 'relates_to', target: 'Deploy policy' }],
    });
    const { body } = await alice.api('read', { vault: 'org', note, verbosity: 'detailed' });
    const read = body as { loc?: { checksum?: string }; checksum?: string };
    await append(ledger, {
      vault: 'org',
      note,
      expected_checksum: read.loc?.checksum ?? read.checksum,
      observations: [line(LINES.ledger)],
    });
    const { body: old } = await alice.api('read', {
      vault: 'person/alice',
      note: 'vendor-shortlist.md',
    });
    const shortlist = old as { loc?: { checksum?: string }; checksum?: string };
    await append(scout, {
      vault: 'person/alice',
      note: 'vendor-shortlist.md',
      expected_checksum: shortlist.loc?.checksum ?? shortlist.checksum,
      observations: [
        {
          category: 'fact',
          text: LINES.secret,
          provenance: 'inferred',
          sources: [{ title: 'Vendor call 2026-12-04' }],
        },
      ],
    });
  } finally {
    await Promise.all([scout.stop(), ledger.stop()]);
  }
  await expect
    .poll(
      async () => {
        const { body } = await alice.get('activity');
        const graph = await alice.get('graph', { vault: 'org' });
        return [
          Object.values(LINES).filter((words) => JSON.stringify(body).includes(words)).length,
          JSON.stringify(graph.body).includes(note),
        ];
      },
      { timeout: 60_000 },
    )
    .toEqual([4, true]);
}

const recap = (page: Page) => page.getByRole('region', { name: 'While you were away' });
const button = (page: Page, name: string) => recap(page).getByRole('button', { name, exact: true });

/** The four counts, in the order shown. */
const counts = (page: Page) => recap(page).locator('dl').first().locator('dt + dd').allInnerTexts();

/** A label can wrap between words, but each word must fit on one line inside its tile. */
async function expectWholeWords(page: Page) {
  const tiles = recap(page).locator('dl').first();
  const viewport = page.viewportSize();
  const widths = [320, 360, 390, 683, 767, 768, 800, 820, 834, 844, 900, 932, 1000, 1440];
  // Words stay whole at smaller, default, and larger browser root font sizes.
  for (const font of ['', '14px', '20px', '24px']) {
    await page.evaluate((size) => {
      document.documentElement.style.fontSize = size;
    }, font);
    for (const width of widths) {
      await page.setViewportSize({ width, height: 1180 });
      const broken = await tiles.evaluate((list) => {
        const problems: string[] = [];
        if (list.querySelectorAll('dt + dd').length !== 4) problems.push('missing tile');
        const range = document.createRange();
        for (const field of list.querySelectorAll('dt, dd')) {
          const text = field.firstChild;
          const tile = field.parentElement?.getBoundingClientRect();
          if (!(text instanceof Text) || !text.data.trim() || !tile) return ['missing tile text'];
          const box = field.getBoundingClientRect();
          for (const { 0: word, index } of text.data.matchAll(/\S+/g)) {
            range.setStart(text, index);
            range.setEnd(text, index + word.length);
            const [rect, second] = range.getClientRects();
            if (
              !rect ||
              second ||
              rect.left < Math.max(box.left, tile.left) ||
              rect.right > Math.min(box.right, tile.right)
            )
              problems.push(word);
          }
        }
        return problems;
      });
      expect.soft(broken, `recap at ${String(width)}px, root ${font || 'default'}`).toEqual([]);
    }
  }
  await page.evaluate(() => document.documentElement.style.removeProperty('font-size'));
  if (viewport) await page.setViewportSize(viewport);
}

/** Alice marks the evening's recap as seen; the agents work; ten hours pass. */
async function sleep(page: Page, night: Night) {
  await open(page, night.alice, '/briefing');
  await button(page, 'Mark as seen').click();
  await expect(recap(page).getByText(/^Marked as seen\./)).toBeFocused();
  // Activity gives a write's time to the second: the first one is in the next second.
  await page.waitForTimeout(1100);
  await overnight(night);
  await page.clock.setSystemTime(Date.now() + NIGHT_MS);
}

/** Whether nothing of the page was scrolled out of its width. */
const spills = (page: Page) =>
  page.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth);

/** Every part is in the window from its top to its bottom, with nothing over it. */
async function inSight(where: string, parts: Record<string, Locator>) {
  for (const [name, part] of Object.entries(parts)) {
    const seen = await part.evaluate((element) => {
      const { left, width, top, bottom } = element.getBoundingClientRect();
      return [top + 1, (top + bottom) / 2, bottom - 1].map(
        (y) => document.elementFromPoint(left + width / 2, y) === element,
      );
    });
    expect(seen, `${name} at ${where}: its top, middle and bottom`).toEqual([true, true, true]);
  }
}

test.describe('the briefing after a night of agent work', () => {
  test('scrolling to the end of Briefing and Activity leaves the shell in place', async ({
    page,
  }) => {
    await withNight('briefing-scroll', async (night) => {
      await sleep(page, night);
      for (const [path, list, count] of [
        ['/briefing', recap(page), 3],
        ['/activity', page.getByRole('list', { name: 'Agent writes' }), 5],
      ] as const) {
        await open(page, night.alice, path);
        await expect(list.getByRole('article')).toHaveCount(count);
        for (const viewport of [
          { width: 1366, height: 768 },
          { width: 390, height: 844 },
          { width: 844, height: 390 },
          { width: 800, height: 360 },
        ]) {
          await page.setViewportSize(viewport);
          const where = `${path} at ${String(viewport.width)}x${String(viewport.height)}`;
          const main = page.getByRole('main');
          const scrolled = await main.evaluate((el) => {
            el.scrollTop = el.scrollHeight;
            return el.scrollTop;
          });
          expect(scrolled, where).toBeGreaterThan(0);
          // Even at the end of the list there must be no outer page to scroll.
          expect(await page.evaluate(() => document.documentElement.scrollHeight), where).toBe(
            viewport.height,
          );
          const box = await main.boundingBox();
          expect(box, where).not.toBeNull();
          if (box) {
            await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
            await page.mouse.wheel(0, 600);
            await page.evaluate(
              () =>
                new Promise<void>((resolve) => {
                  requestAnimationFrame(() => {
                    requestAnimationFrame(() => {
                      resolve();
                    });
                  });
                }),
            );
          }
          expect(await page.evaluate(() => window.scrollY), where).toBe(0);
          expect(
            await page.getByRole('banner').evaluate((el) => el.getBoundingClientRect().top),
            where,
          ).toBe(0);
          if (viewport.width >= 768 && viewport.height < 480) {
            const sidebar = page
              .locator('aside')
              .filter({ has: page.getByRole('navigation', { name: 'Views' }) });
            const sidebarBox = await sidebar.boundingBox();
            expect(sidebarBox, where).not.toBeNull();
            if (sidebarBox) {
              await page.mouse.move(
                sidebarBox.x + sidebarBox.width / 2,
                sidebarBox.y + sidebarBox.height / 2,
              );
              await page.mouse.wheel(0, 600);
            }
            await expect
              .poll(
                () =>
                  sidebar.evaluate(
                    (aside) =>
                      aside.scrollTop > 0 &&
                      aside.scrollTop + aside.clientHeight >= aside.scrollHeight - 1,
                  ),
                { message: `${where} sidebar scrolls to its end on wheel` },
              )
              .toBe(true);
            const sidebarScroll = await sidebar.evaluate((aside) => {
              const lastLink = aside.querySelector('nav a:last-of-type')?.getBoundingClientRect();
              const footer = aside.querySelector('p')?.getBoundingClientRect();
              const asideBox = aside.getBoundingClientRect();
              return {
                clientHeight: aside.clientHeight,
                scrollHeight: aside.scrollHeight,
                lastLinkVisible:
                  lastLink !== undefined &&
                  lastLink.top >= asideBox.top &&
                  lastLink.bottom <= asideBox.bottom + 1,
                footerVisible:
                  footer !== undefined &&
                  footer.top >= asideBox.top &&
                  footer.bottom <= asideBox.bottom + 1,
              };
            });
            expect(sidebarScroll.clientHeight, where).toBe(viewport.height);
            expect(sidebarScroll.scrollHeight, where).toBeGreaterThan(viewport.height);
            expect(sidebarScroll.lastLinkVisible, where).toBe(true);
            expect(sidebarScroll.footerVisible, where).toBe(true);
            expect(await page.evaluate(() => document.documentElement.scrollHeight), where).toBe(
              viewport.height,
            );
            expect(
              await page.getByRole('banner').evaluate((el) => el.getBoundingClientRect().top),
              where,
            ).toBe(0);
            await sidebar.evaluate((aside) => {
              aside.scrollTop = 0;
            });
          }
        }
        await page.setViewportSize({ width: 844, height: 390 });
        await expectAccessible(page, `${path} at 844x390`);
      }
    });
  });

  test('says what changed and by whom, plays it, leads to the source, and waits to be marked as seen', async ({
    page,
  }) => {
    await withNight('briefing', async (night) => {
      // The Atlas stays where the app opens; the Briefing is beside it.
      await open(page, night.alice, '/');
      await expect(page).toHaveURL(/\/atlas/);
      await page
        .getByRole('navigation', { name: 'Views' })
        .getByRole('link', { name: 'Briefing' })
        .click();
      await expect(page.getByRole('heading', { level: 1, name: 'Briefing' })).toBeFocused();
      // A first visit: a day of writes, and nothing old passed off as new.
      await expect(recap(page)).toContainText('The 24 hours up to');
      expect(await counts(page)).toEqual(['Unknown', '3', 'Unknown', '1']);
      await expectWholeWords(page);

      await sleep(page, night);
      await page.reload();
      const whole = async () => {
        await expect(recap(page)).toContainText(/Complete: every agent write and every note/);
        expect(await counts(page)).toEqual(['1', '4', '2', '2']);
        await expect(recap(page).getByRole('article')).toHaveCount(3);
      };
      await whole();
      await expectWholeWords(page);
      for (const [who, words] of [
        [SCOUT, LINES.scout],
        [LEDGER, LINES.ledger],
      ] as const) {
        await expect(
          recap(page).getByRole('article', { name: `${who} wrote to Canary releases` }),
        ).toContainText(words);
      }
      await expect(recap(page)).toContainText('Canary releases → Deploy policy');

      // Left in the middle of the replay, then reloaded: the whole night is still there.
      await button(page, 'Watch your brain grow').click();
      await expect(recap(page).getByText(/^Burst 1 of /)).toBeVisible();
      await expect(button(page, 'Pause')).toBeVisible();
      await page.keyboard.press('g');
      await page.keyboard.press('a');
      await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeVisible();
      await page.goBack();
      await whole();
      await page.reload();
      await whole();

      // To the end, again, and away.
      await button(page, 'Watch your brain grow').click();
      await button(page, 'Skip to end').click();
      await expect(recap(page).getByText('After the changes')).toBeVisible();
      await button(page, 'Replay').click();
      await expect(recap(page).getByText('After the changes')).toBeHidden();
      await button(page, 'Skip the replay').click();
      await expect(recap(page).getByRole('slider')).toHaveCount(0);

      // The source of a line, and back.
      await recap(page)
        .getByRole('link', { name: `Inspect source: ${LINES.ledger}` })
        .click();
      await expect(page).toHaveURL(/\/inspect\?vault=org&note=handbook%2Fcanary\.md&line=/);
      await expect(page.getByRole('option', { selected: true })).toContainText(LINES.ledger);
      await page.goBack();
      await whole();

      // Only the button moves the start of the next one.
      await button(page, 'Mark as seen').click();
      await page.reload();
      await expect(recap(page)).toContainText('Nothing changed while you were away.');
      expect(await counts(page)).toEqual(['0', '0', '0', '0']);
      await expect(button(page, 'Watch your brain grow')).toHaveCount(0);
    });
  });

  test('brings the replay into view while it plays, on a phone and on a laptop', async ({
    page,
  }) => {
    await withNight('briefing-in-view', async (night) => {
      await sleep(page, night);
      for (const [width, height] of [
        [360, 640],
        [390, 844],
        [1280, 720],
        [1440, 900],
      ] as const) {
        const where = `${String(width)} x ${String(height)}`;
        const parts = {
          picture: recap(page).locator('canvas'),
          // There is a Pause only while it plays.
          pause: button(page, 'Pause'),
          // The last of the controls, where the window has room for all of them.
          ...(height > 640 ? { speed: recap(page).getByLabel('Speed') } : {}),
        };
        await page.setViewportSize({ width, height });
        await page.reload();
        await button(page, 'Watch your brain grow').click();
        await expect(recap(page).getByText(/^Burst 1 of /)).toBeVisible();
        await inSight(where, parts);
        // The same from the top of the page again.
        await button(page, 'Skip to end').click();
        await page.locator('#main').evaluate((main) => {
          main.scrollTop = 0;
        });
        await button(page, 'Replay').click();
        await expect(recap(page).getByText(/^Burst 1 of /)).toBeVisible();
        await inSight(`${where}, again`, parts);
        expect(await spills(page), `nothing spills at ${where}`).toBe(false);
      }
    });
  });

  test('works by keyboard with motion reduced, on a phone and in both themes', async ({
    browser,
  }) => {
    await withNight('briefing-keys', async (night) => {
      const context = await newContext(browser, { reducedMotion: 'reduce' });
      const page = await context.newPage();
      await sleep(page, night);
      await page.reload();
      await button(page, 'Watch your brain grow').focus();
      await page.keyboard.press('Enter');
      // It opens on the outcome and stays there until it is asked to go on.
      const slider = recap(page).getByRole('slider', { name: 'Position in the recap' });
      await expect(slider).toHaveAttribute('aria-valuetext', /After the changes/);
      const canvas = recap(page).locator('canvas');
      await inSight('1280 x 720', { picture: canvas, play: button(page, 'Play') });
      const picture = () => canvas.evaluate((map: HTMLCanvasElement) => map.toDataURL());
      const outcome = await picture();
      await page.waitForTimeout(500);
      expect(await picture()).toBe(outcome);
      // By keys alone: back to before the night, on to its first burst, away again.
      await slider.focus();
      await page.keyboard.press('Home');
      await expect(slider).toHaveAttribute('aria-valuetext', /Before the changes/);
      expect(await picture()).not.toBe(outcome);
      await page.keyboard.press('ArrowRight');
      await expect(slider).toHaveAttribute('aria-valuetext', /Burst 1 of /);
      await expect(recap(page).getByRole('heading', { name: 'In words' })).toBeVisible();
      for (const [theme, width] of [
        ['light', 1440],
        ['dark', 390],
      ] as const) {
        await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
        await page.setViewportSize({ width, height: 844 });
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
        expect(await spills(page), `nothing spills at ${String(width)}`).toBe(false);
        await expectAccessible(page, `/briefing with the replay (${theme}, ${String(width)})`);
      }
      await button(page, 'Skip the replay').focus();
      await page.keyboard.press('Enter');
      await expect(button(page, 'Watch your brain grow')).toBeFocused();
      await context.close();
    });
  });

  test('shows a person only the night of the vaults they read, and lets go of one that is taken away', async ({
    page,
    browser,
  }) => {
    await withNight('briefing-access', async (night) => {
      await sleep(page, night);
      await page.reload();
      await expect(recap(page)).toContainText(LINES.secret);
      expect((await counts(page))[1]).toBe('4');

      // Bob reads the handbook and not alice's own vault: her night is not in his answers.
      const context = await newContext(browser, {});
      const his = await context.newPage();
      const answers = recordApi(his);
      await open(his, night.bob, '/briefing');
      await expect(recap(his)).toContainText(LINES.scout);
      await expect(recap(his).getByRole('article')).toHaveCount(3);
      expect(await recap(his).innerText()).not.toMatch(
        /person\/alice|team\/platform|kestrelquill/i,
      );
      for (const { url, body } of await answers.answers()) {
        expect(body, url).not.toMatch(/person\/alice|team\/platform|kestrelquill/i);
      }
      await context.close();

      // Alice leaves the platform team while her recap is open. Coming back to the window
      // is enough: the vault goes, and the recap's start stays.
      await button(page, 'Watch your brain grow').click();
      await expect(page.getByRole('link', { name: 'team/platform' })).toBeVisible();
      const config = join(night.root, 'exograph.toml');
      const before = readFileSync(config, 'utf8');
      const after = before.replace('teams = ["platform"]', 'teams = []');
      expect(after).not.toBe(before);
      writeFileSync(config, after);
      await expect
        .poll(async () => JSON.stringify((await night.alice.get('session')).body), {
          timeout: 30_000,
        })
        .not.toContain('team/platform');
      await page.evaluate(() => window.dispatchEvent(new Event('focus')));
      await expect(recap(page)).toContainText('The vaults you can read have changed since then');
      await expect(recap(page)).toContainText('the last recap you marked as seen');
      await expect(page.getByRole('main')).not.toContainText('team/platform');
      expect(await counts(page)).toEqual(['Unknown', '4', 'Unknown', '2']);
    });
  });
});

const THURSDAY = 'Kestrel launches on Thursday 2027-06-03.';
const FRIDAY = 'Kestrel launches on Friday 2027-06-04.';
const TWELVE = 'Kestrel carries twelve passengers.';
const TEN = 'Kestrel carries ten passengers.';

test('a decision corrected while the person was away says so, with the correction beside it', async ({
  page,
}) => {
  const root = tempRoot('briefing-corrected');
  let ui: UiServer | undefined;
  let agent: StdioAgent | undefined;
  try {
    run(['init', '--root', root, '--name', 'alice', '--no-clients']);
    ui = await startUi(root, 'person:alice');
    const server = ui;
    agent = await StdioAgent.start(root, 'agent:claude-code', 'person:alice');
    const said = { provenance: 'stated', unsourced: 'launch call' };
    const vault = 'person/alice';
    const read = async (note: string) =>
      (await server.api('read', { vault, note, verbosity: 'detailed' })).body as {
        loc: { checksum: string };
        text: string;
        lines: { loc: { line_id: string; lines: [number, number] } }[];
      };
    /** The id of the line of `note` that holds `words`, once the server has indexed it. */
    const idOf = async (note: string, words: string) => {
      let id: string | undefined;
      await expect(async () => {
        const { text, lines } = await read(note);
        const number = text.split('\n').findIndex((raw) => raw.includes(words)) + 1;
        id = lines.find(({ loc }) => loc.lines[0] === number)?.loc.line_id;
        expect(id).toBeDefined();
      }).toPass({ timeout: 60_000 });
      return id ?? '';
    };
    const append = async (args: Record<string, unknown>) => {
      const answer = await agent?.call('note_append', { vault, ...args });
      expect(answered(answer), JSON.stringify(answer)).toBe(true);
    };

    // The assistant writes a decision, four other notes, and then its correction.
    await append({
      note: 'kestrel.md',
      title: 'Kestrel',
      observations: [
        { ...said, category: 'decision', text: THURSDAY },
        { ...said, category: 'decision', text: TWELVE },
      ],
    });
    for (const other of ['Osprey', 'Heron', 'Plover', 'Curlew'])
      await append({
        note: `${other.toLowerCase()}.md`,
        title: other,
        observations: [{ ...said, category: 'fact', text: `${other} is in the dock.` }],
      });
    const [thursday, twelve] = [
      await idOf('kestrel.md', THURSDAY),
      await idOf('kestrel.md', TWELVE),
    ];
    const replacing = async (text: string, id: string) => ({
      note: 'kestrel.md',
      expected_checksum: (await read('kestrel.md')).loc.checksum,
      observations: [
        { ...said, category: 'supersedes', text: `${text} Replaces [[Kestrel#^${id}]]` },
      ],
    });
    await append(await replacing(FRIDAY, thursday));
    const friday = await idOf('kestrel.md', FRIDAY);
    // Alice corrects the other line herself: no agent wrote that, so no write lists it.
    const hers = await server.api('note_append', {
      vault,
      ...(await replacing(TEN, twelve)),
    });
    expect(hers.status, JSON.stringify(hers.body)).toBe(200);
    await idOf('kestrel.md', TEN);

    for (const [width, height] of [
      [1440, 900],
      [390, 844],
    ] as const) {
      await page.setViewportSize({ width, height });
      await open(page, server, '/briefing');
      const writes = recap(page).getByRole('article');
      await expect(writes).toHaveCount(5);
      await expect(button(page, 'Show 1 more: Agent writes')).toBeVisible();
      const first = writes.first();
      for (const [old, now] of [
        [THURSDAY, FRIDAY],
        [TWELVE, TEN],
      ] as const) {
        const row = first
          .getByRole('listitem')
          .filter({ has: page.getByRole('link', { name: `Inspect source: ${old}` }) });
        await expect(row.getByText('superseded', { exact: true })).toBeVisible();
        await expect(row.getByText(now)).toBeVisible();
      }
      // The four lines that still hold carry no mark.
      await expect(recap(page).locator('[data-mark="superseded"]')).toHaveCount(2);
      expect(await spills(page), `nothing spills at ${String(width)}`).toBe(false);
      await expectAccessible(page, `/briefing with a replaced line (${String(width)})`);
      await first.getByRole('link', { name: `Open replacement: ${FRIDAY}` }).click();
      await expect(page).toHaveURL(new RegExp(`/inspect\\?.*note=kestrel\\.md&line=${friday}$`));
      await expect(page.getByRole('option', { selected: true })).toContainText(FRIDAY);
    }
  } finally {
    await agent?.stop();
    await ui?.stop();
    removeRoot(root);
  }
});

const FERRY = join(REPO, 'ui/src/briefing/discover/fixture/root');
const OLDER = 'No boat waits at the east quay in the two hours around low water';
const SAILING = 'The last winter sailing leaves the east quay at 18:30';

/** Every file of the vaults with its text: what a write would change. */
function vaultFiles(root: string): Record<string, string> {
  const vaults = join(root, 'vaults');
  return Object.fromEntries(
    readdirSync(vaults, { recursive: true, encoding: 'utf8' })
      .filter((path) => path.endsWith('.md'))
      .sort()
      .map((path) => [path, readFileSync(join(vaults, path), 'utf8')]),
  );
}

/** The ferry's vault beside an empty `org`, with notes enough for a public picture. */
async function withFerry(name: string, run: (root: string, alice: UiServer) => Promise<void>) {
  const root = tempRoot(name);
  const servers: UiServer[] = [];
  try {
    cpSync(FERRY, root, { recursive: true });
    mkdirSync(join(root, 'vaults/org'), { recursive: true });
    const stores = join(root, 'vaults/team/tern/stores');
    mkdirSync(stores);
    for (const thing of ['Ropes', 'Flares', 'Paint', 'Blankets']) {
      writeFileSync(
        join(stores, `${thing.toLowerCase()}.md`),
        `---\ntitle: ${thing}\ntype: note\n---\n# ${thing}\n\n## Observations\n\n- [fact] ${thing} are counted in May #stated (by:alice 2025-05-05) (unsourced - owner fiat, stores 2025-05-05) (2025-05-05)\n`,
      );
    }
    sync(root);
    servers.push(...(await startUis(root, ['person:alice'])));
    const [alice] = servers;
    if (!alice) throw new Error('a server for alice');
    const before = vaultFiles(root);
    await run(root, alice);
    expect(vaultFiles(root), 'no note was written').toEqual(before);
  } finally {
    await Promise.all(servers.map((server) => server.stop()));
    removeRoot(root);
  }
}

/** What the page sends that is no plain reading, and every file it hands to the browser. */
function watchOut(page: Page) {
  const sent: string[] = [];
  const origins = new Set<string>();
  page.on('request', (request) => {
    const { origin, pathname } = new URL(request.url());
    if (/^https?:/.test(origin)) origins.add(origin);
    if (request.method() !== 'GET' && !/^\/api\/(read|links|search|status)$/.test(pathname))
      sent.push(`${request.method()} ${pathname}`);
  });
  page.on('download', (download) => sent.push(`file ${download.suggestedFilename()}`));
  return { sent, origins };
}

const lookBack = (page: Page) => page.getByRole('region', { name: 'Look further back' });
const discoverButton = (page: Page) =>
  lookBack(page).getByRole('button', { name: 'Rediscover something older' });
const reviewButton = (page: Page) =>
  lookBack(page).getByRole('button', { name: 'Review a week or a year' });
const olderCard = (page: Page) =>
  page.getByRole('region', { name: 'An older line that may matter now' });
const ferryDay = (page: Page) => page.clock.setSystemTime(new Date('2026-12-10T12:00:00Z'));

test.describe('looking further back from the briefing', () => {
  test('goes from the sidebar through a discovery into the map and back, and leaves no card on another vault', async ({
    page,
  }) => {
    await withFerry('briefing-discover', async (_root, alice) => {
      const out = watchOut(page);
      await ferryDay(page);
      await open(page, alice, '/');
      await expect(page).toHaveURL(/\/atlas/);
      await page
        .getByRole('navigation', { name: 'Views' })
        .getByRole('link', { name: 'Briefing' })
        .click();
      await page.getByRole('link', { name: 'team/tern' }).click();
      // Nothing opens by itself, and the overnight summary stays the first thing to do.
      await expect(page.getByRole('heading', { level: 2 }).first()).toHaveText(
        'While you were away',
      );
      await expect(discoverButton(page)).toHaveAttribute('aria-expanded', 'false');
      await expect(olderCard(page)).toHaveCount(0);

      await discoverButton(page).click();
      await expect(olderCard(page)).toContainText(OLDER);
      await expect(olderCard(page)).toContainText(SAILING);
      // Its own map, step by step, and out of it again.
      await olderCard(page).getByRole('button', { name: 'Explore the connection' }).click();
      await expect(page.locator('[data-discover-journey]')).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(page.locator('[data-discover-journey]')).toHaveCount(0);
      await expect(
        olderCard(page).getByRole('button', { name: 'Explore the connection' }),
      ).toBeFocused();
      // The source, and back to the open card.
      await olderCard(page).getByRole('link', { name: 'Inspect “East quay”' }).click();
      await expect(page).toHaveURL(/\/inspect\?vault=team%2Ftern&note=quays%2Feast-quay\.md&line=/);
      await expect(page.getByRole('heading', { level: 1, name: 'Inspector' })).toBeVisible();
      await expect(page.getByRole('option', { selected: true })).toContainText(OLDER);
      await page.goBack();
      await expect(olderCard(page)).toContainText(OLDER);

      // One folder has no far note to join: its older line leads to the Atlas, and back.
      await page.getByLabel('Folder').selectOption('quays');
      const memory = page.getByRole('region', { name: 'A memory for today' });
      await expect(memory).toBeVisible();
      await expect(olderCard(page)).toHaveCount(0);
      const older = await memory.getByRole('heading', { level: 3 }).innerText();
      await memory.getByRole('button', { name: 'Show on map' }).click();
      await memory.getByRole('link', { name: 'Open on the Atlas' }).click();
      await expect(page.getByRole('heading', { level: 1, name: 'Atlas' })).toBeVisible();
      await expect(page).toHaveURL(/\/atlas\?vault=team%2Ftern&.*note=quays%2F/);
      await page.goBack();
      await expect(memory.getByRole('heading', { level: 3 })).toHaveText(older);

      // Another vault, with nothing in it: one quiet sentence, and no line of the ferry.
      await page.getByLabel('Vault').selectOption('org');
      await expect(memory).toHaveCount(0);
      await expect(lookBack(page)).toContainText('On a day without one, none is shown.');
      await expect(lookBack(page)).not.toContainText('Reading the project first');
      await expect(olderCard(page)).toHaveCount(0);
      // The heading of the two buttons is the only one.
      await expect(lookBack(page).getByRole('heading')).toHaveCount(1);
      await expect(lookBack(page)).not.toContainText(/quay|sailing/i);
      expect(out.sent).toEqual([]);
      expect([...out.origins]).toEqual([alice.origin]);
    });
  });

  test('shows the private recap, previews a public picture and cancels it by keyboard, and saves nothing', async ({
    browser,
  }) => {
    await withFerry('briefing-review', async (_root, alice) => {
      const context = await newContext(browser, { reducedMotion: 'reduce' });
      const page = await context.newPage();
      const out = watchOut(page);
      await ferryDay(page);
      await open(page, alice, '/briefing?vault=team%2Ftern');
      await expect(discoverButton(page)).toBeVisible();
      // From one button to the next, as the page has them.
      await discoverButton(page).focus();
      await page.keyboard.press('Tab');
      await expect(reviewButton(page)).toBeFocused();
      await page.keyboard.press('Enter');
      const part = lookBack(page);
      await expect(part.getByRole('heading', { name: 'Weekly recap' })).toBeVisible();
      await expect(part).toContainText(SAILING);
      await expect(reviewButton(page)).toBeFocused();
      const running = () =>
        page.evaluate(
          () => document.getAnimations().filter((one) => one.playState === 'running').length,
        );
      expect(await running(), 'nothing moves').toBe(0);
      for (const [theme, width] of [
        ['light', 1440],
        ['dark', 390],
      ] as const) {
        await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
        await page.setViewportSize({ width, height: 844 });
        await expect(page.locator('html')).toHaveAttribute('data-theme', theme);
        expect(await spills(page), `nothing spills at ${String(width)}`).toBe(false);
        await expectAccessible(page, `/briefing with the private recap (${theme})`);
      }

      const make = part.getByRole('button', { name: /public picture/ });
      await make.focus();
      await page.keyboard.press('Enter');
      await expect(part.getByRole('heading', { name: 'Make a public picture' })).toBeFocused();
      // Nothing is chosen, and the recap is off the page.
      const vault = part.getByRole('checkbox', { name: /^team\/tern/ });
      await expect(vault).not.toBeChecked();
      await expect(part).not.toContainText(SAILING);
      await expect(part.getByRole('checkbox', { name: /^org/ })).toHaveCount(0);
      // One picture of today: the size is that of the vault now.
      await vault.focus();
      await page.keyboard.press('Space');
      const approve = part.getByRole('button', { name: /^Approve these notes/ });
      await expect(approve).toBeEnabled();
      await approve.focus();
      await page.keyboard.press('Enter');
      const preview = part.getByRole('region', { name: 'This is all that others will see' });
      await expect(preview).toBeVisible();
      await expect(part.getByRole('button', { name: 'Save to this device' })).toBeEnabled();
      // What becomes public names nothing of the vault.
      expect(await preview.innerText()).not.toMatch(/tern|quay|sailing|alice|2026/i);
      await expectAccessible(page, '/briefing with the preview of a public picture');
      await part.getByRole('button', { name: 'Discard the preview' }).focus();
      await page.keyboard.press('Enter');
      await expect(preview).toHaveCount(0);
      await part.getByRole('button', { name: 'Back to the recap' }).focus();
      await page.keyboard.press('Enter');
      await expect(make).toBeFocused();
      await expect(part).toContainText(SAILING);
      await reviewButton(page).focus();
      await page.keyboard.press('Space');
      await expect(part.getByRole('heading', { name: 'Weekly recap' })).toHaveCount(0);
      expect(out.sent).toEqual([]);
      expect([...out.origins]).toEqual([alice.origin]);
      await context.close();
    });
  });

  test('shows at once that a part is opening, however long its code takes', async ({ page }) => {
    await withFerry('briefing-opening', async (_root, alice) => {
      await ferryDay(page);
      await open(page, alice, '/briefing?vault=team%2Ftern');
      const opening = lookBack(page).getByRole('status').filter({ hasText: 'Opening' });
      for (const [button, code, shown] of [
        [discoverButton(page), /\/DailyDiscovery-[^/]*\.js$/, olderCard(page)],
        [
          reviewButton(page),
          /\/PrivateReview-[^/]*\.js$/,
          lookBack(page).getByRole('heading', { name: 'Weekly recap' }),
        ],
      ] as const) {
        // Its code comes only when the test lets it.
        let arrive = () => {};
        const arrived = new Promise<void>((resolve) => {
          arrive = resolve;
        });
        await page.route(code, async (route) => {
          await arrived;
          await route.continue();
        });
        const asked = page.waitForRequest(code);
        await button.click();
        await asked;
        await expect(button).toHaveAttribute('aria-expanded', 'true');
        await expect(button).toBeFocused();
        await expect(opening).toBeVisible();
        await expect(shown).toHaveCount(0);
        await expectAccessible(page, '/briefing while a part is opening');
        arrive();
        await expect(shown).toBeVisible();
        await expect(opening).toHaveCount(0);
        await expect(button).toHaveAttribute('aria-expanded', 'true');
      }
    });
  });

  test('takes both parts away when the vault is taken away, also under an open preview', async ({
    page,
  }) => {
    await withFerry('briefing-ends', async (root, alice) => {
      await ferryDay(page);
      await open(page, alice, '/briefing?vault=team%2Ftern&show=discover');
      await expect(olderCard(page)).toContainText(OLDER);
      const other = await page.context().newPage();
      await ferryDay(other);
      await open(other, alice, '/briefing?vault=team%2Ftern&show=review');
      const part = lookBack(other);
      await expect(part).toContainText(SAILING);
      await part.getByRole('button', { name: /public picture/ }).click();
      await part.getByRole('checkbox', { name: /^team\/tern/ }).check();
      await part.getByRole('button', { name: /^Approve these notes/ }).click();
      await expect(part.getByRole('button', { name: 'Save to this device' })).toBeEnabled();

      const config = join(root, 'exograph.toml');
      writeFileSync(config, readFileSync(config, 'utf8').replace('teams = ["tern"]', 'teams = []'));
      await expect
        .poll(async () => JSON.stringify((await alice.get('session')).body), { timeout: 30_000 })
        .not.toContain('team/tern');
      for (const open of [page, other]) {
        await open.evaluate(() => window.dispatchEvent(new Event('focus')));
        await expect(lookBack(open)).toHaveCount(0);
        await expect(open.getByRole('main')).not.toContainText(/quay|sailing/i);
      }
      await expect(other.getByRole('button', { name: 'Save to this device' })).toHaveCount(0);
    });
  });
});
