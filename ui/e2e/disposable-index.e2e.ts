// The disposable-index invariant (issue 34; CONTRIBUTING "delete the index, rebuild, and
// get identical answers"; design spec 15): after a person and an agent have written,
// deleting `index/` and letting the server rebuild it loses nothing canonical. The
// vault files are untouched, every answer the page reads is the same, and the page
// shows the same memory.
//
// Issue 34: "Disposable index invariant holds: deleting and rebuilding the SQLite index
// loses no durable vault data."

import { existsSync, rmSync } from 'node:fs';
import { join } from 'node:path';

import { vaultDigest } from './support/disk.ts';
import {
  type UiServer,
  StdioAgent,
  makeFixtureRoot,
  removeRoot,
  startUi,
} from './support/exograph.ts';
import { expect, test } from './support/classic.ts';
import { AI_LINES, HANDBOOK } from './support/vaults.ts';

/**
 * What the page reads, per route: compared before and after the rebuild. Each answer
 * must be a 200, so two identical errors never pass for the same memory.
 */
async function answers(server: UiServer) {
  const ok = ({ status, body }: { status: number; body: unknown }, what: string) => {
    expect(status, `${what} answers 200: ${JSON.stringify(body)}`).toBe(200);
    return body;
  };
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
    out[`read ${vault}/${note}`] = ok(
      await server.api('read', { vault, note, verbosity: 'detailed' }),
      `read ${vault}/${note}`,
    );
    out[`links ${vault}/${note}`] = ok(
      await server.api('links', { vault, note, direction: 'both' }),
      `links ${vault}/${note}`,
    );
  }
  out['search'] = ok(
    await server.api('search', { query: 'Kestrelquill', verbosity: 'detailed' }),
    'search',
  );
  out['search human'] = ok(
    await server.api('search', { query: 'Hotfixes', verbosity: 'detailed' }),
    'search human',
  );
  out['search agent'] = ok(
    await server.api('search', { query: 'friendly', verbosity: 'detailed' }),
    'search agent',
  );
  out['search all'] = ok(
    await server.api('search', { query: 'platformword', limit: 50 }),
    'search all',
  );
  out['graph'] = ok(await server.get('graph'), 'graph');
  for (const vault of ['org', 'person/alice', 'team/platform']) {
    out[`graph ${vault}`] = ok(await server.get('graph', { vault }), `graph ${vault}`);
  }
  out['review'] = ok(await server.get('review'), 'review');
  out['map'] = ok(await server.api('map', { verbosity: 'detailed' }), 'map');
  return out;
}

/** Waits until a search for `query` finds `text`. */
async function searchable(server: UiServer, query: string, text: string) {
  await expect
    .poll(
      async () =>
        JSON.stringify((await server.api('search', { query, verbosity: 'detailed' })).body),
      { timeout: 30_000 },
    )
    .toContain(text);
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
    try {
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
    } finally {
      await agent.stop();
    }
    // Both writes indexed before anything is compared.
    await searchable(ui, 'Hotfixes', 'Hotfixes may ship any day');
    await searchable(ui, 'friendly', 'The vendor call was friendly');
    const { body } = await ui.api('status', { verbosity: 'detailed' });
    const notes = (body as { vault: { notes: number } }).vault.notes;

    const before = await answers(ui);
    const files = vaultDigest(root);
    await page.goto(ui.link('/review'));
    await expect(page.getByRole('list', { name: 'Review inbox' })).toContainText(AI_LINES.vendor);
    const inbox = await page.getByRole('list', { name: 'Review inbox' }).innerText();

    // Delete the whole index while no server runs, then start a new one: it rebuilds.
    await ui.stop();
    expect(existsSync(join(root, 'index')), 'the index is where the test deletes it').toBe(true);
    rmSync(join(root, 'index'), { recursive: true });
    ui = await startUi(root, 'person:alice');
    await indexed(ui, notes);
    // The rebuild indexes the lines after counting the notes: wait for both writes.
    await searchable(ui, 'Hotfixes', 'Hotfixes may ship any day');
    await searchable(ui, 'friendly', 'The vendor call was friendly');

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
    removeRoot(root);
  }
});
