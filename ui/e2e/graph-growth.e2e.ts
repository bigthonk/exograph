// One night, one root, real identities and writes (#703). Only the morning browser
// clock moves. The invoice confirms the renewal month. Alice corrects the notice period.
import { appendFileSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Locator, Page } from '@playwright/test';

import { authorRecord, noteLines, stampOf, vaultDigest } from './support/disk.ts';
import {
  answered,
  makeFixtureRoot,
  removeRoot,
  startUis,
  StdioAgent,
  sync,
  type UiServer,
} from './support/exograph.ts';
import { expect, newContext, open, recordApi, test } from './support/classic.ts';
import { AI_LINES, ALICE_SECRETS } from './support/vaults.ts';

const vault = 'person/alice';
const shortlist = 'vendor-shortlist.md';
const claim = 'Kestrelquill renews in March';
const support = 'The invoice confirms March';
const estimate = 'Give notice ten days before renewal';
const correction = 'Give notice thirty days before renewal';
const old = 'Procurement must sign any change of notice';
const project = '?vault=person%2Falice';

function seed(root: string) {
  appendFileSync(join(root, 'exograph.toml'), '\n[agents.checker]\nowner = "person:alice"\n');
  const dir = join(root, 'vaults', vault);
  for (const [title, text] of [
    ['Invoice', 'March is the next renewal date.'],
    ['Terms', 'Procurement signed a thirty day notice period.'],
  ] as const) {
    writeFileSync(
      join(dir, 'sources', title + '.md'),
      `---\ntitle: ${title}\ntype: source\n---\n# ${title}\n\n${text}\n`,
    );
  }
  // A source shared by an old decision and the correction, and enough earlier
  // notes for the smallest public band. No direct link to the old decision.
  for (let i = 0; i < 9; i++) {
    const title = i ? `Contract ${i}` : 'Notice policy';
    const line = i
      ? `[fact] File ${i} is closed #stated (unsourced - archive)`
      : `[decision] ${old} #stated (by:alice 2025-01-10) src:[[Terms]]`;
    writeFileSync(
      join(dir, `record-${i}.md`),
      `---\ntitle: ${title}\ntype: note\n---\n# ${title}\n\n## Observations\n\n- ${line} (2025-01-10)\n`,
    );
  }
  sync(root);
}

async function call(agent: StdioAgent, tool: string, args: object) {
  const { result } = (await agent.call(tool, { vault, ...args })) as {
    result: { isError?: boolean; content: { text: string }[] };
  };
  const text = result.content[0]?.text ?? '';
  expect(result.isError, text).not.toBe(true);
  return JSON.parse(text) as { written?: { line_id: string }[]; loc?: { checksum: string } };
}

function observation(text: string, title: string, category = 'fact') {
  return { category, text, provenance: 'inferred', sources: [{ title }] };
}

const button = (where: Page | Locator, name: string) =>
  where.getByRole('button', { name, exact: true });
const recap = (page: Page) => page.getByRole('region', { name: 'While you were away' });
const live = (page: Page) => page.getByRole('button', { name: /^Live: / });

// Use the real tab order inside each open surface, before navigation or closing
// it can hide an overflow. A programmatic press alone could reach a clipped control.
async function tabTo(page: Page, panel: Locator, control: Locator) {
  await expect(control).toBeVisible();
  await expect
    .poll(
      async () => {
        await page.keyboard.press('Tab');
        return control.evaluate((el) => document.activeElement === el);
      },
      { intervals: [30], timeout: 5000 },
    )
    .toBe(true);
  await expect(control).toBeInViewport({ ratio: 0.99 });
  expect(
    await control.evaluate((el) => {
      const { left, top, width, height } = el.getBoundingClientRect();
      return el.contains(document.elementFromPoint(left + width / 2, top + height / 2));
    }),
    'the focused control is uncovered at its centre',
  ).toBe(true);
  expect(
    await panel.evaluate((el) => {
      const box = el.getBoundingClientRect();
      return (
        box.left >= 0 &&
        box.right <= innerWidth &&
        el.scrollWidth <= el.clientWidth &&
        document.documentElement.scrollWidth <= innerWidth
      );
    }),
    'the open panel fits the phone',
  ).toBe(true);
}

async function night(page: Page, root: string, alice: UiServer) {
  await open(page, alice, '/briefing');
  await button(recap(page), 'Mark as seen').press('Enter');
  await expect(recap(page)).toContainText('Marked as seen.');
  await open(page, alice, '/atlas' + project);
  const toggle = button(page, 'Live firing');
  await expect(toggle).toHaveAttribute('aria-pressed', 'false');
  await toggle.press('Enter');
  await expect(toggle).toHaveAttribute('aria-pressed', 'true');
  await expect(live(page)).toHaveText('Live: no recent agent');
  await expect(page.getByRole('button', { name: /preview growth/i })).toHaveCount(0);
  // Activity stamps have one-second resolution. Leave the baseline second.
  await page.waitForTimeout(1100);
  const writer = await StdioAgent.start(root, 'agent:alice-assistant', 'person:alice');
  const checker = await StdioAgent.start(root, 'agent:checker', 'person:alice');
  try {
    const read = await call(writer, 'read', { note: shortlist, verbosity: 'detailed' });
    await call(writer, 'note_append', {
      note: shortlist,
      expected_checksum: read.loc?.checksum,
      observations: [observation(estimate, 'Terms')],
    });
    const note = 'renewal.md';
    const result = await call(writer, 'note_append', {
      note,
      title: 'Renewal date',
      observations: [observation(claim, 'Vendor call 2026-12-04')],
      relations: [{ type: 'relates_to', target: 'Alice vendors' }],
    });
    const id = result.written?.[0]?.line_id;
    if (!id) throw new Error('no claim to check');
    // Keep delivery after authorship even in records rounded to seconds.
    await page.waitForTimeout(1100);
    await call(checker, 'read', { note, verbosity: 'detailed' });
    await call(checker, 'note_append', {
      note: 'audit.md',
      title: 'Invoice check',
      observations: [observation(`${support} [[Renewal date#^${id}]]`, 'Invoice', 'endorsed')],
    });
    await expect(live(page)).toHaveText('Live: 2 recent agents');
    await live(page).press('Enter');
    const reinforced = page.getByRole('region', { name: 'Reinforced claims' });
    await expect(
      reinforced.getByRole('button', { name: /Reinforced by 2 separate origins/ }),
    ).toContainText('renewal.md', { timeout: 25_000 });
    await page.keyboard.press('Escape');
    await page.locator('[data-trace-drawer=collapsed] button').press('Enter');
    const steps = page.getByRole('log', { name: 'Live trace' }).getByRole('listitem');
    const session = page.getByRole('combobox', { name: 'Session' });
    for (const [name, writes] of [
      ['alice-assistant', 2],
      ['checker', 1],
    ] as const) {
      const option = session.getByRole('option', { name: new RegExp('^' + name) });
      await session.selectOption({ label: await option.innerText() });
      await expect(steps.filter({ hasText: 'note_append' })).toHaveCount(writes);
      await expect(steps.filter({ hasText: ' read ' })).toHaveCount(1);
      await expect(steps).toHaveCount(writes + 1);
    }
  } finally {
    await Promise.all([writer.stop(), checker.stop()]);
  }
}

async function correct(page: Page, root: string, alice: UiServer) {
  await open(page, alice, '/review?kind=inference');
  const item = page
    .getByRole('list', { name: 'Review inbox' })
    .getByRole('listitem')
    .filter({ hasText: estimate });
  await button(item, 'Supersede').press('Enter');
  const dialog = page.getByRole('dialog');
  const text = dialog.getByRole('textbox', { name: /^Text/ });
  const pointer = /\[\[Vendor shortlist#\^[0-9a-f]{12}\]\]/.exec(await text.inputValue())?.[0];
  if (!pointer) throw new Error('no pointer to the estimate');
  await dialog.getByRole('checkbox', { name: /Terms/ }).press('Space');
  await text.fill(`${correction} ${pointer}`);
  await text.press('ControlOrMeta+Enter');
  await expect(dialog).toHaveCount(0);
  await expect(item).toHaveCount(0, { timeout: 25_000 });
  const line = noteLines(root, vault, shortlist).find((l) => l.includes(correction)) ?? '';
  expect(line).toContain('#stated');
  const stamp = stampOf(line);
  if (!stamp) throw new Error('missing human stamp');
  expect(authorRecord(root, vault, stamp.id)).toMatchObject({
    kind: 'human',
    actor: 'person:alice',
  });
}

async function replay(page: Page, alice: UiServer) {
  await open(page, alice, '/briefing' + project);
  const morning = recap(page);
  await expect(morning).toContainText('Complete: every agent write');
  await expect(morning.getByRole('article')).toHaveCount(3);
  await expect(morning).toContainText('1 line on earlier notes');
  await expect(morning).toContainText('Renewal date → Alice vendors');
  await expect(
    morning.getByRole('article', { name: 'agent:checker wrote to Invoice check' }),
  ).toContainText(support);
  await expect(
    morning.getByRole('article', { name: 'agent:alice-assistant wrote to Vendor shortlist' }),
  ).toContainText(estimate);
  const totals = morning.locator('dl').first();
  await expect(totals.locator('dt + dd')).toHaveText(['2', '3', '4', '2']);
  await test
    .info()
    .attach('recap.png', { body: await totals.screenshot(), contentType: 'image/png' });
  await morning.getByText('What the recap counts, and what it keeps').press('Enter');
  await expect(morning.getByText(/New notes and connections are the difference/)).toBeVisible();
  await button(morning, 'Watch your brain grow').press('Enter');
  const slider = morning.getByRole('slider', { name: 'Position in the recap' });
  await expect(slider).toHaveAttribute('aria-valuetext', /After the changes/);
  await tabTo(page, morning, slider);
  await page.keyboard.press('Home');
  await expect(slider).toHaveAttribute('aria-valuetext', /Before the changes/);
  await slider.press('ArrowRight');
  await expect(slider).toHaveAttribute('aria-valuetext', /Burst 1 of /);
  await button(morning, 'Skip the replay').press('Enter');
  await expect(button(morning, 'Watch your brain grow')).toBeFocused();
}

async function reuse(page: Page, alice: UiServer) {
  await open(page, alice, '/activity');
  await page.getByRole('link', { name: 'Knowledge reuse' }).press('Enter');
  const transfers = page.getByRole('region', { name: 'Knowledge transfers' });
  await expect(transfers).toContainText('Linked actions 1 · Recorded reads 1');
  const action = transfers
    .getByRole('listitem')
    .filter({ hasText: 'checker endorsed a line by alice-assistant' });
  await expect(action).toContainText(claim);
  await expect(action).toContainText(support);
  await action.getByRole('button', { name: /Show handoff/ }).press('Enter');
  const evidence = page.getByRole('region', { name: 'Handoff evidence' });
  await expect(evidence).toBeVisible();
  await tabTo(page, evidence, evidence.getByRole('button', { name: /^Source/ }));
  await page.keyboard.press('Enter');
  await expect(page.getByRole('option', { selected: true })).toContainText(claim);
  await page.goBack();
  await action.getByRole('link', { name: new RegExp(support) }).press('Enter');
  await expect(page.getByRole('option', { selected: true })).toContainText(support);
}

async function history(page: Page, alice: UiServer) {
  await open(page, alice, '/atlas' + project + '&note=' + shortlist);
  await button(page, 'Compare').press('Enter');
  const pair = page.getByRole('region', { name: /^Before and after/ });
  await expect(pair.getByRole('article', { name: /^Before/ })).toContainText(estimate);
  await expect(pair.getByRole('article', { name: /^After/ })).toContainText(correction);
  await tabTo(page, pair, button(pair, 'Close'));
  await page.keyboard.press('Escape');
  // Closing Compare changes the route. Focus returns before that render commits.
  await expect(pair).toHaveCount(0);
  await expect(button(page, 'Compare')).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(button(page, 'Timelapse')).toBeFocused();
  await page.keyboard.press('Enter');
  const sheet = page.getByRole('region', { name: 'Timelapse' });
  const day = sheet.getByTestId('timelapse-day');
  await expect(day).toBeVisible();
  const first = await day.innerText();
  await tabTo(page, sheet, button(sheet, 'Next day'));
  await page.keyboard.press('Enter');
  await expect(day).not.toHaveText(first);
  const axis = sheet.getByLabel('Read time by');
  await tabTo(page, sheet, axis);
  await page.keyboard.type('When written down');
  await expect(axis).toHaveValue('knowledge');
  await button(sheet, 'Show').press('Enter');
  await expect(sheet).toContainText('It does not prove when the vault first held it');
  await expect(sheet.getByRole('region', { name: 'Every day in words' })).toContainText(
    'Vendor shortlist',
  );
  await button(sheet, 'Close the timelapse').press('Enter');
  await expect(button(page, 'Timelapse')).toBeFocused();
}

async function discoverAndSave(page: Page, alice: UiServer) {
  await open(page, alice, '/briefing' + project);
  const part = page.getByRole('region', { name: 'Look further back' });
  await button(part, 'Rediscover something older').press('Enter');
  await expect(part).toContainText(old);
  await expect(part).toContainText(correction);
  await button(part, 'Explore the connection').press('Enter');
  const journey = page.locator('[data-discover-journey]');
  await tabTo(page, journey, button(journey, 'Close'));
  await page.keyboard.press('Escape');
  await expect(journey).toHaveCount(0);
  await expect(button(part, 'Explore the connection')).toBeFocused();
  await button(part, 'Review a week or a year').press('Enter');
  await expect(part.getByRole('heading', { name: 'Weekly recap' })).toBeVisible();
  await part.getByRole('radio', { name: 'Year' }).press('Space');
  await expect(part.getByRole('heading', { name: /^Annual review/ })).toBeVisible();
  await part.getByRole('button', { name: /public picture/ }).press('Enter');
  const selected = part.getByRole('checkbox', { name: /^person\/alice/ });
  await expect(selected).not.toBeChecked();
  await tabTo(page, part, selected);
  await page.keyboard.press('Space');
  await part.getByRole('radio', { name: /^SVG/ }).press('Space');
  await part.getByRole('button', { name: /^Approve these notes/ }).press('Enter');
  const preview = part.getByRole('region', { name: 'This is all that others will see' });
  await expect(preview).toBeVisible();
  const drawing = await preview.getByRole('img').locator('svg').innerHTML();
  await tabTo(page, part, button(part, 'Save to this device'));
  const file = page.waitForEvent('download');
  await page.keyboard.press('Enter');
  const download = await file;
  expect(download.suggestedFilename()).toBe('graph-portrait.svg');
  const svg = readFileSync(await download.path(), 'utf8');
  expect(svg).not.toMatch(/alice|checker|invoice|kestrelquill|vendor|terms|\.md|<script|href=/i);
  expect(
    await page.evaluate(
      (xml) =>
        document.importNode(
          new DOMParser().parseFromString(xml, 'image/svg+xml').documentElement,
          true,
        ).innerHTML,
      svg,
    ),
  ).toBe(drawing);
  // Compare the whole download, including metadata, with the reviewed public template.
  expect(svg).toBe(
    readFileSync(new URL('./graph-growth/graph-portrait.svg', import.meta.url), 'utf8'),
  );
}

test.describe('graph growth', () => {
  test('idle at 1,200 notes, mute and reconnect on the second display', async ({ page, world }) => {
    // Count real audio starts. Break only the first real fetch stream, without
    // taking the rest of the UI offline or supplying a replacement response.
    await page.addInitScript(() => {
      window.AudioContext = class extends AudioContext {
        override createOscillator() {
          window.dispatchEvent(new Event('voice'));
          return super.createOscillator();
        }
      };
      const request = window.fetch.bind(window);
      let outage: Promise<void> | undefined;
      window.fetch = async (input, init) => {
        if (typeof input !== 'string' || !input.startsWith('/api/events'))
          return request(input, init);
        if (outage) {
          await outage;
          return request(input, init);
        }
        const cut = new AbortController();
        window.addEventListener(
          'cut-stream',
          () => {
            outage = new Promise((resolve) => {
              window.addEventListener(
                'restore-stream',
                () => {
                  resolve();
                },
                { once: true },
              );
            });
            cut.abort(new TypeError('stream interrupted'));
          },
          { once: true },
        );
        const signal = init?.signal ? AbortSignal.any([init.signal, cut.signal]) : cut.signal;
        return request(input, { ...init, signal });
      };
    });
    const agent = await StdioAgent.start(world.root, 'agent:alice-assistant', 'person:alice');
    try {
      const queries = [
        'platformword cache',
        'platformword queue',
        'platformword retry',
        'platformword shard',
      ] as const;
      const search = async (query: string) => {
        const answer = await agent.call('search', { query, scope: ['notes'] });
        expect(answered(answer)).toBe(true);
      };
      const streams: boolean[] = [];
      page.on('request', (r) => {
        if (new URL(r.url()).pathname === '/api/events')
          streams.push(Boolean(r.headers()['last-event-id']));
      });
      await open(page, world.alice, '/atlas?vault=team%2Fplatform');
      await expect(page.getByText(/1,?200 of [\d,]+ notes loaded/)).toBeVisible({ timeout: 30000 });
      const voices = await page.evaluateHandle(() => {
        let started = 0;
        window.addEventListener('voice', () => {
          started++;
        });
        return () => started;
      });
      const count = () => voices.evaluate((read) => read());
      const settings = button(page, 'Display and sound');
      const idle = page.getByTestId('atlas-ambient');
      await expect(idle).toHaveCount(0);
      await page.getByRole('treeitem', { name: /^team\/platform,/ }).press('Enter');
      for (let i = 0; i < 9; i++) {
        await button(page, 'Zoom in').press('Enter');
        await page.waitForTimeout(350);
      }
      await settings.press('Enter');
      const motion = page.getByLabel('Idle motion');
      await expect(motion).toBeFocused();
      await page.keyboard.press('Space');
      await button(page, 'Done').press('Enter');
      await expect
        .poll(() => idle.evaluate((c: HTMLCanvasElement) => c.width))
        .toBeGreaterThan(300);
      await settings.press('Enter');
      await button(page, 'Open display').press('Enter');
      const display = page.getByRole('dialog', { name: 'Graph display' });
      await expect(idle).toHaveCount(0);
      await expect(display).toContainText('Illustration, not your graph');
      await button(display, 'Show my graph').press('Enter');
      await expect(display).toContainText(/Your graph · [\d,]+ (of [\d,]+ )?notes/);
      const sound = button(display, 'Sound');
      await expect(sound).toHaveAttribute('aria-pressed', 'false');
      await sound.press('Enter');
      await expect(sound).toHaveAttribute('aria-pressed', 'true');
      await search(queries[0]);
      await expect.poll(count).toBe(1);
      expect(streams).toEqual([false]);
      await page.evaluate(() => window.dispatchEvent(new Event('cut-stream')));
      await expect(display).toContainText('disconnected, as of');
      await search(queries[1]);
      // Past LiveStory's eight-second allowance, this step belongs only in
      // the trace. It must not play again as fresh news, even with sound on.
      await page.waitForTimeout(9500);
      await page.evaluate(() => window.dispatchEvent(new Event('restore-stream')));
      await expect.poll(() => streams.length).toBe(2);
      await expect(display).not.toContainText(/disconnected|connecting/);
      expect(streams).toEqual([false, true]);
      await page.waitForTimeout(1000);
      expect(await count()).toBe(1);
      await search(queries[2]);
      await expect.poll(count).toBe(2);
      await sound.press('Enter');
      await expect(sound).toHaveAttribute('aria-pressed', 'false');
      await search(queries[3]);
      // Leave the display open beyond the audio batch and the trace latency budget.
      await page.waitForTimeout(1000);
      expect(await count()).toBe(2);
      await page.keyboard.press('Escape');
      await expect(settings).toBeFocused();
      await page.locator('[data-trace-drawer=collapsed] button').press('Enter');
      const steps = page.getByRole('log', { name: 'Live trace' }).getByRole('listitem');
      await expect(steps.filter({ hasText: 'search' })).toHaveCount(4);
      for (const query of queries) await expect(steps.filter({ hasText: query })).toHaveCount(1);
      expect(await count()).toBe(2);
    } finally {
      await agent.stop();
    }
  });

  test('one night from Live to a private correction, replay, reuse, history, discovery and a public picture', async ({
    page,
    browser,
  }) => {
    const other = await newContext(browser, {});
    const root = makeFixtureRoot('growth', { atlasNotes: 3 });
    let servers: UiServer[] = [];
    try {
      seed(root);
      servers = await startUis(root, ['person:alice', 'person:bob']);
      const [alice, bob] = servers;
      if (!alice || !bob) throw new Error('both viewers required');
      const reader = await other.newPage();
      const seen = recordApi(reader);
      await open(reader, bob, '/atlas?live=1');
      await expect(live(reader)).toHaveText('Live: no recent agent');
      await night(page, root, alice);
      await correct(page, root, alice);
      await expect(live(reader)).toHaveText('Live: no recent agent');
      await reader.locator('[data-trace-drawer=collapsed] button').press('Enter');
      await expect(
        reader.getByText('No calls yet. Live firing starts when an agent uses this memory.'),
      ).toBeVisible();
      await open(reader, bob, '/briefing');
      await expect(recap(reader)).toContainText(AI_LINES.train);
      await open(reader, bob, '/activity?view=reuse');
      await expect(
        reader.getByText('No transfers could be verified from the available records.'),
      ).toBeVisible();
      const received = JSON.stringify(await seen.answers()).toLowerCase();
      expect(received).toContain(AI_LINES.train.toLowerCase());
      for (const word of [
        ...ALICE_SECRETS,
        'renewal.md',
        'audit.md',
        'checker',
        claim,
        estimate,
        support,
        old,
        'Renewal date',
        'Invoice check',
        correction,
      ])
        expect(received).not.toContain(word.toLowerCase());

      const before = vaultDigest(root);
      const sent: string[] = [];
      const downloads: string[] = [];
      const morning = Date.now() + 10 * 3_600_000;
      // Only replay needs yesterday's browser. Every other entry starts with
      // empty browser storage against exactly the same files and servers.
      for (const visit of [replay, reuse, history, discoverAndSave]) {
        const fresh = visit === replay ? null : await newContext(browser, {});
        try {
          const view = fresh ? await fresh.newPage() : page;
          view.on('request', (request) => {
            const { origin, pathname, protocol } = new URL(request.url());
            if (
              (protocol.startsWith('http') && origin !== alice.origin) ||
              (request.method() !== 'GET' && !/^\/api\/(read|links|search|status)$/.test(pathname))
            )
              sent.push(pathname);
          });
          view.on('download', (file) => downloads.push(file.suggestedFilename()));
          await view.emulateMedia({ reducedMotion: 'reduce' });
          await view.setViewportSize({ width: 390, height: 844 });
          await view.clock.setSystemTime(morning);
          await visit(view, alice);
        } finally {
          await fresh?.close();
        }
      }
      expect(downloads).toEqual(['graph-portrait.svg']);
      expect(sent).toEqual([]);
      expect(vaultDigest(root)).toEqual(before);
    } finally {
      await other.close();
      await Promise.all(servers.map((s) => s.stop()));
      removeRoot(root);
    }
  });
});
