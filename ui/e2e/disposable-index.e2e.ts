// The disposable-index invariant (issue 34; CONTRIBUTING "delete the index, rebuild, and
// get identical answers"; design spec 15): after a person and an agent have written,
// deleting `index/` and letting the server rebuild it loses nothing canonical. The
// vault files are untouched, every answer the page reads is the same, and the page
// shows the same memory.
//
// Issue 34: "Disposable index invariant holds: deleting and rebuilding the SQLite index
// loses no durable vault data."

import { rmSync } from 'node:fs';
import { join } from 'node:path';

import { vaultDigest } from './support/disk.ts';
import { type UiServer, StdioAgent, makeFixtureRoot, startUi } from './support/exograph.ts';
import { expect, test } from './support/test.ts';
import { AI_LINES, HANDBOOK } from './support/vaults.ts';

/** What the page reads, per route: compared before and after the rebuild. */
async function answers(server: UiServer) {
  const notes: Array<[string, string]> = [
    ['org', HANDBOOK.path],
    ['org', 'handbook/oncall.md'],
    ['org', 'handbook/release-train.md'],
    ['person/alice', 'vendor-shortlist.md'],
    ['person/alice', 'vendors.md'],
    ['team/platform', 'services/note-0000.md'],
  ];
  const out: Record<string, unknown> = {};
  for (const [vault, note] of notes) {
    out[`read ${vault}/${note}`] = (
      await server.api('read', { vault, note, verbosity: 'detailed' })
    ).body;
    out[`links ${vault}/${note}`] = (
      await server.api('links', { vault, note, direction: 'both' })
    ).body;
  }
  out['search'] = (
    await server.api('search', { query: 'Kestrelquill', verbosity: 'detailed' })
  ).body;
  out['search human'] = (
    await server.api('search', { query: 'Hotfixes', verbosity: 'detailed' })
  ).body;
  out['search agent'] = (
    await server.api('search', { query: 'friendly', verbosity: 'detailed' })
  ).body;
  out['search all'] = (await server.api('search', { query: 'platformword', limit: 50 })).body;
  out['graph'] = (await server.get('graph')).body;
  for (const vault of ['org', 'person/alice', 'team/platform']) {
    out[`graph ${vault}`] = (await server.get('graph', { vault })).body;
  }
  out['review'] = (await server.get('review')).body;
  out['map'] = (await server.api('map', { verbosity: 'detailed' })).body;
  return out;
}

/** Waits until the server's index answers again after a rebuild. */
async function indexed(server: UiServer, notes: number) {
  await expect
    .poll(
      async () => {
        const { status, body } = await server.api('status', { verbosity: 'detailed' });
        return status === 200 ? (body as { vault?: { notes?: number } }).vault?.notes : -1;
      },
      { timeout: 60_000, intervals: [250] },
    )
    .toBe(notes);
}

test('deleting the index and rebuilding it loses nothing a person or an agent wrote', async ({
  page,
}) => {
  const root = makeFixtureRoot('index', { atlasNotes: 40 });
  let ui = await startUi(root, 'person:alice');
  try {
    // A human write through the API, as the page makes it, and an agent's over stdio.
    const read = (await ui.api('read', { vault: 'org', note: HANDBOOK.path })).body as {
      loc: { checksum: string };
    };
    const human = await ui.api('note_append', {
      vault: 'org',
      note: HANDBOOK.path,
      expected_checksum: read.loc.checksum,
      observations: [
        {
          category: 'rule',
          text: 'Hotfixes may ship any day',
          provenance: 'stated',
          unsourced: 'ops review, 2026-12-21',
        },
      ],
    });
    expect(human.status).toBe(200);
    const agent = await StdioAgent.start(root, 'agent:alice-assistant', 'person:alice');
    await agent.call('note_append', {
      vault: 'person/alice',
      note: 'agent-notes.md',
      title: 'Agent notes',
      observations: [
        {
          category: 'fact',
          text: 'The vendor call was friendly',
          provenance: 'hunch',
          sources: [{ title: 'Vendor call 2026-12-04' }],
        },
      ],
    });
    agent.stop();
    // Both writes indexed before anything is compared.
    await expect
      .poll(
        async () =>
          JSON.stringify(
            (await ui.api('search', { query: 'Hotfixes', verbosity: 'detailed' })).body,
          ),
        { timeout: 30_000 },
      )
      .toContain('Hotfixes may ship any day');
    await expect
      .poll(
        async () =>
          JSON.stringify(
            (await ui.api('search', { query: 'friendly', verbosity: 'detailed' })).body,
          ),
        { timeout: 30_000 },
      )
      .toContain('The vendor call was friendly');
    const { body } = await ui.api('status', { verbosity: 'detailed' });
    const notes = (body as { vault: { notes: number } }).vault.notes;

    const before = await answers(ui);
    const files = vaultDigest(root);
    await page.goto(ui.link('/review'));
    await expect(page.getByRole('list', { name: 'Review inbox' })).toContainText(AI_LINES.vendor);
    const inbox = await page.getByRole('list', { name: 'Review inbox' }).innerText();

    // Delete the whole index while no server runs, then start a new one: it rebuilds.
    await ui.stop();
    rmSync(join(root, 'index'), { recursive: true, force: true });
    ui = await startUi(root, 'person:alice');
    await indexed(ui, notes);

    expect(vaultDigest(root), 'the vault files are untouched').toEqual(files);
    const after = await answers(ui);
    for (const key of Object.keys(before)) expect(after[key], key).toEqual(before[key]);
    expect(JSON.stringify(after)).toContain('Hotfixes may ship any day');
    expect(JSON.stringify(after)).toContain('The vendor call was friendly');

    // The page shows the same memory: the same inbox, the same atlas.
    await page.goto(ui.link('/review'));
    await expect(page.getByRole('list', { name: 'Review inbox' })).toContainText(AI_LINES.vendor);
    expect(await page.getByRole('list', { name: 'Review inbox' }).innerText()).toBe(inbox);
    await page.goto(ui.link('/atlas'));
    await expect(page.getByRole('treeitem', { name: /^team\/platform, 40 notes/ })).toBeVisible();
  } finally {
    await ui.stop();
  }
});
