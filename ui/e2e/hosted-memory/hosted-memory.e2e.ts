// A write from an agent's HTTP session reaches the views a person already has open on the
// same hosted server (issue 720): Activity names its author, and the Atlas holds its note,
// line and link, without a reload. README.md says what each journey shows and how to run them.

import { authorRecord, noteLines, stampOf, vaultDigest, writeLog } from '../support/disk.ts';
import { answered } from '../support/exograph.ts';
import { expect, newContext, open, recordApi, test } from '../support/classic.ts';
import { ATLAS_NOTES } from '../support/vaults.ts';
import { type Sighting, timing, verdict } from './delivery.ts';
import {
  AGENT,
  CHAIN,
  EXISTING,
  HostedMemory,
  SHOWN,
  SOURCE,
  VAULT,
  type RecordedCall,
  type Views,
  type Written,
  appendSteps,
  assistantsRow,
  atRest,
  openDrawer,
  readingsOver,
  tree,
  writes,
} from './fixture.ts';
import { type Circle, Recorder } from './recorder.ts';

/** A new note, linked to one that is there and citing a source. */
const LINKED = {
  note: 'renewals.md',
  title: 'Renewal calendar',
  observations: [
    {
      category: 'fact',
      text: 'The larkfeather renewal is due in April',
      provenance: 'inferred',
      sources: [{ title: SOURCE }],
    },
  ],
  relations: [{ type: 'relates_to', target: EXISTING.title }],
};
const LINKED_ROW = `${LINKED.title}, 1 line, ${VAULT}`;
const LINKED_TEXT = 'The larkfeather renewal is due in April';

/** One more line for a note that is there: no new note, and no new link. */
const LINE = {
  category: 'decision',
  text: 'The larkfeather quote is reviewed every quarter',
  provenance: 'stated',
  unsourced: 'planning call',
};
const rowOf = (lines: number) => `${EXISTING.title}, ${lines} lines, ${VAULT}`;
const LINE_ROW = rowOf(2);

/** The different places of some circles on the map. */
function places(circles: Circle[]): string[] {
  return [...new Set(circles.map(({ x, y }) => `${x} ${y}`))];
}

/** What the two views are to show of a write: its text, and its row on the map. */
interface Expected {
  text: string;
  row: string;
}

/** Notes when each view first holds what is expected of the next write. */
async function watchFor(views: Views, { text, row }: Expected) {
  await views.activity.watch(text, { selector: '[aria-label="Agent writes"] article', text });
  await views.atlas.watch(row, { selector: '[role="treeitem"]', text: row });
}

/** When the map received the event of a write, or null when it did not. */
async function deliveredAt(view: Recorder, { lines: [line] }: Written): Promise<number | null> {
  const { frames } = await view.read();
  return frames.find(({ data }) => line !== undefined && data.includes(line))?.at ?? null;
}

/**
 * When the map first moved for a write, on a map that was at rest before it: a pulse round a
 * note that it had, or the growth of one that is new.
 */
async function animatedAt(atlas: Recorder, written: Written): Promise<number | null> {
  const delivered = await deliveredAt(atlas, written);
  if (delivered === null) return null;
  const { pulses, growth } = await atlas.read(delivered);
  const first = Math.min(...[pulses[0], growth[0]].map((mark) => mark?.at ?? Infinity));
  return Number.isFinite(first) ? first : null;
}

/** Waits until both views hold the write, and reports the waits of each, measured apart. */
async function arrived(views: Views, written: Written, want: Expected) {
  await expect.poll(() => views.activity.seenAt(want.text), SHOWN).not.toBeNull();
  await expect.poll(() => views.atlas.seenAt(want.row), SHOWN).not.toBeNull();
  const seen = async (view: Recorder, name: string): Promise<Sighting> => ({
    sent: written.sentAt,
    indexed: written.indexedAt,
    shown: await view.seenAt(name),
    animated: await animatedAt(views.atlas, written),
  });
  const onActivity = await seen(views.activity, want.text);
  const onMap = await seen(views.atlas, want.row);
  test.info().annotations.push({
    type: 'latency (hosted write)',
    description:
      `append→index ${timing(onMap).appendToIndex} ms ` +
      `(late by at most ${written.indexedAt - written.notBefore} ms, ` +
      `answered after ${written.answeredAt - written.sentAt} ms); ` +
      `index→Activity ${timing(onActivity).indexToView} ms; ` +
      `index→Atlas ${timing(onMap).indexToView} ms`,
  });
  return onMap;
}

test.describe('a write from another HTTP session, on one hosted server', () => {
  test('reaches Activity and the open Atlas with its author, as a new linked note', async ({
    context,
  }) => {
    await HostedMemory.run('hosted-arrives', async (memory) => {
      const views = await memory.openViews(context, memory.aliceByWire());
      await expect(writes(views.activity.page)).toHaveCount(2);
      // Evidence is what the writer was served before it wrote.
      await memory.call('read', { vault: VAULT, note: 'sources/vendor-call.md' });
      await atRest(memory, views.atlas);

      const linked = { text: LINKED_TEXT, row: LINKED_ROW };
      await watchFor(views, linked);
      // The map asks for the new line's evidence by itself, until the index has it.
      let evidence = false;
      views.atlas.page.on('response', (response) => {
        const asked = response.request().postData() ?? '';
        if (!response.url().endsWith('/api/links') || !asked.includes(LINKED.note)) return;
        if (!response.ok()) return;
        void response.text().then((body) => {
          evidence ||= body.includes('sources/vendor-call.md');
        });
      });
      const first = await memory.append(LINKED);
      expect(verdict(await arrived(views, first, linked))).toBe('arrived');
      const refused = async () =>
        (await memory.answers()).filter(
          (route) => !/ (200|404 not_indexed|404 not_found)$/.test(route),
        );
      await expect
        .poll(async () => [evidence, await refused()], { ...SHOWN, message: 'evidence, refusals' })
        .toEqual([true, []]);

      // Activity: who wrote it, for whom, where, and the line. The rows that were there stay.
      await expect(writes(views.activity.page)).toHaveCount(3);
      const row = await assistantsRow(views.activity.page, LINKED.note);
      await expect(row).toContainText(VAULT);
      await expect(row).toContainText(LINKED_TEXT);
      // It is the author the vault's own files name, through the credential, not the client.
      const listed = (await memory.activity()).find((write) => write.write_id === first.write);
      expect(listed?.author).toMatchObject({
        actor: AGENT,
        chain: CHAIN,
        identity_trust: 'credential',
      });
      const onDisk = noteLines(memory.root, VAULT, LINKED.note).filter((line) =>
        line.includes(LINKED_TEXT),
      );
      expect(onDisk).toHaveLength(1);
      const stamp = stampOf(onDisk[0] ?? '');
      expect(stamp).toMatchObject({ name: 'alice-assistant', id: listed?.author.id });
      expect(authorRecord(memory.root, VAULT, stamp?.id ?? '')).toMatchObject({
        identity_trust: 'credential',
      });

      // The map: one more note, its link, and a growth mark that names the writer.
      const map = tree(views.atlas.page);
      await expect(map.getByRole('treeitem', { name: `${VAULT}, 3 notes` })).toBeVisible();
      const { growth } = await views.atlas.read(first.sentAt);
      expect(growth[0]?.text.split('·')[0]?.trim()).toBe(AGENT);
      expect(growth[0]?.text).toContain('+1 note');
      expect(growth[0]?.text).toMatch(/\+\d+ links?/);
      await map.getByRole('treeitem', { name: LINKED_ROW }).click();
      await expect(map.getByRole('treeitem', { name: LINKED_ROW })).toHaveAccessibleDescription(
        `Cites a source. relates_to ${EXISTING.title}.`,
      );
      // It is there to stay: every reading that follows the write is over.
      await readingsOver(memory, views);
      await expect(map.getByRole('treeitem', { name: `${VAULT}, 3 notes` })).toBeVisible();
      await expect(map.getByRole('treeitem', { name: LINKED_ROW })).toHaveAccessibleDescription(
        `Cites a source. relates_to ${EXISTING.title}.`,
      );
      await expect(writes(views.activity.page)).toHaveCount(3);
      await expect(await assistantsRow(views.activity.page, LINKED.note)).toContainText(
        LINKED_TEXT,
      );
      // The canvas shows the note by name with its growth over: the note itself, and not only
      // the animation of its coming.
      const painted = Date.now();
      await views.atlas.page.getByRole('button', { name: 'Zoom in' }).click();
      await expect
        .poll(async () => Object.keys((await views.atlas.read(painted)).shown))
        .toContain(LINKED.title);

      views.stayed();
      // Only the lookup of evidence may have been told that something is not there yet.
      const answers = await memory.answers();
      const missing = answers.filter((route) => !route.endsWith(' 200'));
      expect(missing.filter((route) => !route.startsWith('POST /api/links 404 '))).toEqual([]);
    });
  });

  test('reaches them as a line too, and lights up the note it joins', async ({ context }) => {
    await HostedMemory.run('hosted-line', async (memory) => {
      const views = await memory.openViews(context, memory.aliceByWire());
      const { activity, atlas } = views;
      const map = tree(atlas.page);
      const note = map.getByRole('treeitem', { name: `${EXISTING.title}, ` });
      await expect(note).toHaveAccessibleName(`${EXISTING.title}, 1 line, ${VAULT}`);
      // Another note is selected, so that a pulse cannot be right by following the selection.
      const other = map.getByRole('treeitem', { name: 'Vendor shortlist, ' });
      await other.click();
      await expect(other).toHaveAttribute('aria-selected', 'true');
      const expected_checksum = await memory.checksum(EXISTING.note);
      // No write came before this one, so no reading is due but for its own.
      expect((await memory.calls()).map(({ tool }) => tool)).not.toContain('note_append');
      await atRest(memory, atlas);
      const line = { text: LINE.text, row: LINE_ROW };
      await watchFor(views, line);
      const written = await memory.append({
        note: EXISTING.note,
        expected_checksum,
        observations: [LINE],
      });
      expect(verdict(await arrived(views, written, line))).toBe('arrived');

      await expect(writes(activity.page)).toHaveCount(3);
      await expect(await assistantsRow(activity.page, EXISTING.note)).toContainText(LINE.text);
      await expect(map.getByRole('treeitem', { name: `${VAULT}, 2 notes` })).toBeVisible();
      // The line is there to stay: every reading that follows the write is over.
      await readingsOver(memory, views);
      const { pulses, growth } = await atlas.read(written.sentAt);
      expect(places(pulses)).toHaveLength(1);
      // No note and no link came with it, and the map does not say that one did.
      expect(growth).toEqual([]);
      await expect(note).toHaveAccessibleName(LINE_ROW);
      await expect(writes(activity.page)).toHaveCount(3);
      await expect(await assistantsRow(activity.page, EXISTING.note)).toContainText(LINE.text);
      // The pulse was round the note the line joined: that is what the map has at its centre.
      await expect(other).toHaveAttribute('aria-selected', 'true');
      await atlas.click(pulses[0]);
      await expect(note).toHaveAttribute('aria-selected', 'true');
      views.stayed();
    });
  });

  test('a missing animation and missing data are told apart', async ({ context }) => {
    await HostedMemory.run('hosted-apart', async (memory) => {
      // The event arrives and is painted, but the map cannot read the graph again.
      const views = await memory.openViews(context, memory.aliceByWire());
      const { atlas } = views;
      await atRest(memory, atlas);
      let withheld = 0;
      await atlas.page.route(/\/api\/graph/, async (route) => {
        await route.abort();
        withheld += 1;
      });
      const line = { text: LINE.text, row: LINE_ROW };
      const first_checksum = await memory.checksum(EXISTING.note);
      await watchFor(views, line);
      const first = await memory.append({
        note: EXISTING.note,
        expected_checksum: first_checksum,
        observations: [LINE],
      });
      await expect.poll(() => animatedAt(atlas, first), SHOWN).not.toBeNull();
      await expect.poll(() => withheld, SHOWN).toBeGreaterThan(0);
      const painted: Sighting = {
        sent: first.sentAt,
        indexed: first.indexedAt,
        shown: await atlas.seenAt(line.row),
        animated: await animatedAt(atlas, first),
      };
      expect(verdict(painted)).toBe('data missing');
      // Activity reads another route, and has it.
      await expect.poll(() => views.activity.seenAt(line.text), SHOWN).not.toBeNull();
      // A later reading after the same write brings the line by itself.
      await atlas.page.unroute(/\/api\/graph/);
      await expect.poll(() => atlas.seenAt(line.row), SHOWN).not.toBeNull();

      // The other way round: with Live firing off, another line joins and nothing moves.
      const toggle = atlas.page.getByRole('button', { name: 'Live firing', exact: true });
      await toggle.click();
      await expect(toggle).toHaveAttribute('aria-pressed', 'false');
      const expected_checksum = await memory.checksum(EXISTING.note);
      await atRest(memory, atlas);
      const next = { text: 'The larkfeather quote is kept for a year', row: rowOf(3) };
      await watchFor(views, next);
      const second = await memory.append({
        note: EXISTING.note,
        expected_checksum,
        observations: [{ ...LINE, text: next.text }],
      });
      expect(verdict(await arrived(views, second, next))).toBe('animation missing');
      // The event did come, and nothing moves for it to the end of the readings that follow it.
      expect(await deliveredAt(atlas, second)).not.toBeNull();
      await readingsOver(memory, views);
      const after = await atlas.read(second.sentAt);
      expect([after.pulses, after.growth]).toEqual([[], []]);

      // Nor is a pulse seen on a map that is see-through while it is painted, though the map
      // holds it.
      await toggle.click();
      await expect(toggle).toHaveAttribute('aria-pressed', 'true');
      const checksum = await memory.checksum(EXISTING.note);
      await atRest(memory, atlas);
      const clear = async (opacity: string) => {
        const map = atlas.page.locator('canvas, [data-testid="trail-overlay"]');
        await map.evaluateAll((layers: Array<HTMLElement | SVGElement>, value) => {
          for (const layer of layers) layer.style.opacity = value;
        }, opacity);
        await expect(map).toHaveCount(2);
      };
      const more = { text: 'The larkfeather quote came in writing', row: rowOf(4) };
      await watchFor(views, more);
      await clear('0');
      const third = await memory.append({
        note: EXISTING.note,
        expected_checksum: checksum,
        observations: [{ ...LINE, text: more.text }],
      });
      expect(verdict(await arrived(views, third, more))).toBe('animation missing');
      await expect(atlas.page.locator('[data-testid="trail-overlay"] g')).toHaveCount(0, SHOWN);
      await atRest(memory, atlas);
      await clear('');
      expect((await atlas.read(third.sentAt)).pulses).toEqual([]);
      views.stayed();
    });
  });

  test('made while the connection was lost arrives once, however often it is delivered', async ({
    context,
  }) => {
    await HostedMemory.run('hosted-reconnect', async (memory) => {
      const views = await memory.openViews(context, memory.aliceByWire());
      const { activity, atlas } = views;
      const lost = (page: typeof atlas.page) =>
        page.getByRole('alert').filter({ hasText: 'Live connection lost' });
      const map = tree(atlas.page);
      await openDrawer(atlas.page);
      await openDrawer(activity.page);
      await atRest(memory, atlas);
      await watchFor(views, { text: LINKED_TEXT, row: LINKED_ROW });

      memory.wire.cut();
      await expect(lost(atlas.page)).toBeVisible(SHOWN);
      await expect(lost(activity.page)).toBeVisible(SHOWN);
      const written = await memory.append(LINKED);
      // The server has it. Neither view can, and neither lost what it showed.
      await expect(map.getByRole('treeitem', { name: `${VAULT}, 2 notes` })).toBeVisible();
      await expect(writes(activity.page)).toHaveCount(2);
      expect([await atlas.seenAt(LINKED_ROW), await activity.seenAt(LINKED_TEXT)]).toEqual([
        null,
        null,
      ]);

      // The stream comes back by itself and goes on where it stopped.
      memory.wire.mend();
      await expect.poll(() => atlas.seenAt(LINKED_ROW), SHOWN).not.toBeNull();
      await expect.poll(() => activity.seenAt(LINKED_TEXT), SHOWN).not.toBeNull();
      await expect(lost(atlas.page)).toBeHidden(SHOWN);
      expect(await animatedAt(atlas, written)).not.toBeNull();
      await expect(appendSteps(atlas.page)).toHaveCount(1);
      await atRest(memory, atlas);

      // Cut again, and reconnected with a place in the stream from before the write: the
      // server sends the write a second time.
      const { frames } = await atlas.read();
      const event = frames.find(({ data }) => data.includes(written.lines[0] ?? '-'));
      const [epoch = '', seq = ''] = event?.id.split('-') ?? [];
      const before = `${epoch}-${Number(seq) - 1}`;
      await atlas.page.route(/\/api\/events/, (route) =>
        route.continue({ headers: { ...route.request().headers(), 'last-event-id': before } }),
      );
      const again = Date.now();
      memory.wire.cut();
      await expect(lost(atlas.page)).toBeVisible(SHOWN);
      memory.wire.mend();
      const copies = async () =>
        (await atlas.read()).frames.filter(({ id }) => id === event?.id).length;
      await expect.poll(copies, SHOWN).toBe(2);
      await atlas.page.unroute(/\/api\/events/);

      // And a third time in the history that Try again loads.
      memory.wire.cut();
      await expect(lost(atlas.page)).toBeVisible(SHOWN);
      const history = atlas.page.waitForResponse(
        (response) => new URL(response.url()).pathname === '/api/trace' && response.ok(),
      );
      // Asked for while the wire is still cut, so that no reconnect by itself comes first.
      await atlas.page.getByRole('button', { name: 'Try again' }).click();
      memory.wire.mend();
      expect(await (await history).text()).toContain(written.lines[0]);
      await expect(lost(atlas.page)).toBeHidden(SHOWN);

      // Once in every place it shows, painted once, and written once. That holds to the end of
      // the readings that follow a write, for one of them might paint it again.
      await readingsOver(memory, views);
      const repeats = await atlas.read(again);
      expect([repeats.pulses, repeats.growth]).toEqual([[], []]);
      await expect(appendSteps(atlas.page)).toHaveCount(1);
      await expect(map.getByRole('treeitem', { name: LINKED_ROW })).toHaveCount(1);
      await expect(map.getByRole('treeitem', { name: `${VAULT}, 3 notes` })).toBeVisible();
      await expect(writes(activity.page)).toHaveCount(3);
      expect(await memory.activity()).toHaveLength(3);

      // The stream that Try again opened is live: it carries the next write, which no reading
      // still due from the first one could have shown. The assistant's own reading has a pulse.
      const expected_checksum = await memory.checksum(EXISTING.note);
      await atRest(memory, atlas);
      const line = { text: LINE.text, row: LINE_ROW };
      await watchFor(views, line);
      const next = await memory.append({
        note: EXISTING.note,
        expected_checksum,
        observations: [LINE],
      });
      expect(verdict(await arrived(views, next, line))).toBe('arrived');
      await expect(appendSteps(atlas.page)).toHaveCount(2);
      views.stayed();
    });
  });

  test('is replayed from the trace without another call or another record', async ({ context }) => {
    await HostedMemory.run('hosted-replay', async (memory) => {
      const views = await memory.openViews(context, memory.aliceByWire());
      const { atlas } = views;
      const linked = { text: LINKED_TEXT, row: LINKED_ROW };
      await atRest(memory, atlas);
      await watchFor(views, linked);
      const written = await memory.append(LINKED);
      expect(verdict(await arrived(views, written, linked))).toBe('arrived');
      await openDrawer(atlas.page);
      await expect(appendSteps(atlas.page)).toHaveCount(1);
      // What the page asks after a write by itself is over, so any call from here on would be
      // the replay's.
      await readingsOver(memory, views);

      const state = async () => ({
        files: vaultDigest(memory.root),
        log: writeLog(memory.root, VAULT),
        activity: await memory.activity(),
        calls: await memory.calls(),
      });
      const before = await state();
      expect(before.log.filter(({ note }) => note === LINKED.note)).toHaveLength(1);
      const asked = new Set<string>();
      atlas.page.on('request', (request) => {
        const { pathname } = new URL(request.url());
        if (pathname.startsWith('/api/')) asked.add(`${request.method()} ${pathname}`);
      });

      const drawer = atlas.page.locator('[data-trace-drawer]');
      // The drawer lies over the lower part of the map: the notes are dragged clear of it.
      const map = await atlas.page.locator('canvas').boundingBox();
      if (!map) throw new Error('no map');
      await atlas.page.mouse.move(map.x + map.width - 60, map.y + 240);
      await atlas.page.mouse.down();
      await atlas.page.mouse.move(map.x + map.width - 60, map.y + 50, { steps: 5 });
      await atlas.page.mouse.up();
      for (let i = 0; i < 2; i += 1) {
        const started = Date.now();
        await atlas.page.getByRole('button', { name: 'Replay this session' }).click();
        await expect(drawer).toContainText('Replaying');
        await expect(drawer).not.toContainText('Replaying', SHOWN);
        // It did replay the write: the map painted its pulse again, and no growth.
        const { pulses, growth } = await atlas.read(started);
        expect(pulses.length).toBeGreaterThan(0);
        expect(growth).toEqual([]);
        await expect(appendSteps(atlas.page)).toHaveCount(1);
      }
      // Reading the kept events again from the server is a replay as well.
      for (let i = 0; i < 2; i += 1) {
        const { status, body } = await memory.get('trace');
        expect(status).toBe(200);
        expect(JSON.stringify(body)).toContain(written.lines[0]);
      }

      expect([...asked]).toEqual([]);
      expect(await state()).toEqual(before);
      await expect(writes(views.activity.page)).toHaveCount(3);
      views.stayed();
    });
  });

  test('reaches the open views after a restart whose index starts from nothing', async ({
    context,
  }) => {
    await HostedMemory.run(
      'hosted-cold',
      async (memory) => {
        const views = await memory.openViews(context, memory.aliceByWire());
        const { activity, atlas } = views;
        await openDrawer(atlas.page);
        // A call the stream delivers gives the page its place in the old index.
        await memory.call('read', { vault: VAULT, note: EXISTING.note });
        await expect.poll(async () => (await atlas.read()).frames.length, SHOWN).toBe(1);
        await atRest(memory, atlas);
        await watchFor(views, { text: LINKED_TEXT, row: LINKED_ROW });
        const files = vaultDigest(memory.root);

        memory.wire.cut();
        const startedAt = await memory.restartCold();
        const written = await memory.append(LINKED);
        memory.wire.mend(memory.alice.origin);
        const sighting = await arrived(views, written, { text: LINKED_TEXT, row: LINKED_ROW });
        expect(verdict(sighting)).toBe('arrived');
        test.info().annotations.push({
          type: 'cold index (1,200 notes)',
          description:
            `start→append answered ${written.answeredAt - startedAt} ms; ` +
            `start→index has it ${written.indexedAt - startedAt} ms`,
        });

        // It is there to stay: every reading that follows the write is over.
        await readingsOver(memory, views);
        // The old stream's place means nothing in the new index: the page is told, and says
        // nothing twice. The writes from before the restart are still listed.
        expect((await atlas.read()).frames.map(({ event }) => event)).toContain('reset');
        await expect(appendSteps(atlas.page)).toHaveCount(1);
        await expect(writes(activity.page)).toHaveCount(3);
        const map = tree(atlas.page);
        await expect(map.getByRole('treeitem', { name: `${VAULT}, 3 notes` })).toBeVisible();
        await expect(map.getByRole('treeitem', { name: LINKED_ROW })).toBeVisible();
        await expect(
          map.getByRole('treeitem', { name: 'team/platform, 1,200 notes' }),
        ).toBeVisible();
        // Building it again changed no file that was there.
        expect(vaultDigest(memory.root)).toMatchObject(files);
        views.stayed();
      },
      ATLAS_NOTES,
    );
  });

  test('stays out of the views of a person who cannot read its vault', async ({
    browser,
    context,
  }) => {
    await HostedMemory.run('hosted-access', async (memory) => {
      const bobs = await newContext(browser, {});
      try {
        const alice = await memory.openViews(context, memory.aliceByWire());
        const bob = await memory.openViews(bobs, memory.bob, { expand: ['org'] });
        const answers = [recordApi(bob.activity.page), recordApi(bob.atlas.page)];
        await expect(writes(bob.activity.page)).toHaveCount(1);
        await atRest(memory, alice.atlas);

        const linked = { text: LINKED_TEXT, row: LINKED_ROW };
        await watchFor(alice, linked);
        const hidden = await memory.append(LINKED);
        // Alice's open views have it. Bob's look again, as a window does that comes back.
        expect(verdict(await arrived(alice, hidden, linked))).toBe('arrived');
        const look = () =>
          Promise.all(
            [
              [bob.activity.page, '/api/activity'] as const,
              [bob.atlas.page, '/api/graph'] as const,
            ].map(async ([page, route]) => {
              const read = page.waitForResponse((r) => new URL(r.url()).pathname === route);
              await page.evaluate(() => window.dispatchEvent(new Event('focus')));
              await (await read).finished();
            }),
          );
        await look();
        await expect(writes(bob.activity.page)).toHaveCount(1);

        // The same assistant writes where Bob may read: his views show that, and its author.
        const text = 'The larkspur train leaves at noon';
        const shared = await memory.append({
          vault: 'org',
          note: 'handbook/train-times.md',
          title: 'Train times',
          observations: [{ ...LINE, text }],
        });
        expect((await memory.activity(memory.bob)).map((write) => write.write_id)).toContain(
          shared.write,
        );
        await look();
        await expect(writes(bob.activity.page)).toHaveCount(2);
        const row = await assistantsRow(bob.activity.page, 'handbook/train-times.md');
        await expect(row).toContainText(text);
        const map = tree(bob.atlas.page);
        await expect(map.getByRole('treeitem', { name: 'org, 4 notes' })).toBeVisible();

        // Nothing of the first write is anywhere he can see it: the page, what the canvas
        // painted, what the server answered, or a link to the note.
        const secrets = [
          ...[LINKED.title, EXISTING.title, SOURCE, 'larkfeather'],
          ...[hidden.write, ...hidden.lines],
        ];
        const nowhere = (text: string, where: string, words = [...secrets, VAULT, 'renewals']) => {
          for (const word of words) expect(text, `${where} holds ${word}`).not.toContain(word);
        };
        const linkedPage = await bobs.newPage();
        const byLink = recordApi(linkedPage);
        memory.account(linkedPage);
        const linkedMap = await Recorder.on(linkedPage);
        const stream = linkedPage.waitForResponse(
          (response) => new URL(response.url()).pathname === '/api/events',
        );
        const query = new URLSearchParams({ vault: VAULT, note: LINKED.note });
        await open(linkedPage, memory.bob, `/atlas?${query.toString()}`);
        await expect(tree(linkedPage).getByRole('treeitem', { name: /^org, / })).toBeVisible();
        // Whatever its stream was answered is among the routes, which `run` judges.
        await stream;
        // This page may repeat the address he gave it, and nothing else.
        nowhere(await linkedPage.locator('body').innerText(), 'the page of a link', secrets);
        for (const { url, body } of await byLink.answers()) nowhere(body, url, secrets);
        const drawn = await linkedMap.read();
        nowhere(Object.keys(drawn.words).join('\n'), 'the canvas of a link', secrets);
        nowhere(drawn.raw, 'the stream of a link', secrets);
        for (const { page } of [bob.activity, bob.atlas])
          nowhere(await page.locator('body').innerText(), page.url());
        const { words, pulses } = await bob.atlas.read();
        expect(Object.keys(words)).toContain('org');
        nowhere(Object.keys(words).join('\n'), 'the canvas');
        const received = (await Promise.all(answers.map((each) => each.answers()))).flat();
        expect(received.map(({ body }) => body).join('\n')).toContain(text);
        for (const { url, body } of received) nowhere(body, url);
        nowhere(JSON.stringify(await memory.answer('activity', memory.bob)), 'his activity');
        for (const route of ['activity', 'graph']) {
          const { status, body } = await memory.get(route, {
            person: memory.bob,
            query: { vault: VAULT },
          });
          expect(status, route).toBe(404);
          // The refusal may repeat the vault he asked for, and nothing else.
          nowhere(JSON.stringify(body), `the refusal of ${route}`, [...secrets, 'renewals']);
        }

        // Alice's assistant is not his, so neither write is a live event of his. His streams
        // were open all the while: the next thing they carry is his own assistant's call.
        expect(pulses).toEqual([]);
        const search = { query: 'ledgerword', scope: ['notes'] };
        const found = await (await memory.bobsAgent()).call('search', search);
        expect(answered(found)).toBe(true);
        nowhere(JSON.stringify(found), 'the answer to his assistant');
        for (const view of [bob.activity, bob.atlas]) {
          await expect.poll(async () => (await view.read()).frames.length, SHOWN).toBe(1);
          const { frames, streams, raw } = await view.read();
          expect(streams, 'the stream was opened once').toHaveLength(1);
          const [frame] = frames;
          expect(raw).toContain(frame?.data);
          nowhere(raw, 'his live stream');
          expect(raw).not.toContain('alice-assistant');
          expect(JSON.parse(frame?.data ?? '')).toMatchObject({
            tool: 'search',
            chain: ['agent:bob-assistant'],
          });
        }
        // Nor is either in the history his trace loads, with his own calls or without. Alice's
        // has both.
        const appends = (calls: RecordedCall[]) =>
          calls.filter(({ tool }) => tool === 'note_append').length;
        expect(appends(await memory.calls())).toBe(2);
        for (const own of [true, false]) {
          const body = await memory.answer('trace', memory.bob, {
            ...(own && { own: '1' }),
            limit: '1000',
          });
          // The whole answer, and not only the calls it lists.
          const said = JSON.stringify(body);
          nowhere(said, 'his trace');
          expect(said).not.toContain('alice-assistant');
          const { events } = body as { events: RecordedCall[] };
          expect(appends(events)).toBe(0);
          expect(JSON.stringify(events)).toContain('agent:bob-assistant');
        }
        alice.stayed();
        bob.stayed();
      } finally {
        await bobs.close();
      }
    });
  });
});
