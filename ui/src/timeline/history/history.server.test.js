// The reader against a real `exograph ui` server, over the same case as the synthetic one
// (testing.ts, HARBOR_VAULTS): both must give the same frames.
// Opt in with EXOGRAPH_BIN=<path to an exograph binary built from this branch>.

import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { createInterface } from 'node:readline';

import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { createClient } from '../../api/client';
import { edgeId } from './frame';
import { HistoryReader } from './reader';
import { SyntheticServer } from './synthetic';
import { HARBOR, HARBOR_VAULTS, REFUNDS, SHIPPING, readerFor, YEAR } from './testing';

// Without a binary named the test is skipped; a wrong path fails.
const BIN = process.env.EXOGRAPH_BIN ?? '';

const FIFTY =
  '[decision] The Harbor refund limit is 50 euros #stated (by:alice 2026-02-02) src:[[Harbor sync 2026-02-02]] @m1 (2026-02-02)';
const idOf = (line) => createHash('sha256').update(line).digest('hex').slice(0, 12);
const FIFTY_ID = idOf(FIFTY);
const EIGHTY = `[supersedes] @effective:2026-02-16 The limit is 80 euros; replaces [[Harbor refunds#^${FIFTY_ID}]] #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)`;
const WEEKDAYS =
  '[decision] Parcels go out on weekdays #stated (by:alice 2026-02-03) src:[[Harbor sync 2026-02-02]] @m1 (2026-02-02)';
const DISPUTE = `[contradiction] Not so for [[Harbor refunds#^${FIFTY_ID}]] #inferred (by:alice 2026-04-01) src:[[Harbor call 2026-02-13]] @m1 (2026-04-01)`;
const IDS = {
  'limit-50': FIFTY_ID,
  'limit-80': idOf(EIGHTY),
  weekdays: idOf(WEEKDAYS),
  dispute: idOf(DISPUTE),
};

/** The synthetic vaults, with the ids that the server gives the lines below. */
function withRealIds(vaults) {
  const text = JSON.stringify(vaults);
  return JSON.parse(
    Object.entries(IDS).reduce((all, [name, id]) => all.replaceAll(name, id), text),
  );
}

const DIR = `vaults/${HARBOR}`;
const LONG = Array.from(
  { length: 900 },
  (_, i) =>
    `- [fact] Parcel ${i} left ${'by the north gate '.repeat(25)}#stated (by:alice 2026-02-02) (unsourced - log) (2026-02-02)\n`,
).join('');
// Pointers that the graph and the links of a note may treat each in their own way.
const ODD = `---
title: Odd
derived: true
---
# Odd

- [fact] One thing #stated (by:alice 2026-02-02) (unsourced - log) (2026-02-02)
- [fact] See [[Odd]] and [[Nowhere]] #stated (by:alice 2026-02-03) src:[[No such source]] @m1 (2026-02-03)
- [fact] Pinned code://example.test/none@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c twice code://example.test/none/a.rs@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c #stated (by:alice 2026-02-04) (unsourced - log) (2026-02-04)
- [contradiction] Not so for [[Odd#^000000000000]] #stated (by:alice 2026-02-05) (unsourced - log) (2026-02-05)

## Relations

- relates_to [[Odd]]
- relates_to [[Small log]]
- relates_to [[Small log]]
- depends_on [[Nowhere]]
- relates_to [[Harbor refunds]]
`;
const FILES = {
  'vaults/org/odd/odd.md': ODD,
  'vaults/org/odd/small.md':
    '---\ntitle: Small log\nderived: true\n---\n# Small log\n\n- [fact] A line #stated (by:alice 2026-02-02) (unsourced - log) (2026-02-02)\n',
  'vaults/org/log/log.md': `---\ntitle: Log\nderived: true\n---\n# Log\n\n${LONG}`,
  'exograph.toml':
    'schema = 2\norganisation = "harbor-works"\n\n[people.alice]\nteams = ["harbor"]\n\n[legacy]\nalice = "human"\n',
  [`${DIR}/sources/meetings/harbor-sync-2026-02-02.md`]:
    '---\ntitle: Harbor sync 2026-02-02\ntype: source\n---\nm1 Alice: the limit is 50 euros.\n',
  [`${DIR}/sources/meetings/harbor-call-2026-02-13.md`]:
    '---\ntitle: Harbor call 2026-02-13\ntype: source\n---\nm1 Alice: 80 euros from the 16th.\n',
  [`${DIR}/${REFUNDS}`]: `---
title: Harbor refunds
type: decision
derived: true
---
# Harbor refunds

- ${FIFTY}
- ${EIGHTY}

## Relations

- relates_to [[Harbor shipping]]
- see code://example.test/harbor/pay/src/a.rs@4f2a9c0d1e5b7a8c9d0e1f2a3b4c5d6e7f8a9b0c
`,
  [`${DIR}/${SHIPPING}`]: `---
title: Harbor shipping
type: decision
derived: true
---
# Harbor shipping

- ${WEEKDAYS}
- ${DISPUTE}
`,
};

describe.skipIf(BIN === '')('against a real server', () => {
  let root = '';
  let server;
  let client;

  beforeAll(async () => {
    root = mkdtempSync(join(tmpdir(), 'exograph-history-'));
    for (const [path, text] of Object.entries(FILES)) {
      mkdirSync(dirname(join(root, path)), { recursive: true });
      writeFileSync(join(root, path), text);
    }
    server = spawn(BIN, ['ui', '--root', root, '--as', 'person:alice', '--port', '0'], {
      stdio: ['ignore', 'ignore', 'pipe'],
    });
    const link = await new Promise((resolve, reject) => {
      server.on('error', reject);
      server.on('exit', () => reject(new Error('the server ended before it gave its link')));
      createInterface({ input: server.stderr }).on('line', (line) => {
        const found = /(http:\/\/\S+?)\/#token=(\S+)/.exec(line);
        if (found) resolve({ baseUrl: found[1], token: found[2] });
      });
    });
    client = createClient({ baseUrl: link.baseUrl, getToken: () => link.token });
  }, 30_000);

  afterAll(() => {
    server?.kill();
    if (root) rmSync(root, { recursive: true, force: true });
  });

  it.each(['effective', 'knowledge'])(
    'gives the history of the synthetic one, by %s',
    async (time) => {
      const request = { scope: { vaults: [HARBOR] }, ...YEAR, time };
      const today = () => '2026-12-31';
      const calls = [];
      const recording = {
        get: (route, query, options) => {
          calls.push({ route, query });
          return client.get(route, query, options);
        },
        call: (route, args, options) => {
          calls.push({ route, args });
          return client.call(route, args, options);
        },
      };
      const reader = new HistoryReader(recording, await client.session(), { today });
      const real = await reader.load(request);
      const synthetic = new SyntheticServer(withRealIds(HARBOR_VAULTS));
      const invented = await readerFor(synthetic, [HARBOR]).load(request);
      // Whole: every note, link, id, date, count, place and gap.
      expect(real).toEqual(invented);
      expect(real.frames.length).toBeGreaterThan(4);
      const sorted = (all) => all.map((call) => JSON.stringify(call)).sort();
      expect(sorted(calls)).toEqual(sorted(synthetic.calls));
      // Nothing changed, so a second load takes the listing alone.
      const again = await reader.load(request);
      expect(again.frames).toEqual(real.frames);
      expect(again.requests.sent).toBe(1);
    },
  );

  it('lists the case as the synthetic one does', async () => {
    const synthetic = new SyntheticServer(withRealIds(HARBOR_VAULTS));
    const query = { vault: HARBOR };
    for (const asked of [query, { ...query, as_of: '2026-02-20' }]) {
      const real = await client.get('graph', asked);
      const invented = await synthetic.get('graph', asked);
      const listed = ({ vaults, edges, ticks }) => ({
        // The server gives anchors last.
        edges: edges.map(edgeId).sort(),
        ticks,
        // Whether a note cites, is anchored or drifted is nothing the reader looks at.
        notes: vaults[0].folders.flatMap((f) =>
          f.notes.map(({ cites, anchored, drifted, ...note }) => note),
        ),
      });
      expect(listed(real)).toEqual(listed(invented));
    }
  });

  it.each(['effective', 'knowledge'])(
    'takes no odd pointer for a sign that the vault changed, by %s',
    async (time) => {
      const viewer = await client.session();
      const reader = new HistoryReader(client, viewer, { today: () => '2026-12-31' });
      const request = { scope: { vaults: ['org'], folder: 'odd' }, ...YEAR, time };
      const { frames, changes } = await reader.load(request);
      expect(frames.map((f) => f.state)).toEqual(frames.map(() => 'whole'));
      expect(frames.at(-1).nodes).toHaveLength(2);
      expect(frames.at(-1).undatedEdges).toHaveLength(1);
      expect(changes).toEqual({ days: 4, known: true });
      expect((await reader.load(request)).requests.sent).toBe(1);
    },
  );

  it('reads a note that takes several answers', async () => {
    const viewer = { vaults: { read: ['org'], write: [] } };
    const reads = [];
    const counting = {
      get: client.get,
      call: (route, args, options) => {
        reads.push(args.max_lines);
        return client.call(route, args, options);
      },
    };
    const { frames } = await new HistoryReader(counting, viewer).load({
      scope: { vaults: ['org'], folder: 'log' },
      ...YEAR,
      to: '2026-03-01',
      time: 'knowledge',
    });
    expect(frames.at(-1)).toMatchObject({ state: 'whole', nodes: [{ lines: 900 }] });
    expect(new Set(frames.at(-1).nodes[0].applyingIds).size).toBe(900);
    // The first answer was too large, so fewer lines were asked for at a time.
    expect(Math.min(...reads)).toBeLessThan(400);
  });

  it('is told that a vault is closed as the reader expects', async () => {
    const viewer = { vaults: { read: ['team/quay'], write: [] } };
    const { frames } = await new HistoryReader(client, viewer).load({
      scope: { vaults: ['team/quay'] },
      ...YEAR,
      time: 'effective',
    });
    expect(frames[0].coverage[0]).toMatchObject({ state: 'none', gaps: ['access'] });
  });
});
