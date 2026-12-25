// The reader against a real `exograph ui` server, over the same case as the synthetic one
// (synthetic.ts, HARBOR_VAULTS): both must give the same frames.
// Opt in with EXOGRAPH_BIN=<path to an exograph binary built from this branch>.

import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { createInterface } from 'node:readline';

import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { createClient } from '../../api/client';
import { HistoryReader } from './reader';
import { HARBOR, HARBOR_VAULTS, REFUNDS, SHIPPING, SyntheticServer } from './synthetic';
import { linksOf, notesOf, readerFor, YEAR } from './testing';

// Without a binary named the test is skipped; a wrong path fails.
const BIN = process.env.EXOGRAPH_BIN ?? '';

const FIFTY =
  '[decision] The Harbor refund limit is 50 euros #stated (by:alice 2026-02-02) src:[[Harbor sync 2026-02-02]] @m1 (2026-02-02)';
const FIFTY_ID = createHash('sha256').update(FIFTY).digest('hex').slice(0, 12);
const DIR = `vaults/${HARBOR}`;
const FILES = {
  'exograph.toml':
    'schema = 2\norganisation = "harbor-works"\n\n[people.alice]\nteams = ["harbor"]\n',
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
- [supersedes] @effective:2026-02-16 The limit is 80 euros; replaces [[Harbor refunds#^${FIFTY_ID}]] #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)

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

- [decision] Parcels go out on weekdays #stated (by:alice 2026-02-03) src:[[Harbor sync 2026-02-02]] @m1 (2026-02-02)
- [contradiction] Not so for [[Harbor refunds#^${FIFTY_ID}]] #inferred (by:alice 2026-04-01) src:[[Harbor call 2026-02-13]] @m1 (2026-04-01)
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
    'gives the frames of the synthetic one, by %s',
    async (time) => {
      const request = { scope: { vaults: [HARBOR] }, ...YEAR, time };
      const told = ({ frames, changes }) => ({
        changes,
        frames: frames.map((f) => ({
          day: f.day,
          state: f.state,
          notes: notesOf(f),
          links: linksOf(f.edges),
          undated: linksOf(f.undatedEdges),
          dates: f.sourceDates,
          stamps: f.nodes.map((n) => n.stamps),
          coverage: f.coverage,
        })),
      });
      const today = () => '2026-12-31';
      const real = await new HistoryReader(client, await client.session(), { today }).load(request);
      const synthetic = new SyntheticServer(HARBOR_VAULTS);
      expect(told(real)).toEqual(told(await readerFor(synthetic, [HARBOR]).load(request)));
      expect(real.frames.length).toBeGreaterThan(4);
      expect(real.requests.sent).toBe(synthetic.calls.length);
    },
  );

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
