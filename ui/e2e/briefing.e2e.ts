// The Briefing after a night of agent work (issue 695; design spec 8.9): the recap of the
// whole memory above the project. An evening's recap is marked as seen, two agents write
// through the real server, and the browser comes back ten hours later: only its clock is
// moved. eval/briefing/README.md asks the question (briefing-5).

import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Page } from '@playwright/test';

import {
  type UiServer,
  StdioAgent,
  answered,
  makeFixtureRoot,
  removeRoot,
  startUis,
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

test.describe('the briefing after a night of agent work', () => {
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

      await sleep(page, night);
      await page.reload();
      const whole = async () => {
        await expect(recap(page)).toContainText(/Complete: every agent write and every note/);
        expect(await counts(page)).toEqual(['1', '4', '2', '2']);
        await expect(recap(page).getByRole('article')).toHaveCount(3);
      };
      await whole();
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
