// The reader and the boundary against a real server: a note without a day, one that starts
// later, a source, a vault out of reach, and access that ends before Save.
// Opt in with EXOGRAPH_BIN=<path to an exograph binary built from this branch>.

import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { createInterface } from 'node:readline';

import { afterEach, describe, expect, it } from 'vitest';

import { createClient } from '../../api/client';
import { rulesOf } from '../../briefing/rediscovery/exclusions';
import { shareReader } from './read';
import { approvalKey, noteKey, publicModels } from './selection';

// Without a binary named the test is skipped; a binary named but missing is a failure,
// so a wrong path cannot pass as a skip.
const BIN = process.env.EXOGRAPH_BIN ?? '';
const VAULT = 'team/juniper';
const HIDDEN = 'team/walnut';

/** @type {Set<import('node:child_process').ChildProcess>} */
const children = new Set();
/** @type {string | undefined} */
let root;

/** @param {import('node:child_process').ChildProcess} child */
function stop(child) {
  children.delete(child);
  if (child.exitCode !== null || child.signalCode !== null) return Promise.resolve();
  return new Promise((resolve) => {
    child.once('exit', resolve);
    child.kill('SIGKILL');
  });
}

afterEach(async () => {
  await Promise.all([...children].map(stop));
  if (root) rmSync(root, { recursive: true, force: true, maxRetries: 3 });
  root = undefined;
});

const put = (path, text) => {
  const file = join(root ?? '', path);
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, text);
};
const config = (teams) =>
  put(
    'exograph.toml',
    `schema = 2\norganisation = "juniper-works"\n\n[people.alice]\nteams = [${teams}]\n\n[people.bob]\nteams = ["walnut"]\n`,
  );
const notes = (vault, folder, count, line) => {
  for (let i = 0; i < count; i++) {
    put(
      `vaults/${vault}/${folder}/planted-${i}.md`,
      `---\ntitle: Planted ${folder} ${i}\n---\n\n## Observations\n\n- [fact] ${line} #stated\n`,
    );
  }
};

/** The UI's API as Alice has it. */
async function start() {
  const child = spawn(BIN, ['ui', '--root', root ?? '', '--as', 'person:alice', '--port', '0'], {
    stdio: ['ignore', 'ignore', 'pipe'],
  });
  children.add(child);
  for await (const line of createInterface({ input: child.stderr })) {
    const link = /(http:\/\/\S+)\/#token=(\S+)/.exec(line);
    if (!link) continue;
    child.stderr.resume();
    return { child, api: createClient({ baseUrl: link[1], getToken: () => link[2] }) };
  }
  throw new Error('the server did not print its address');
}

describe.skipIf(BIN === '')('against a real server', () => {
  it('counts what was in effect at each end, and drops an approval when access ends', async () => {
    expect(existsSync(BIN)).toBe(true);
    root = mkdtempSync(join(tmpdir(), 'exograph-recap-'));
    config('"juniper"');
    notes(VAULT, 'old', 12, '@effective:2026-01-05 An old line');
    // A source that is not there: the graph has no edge for it.
    notes(VAULT, 'gone', 1, '@effective:2026-01-05 A line src:[[people/bob]]');
    notes(VAULT, 'week', 230, '@effective:2026-03-10 A line of the week');
    notes(VAULT, 'undated', 60, 'A line without a day');
    notes(VAULT, 'later', 60, '@effective:2026-08-01 A line that starts later');
    notes(HIDDEN, 'secret', 300, '@effective:2026-01-05 A secret line');

    const scopes = [VAULT, HIDDEN].map((vault) => ({ vault, folder: null }));
    const ends = { before: '2026-03-08', after: '2026-03-15' };
    const { signal } = new AbortController();
    const ticked = new Set([VAULT, HIDDEN]);

    const first = await start();
    const viewer = await first.api.session();
    const read = shareReader(first.api, scopes);
    // The server indexes what was put there while it is already answering.
    await expect
      .poll(async () => (await read(ends, rulesOf({}), viewer, signal)).after.notes.length, {
        timeout: 20_000,
      })
      .toBe(363);
    const reading = await read(ends, rulesOf({}), viewer, signal);
    expect(reading.session.vaults.read).not.toContain(HIDDEN);
    expect([reading.before.complete, reading.after.complete]).toEqual([true, true]);
    // More than one page, and each note with its own count for the day asked about.
    const counted = (listing) => listing.notes.filter((note) => note.valid_lines > 0).length;
    expect([counted(reading.before), counted(reading.after)]).toEqual([13, 243]);
    const models = publicModels(reading, ticked);
    expect([models.before?.band, models.after?.band]).toEqual(['10–49', '200+']);
    expect(JSON.stringify(models)).not.toMatch(/planted|juniper|walnut|2026/i);

    const key = noteKey(VAULT, 'week/planted-0.md');
    const handoff = async (rules) =>
      (await read(ends, rules, viewer, signal, undefined, key)).draft;
    expect((await handoff(rulesOf({})))?.claims).toMatchObject([
      { words: 'fact · stated · A line of the week', by: expect.stringContaining('(implicit)') },
    ]);
    expect(await handoff(rulesOf({ notes: ['week/planted-0.md'] }))).toBeUndefined();

    // The words are in the text of the notes and nowhere in their list.
    const wordless = await read(ends, rulesOf({ words: ['of the WEEK'] }), viewer, signal);
    expect(wordless.after.excluded.size).toBe(230);
    expect(publicModels(wordless, ticked).after?.band).toBe('10–49');
    const cited = await read(ends, rulesOf({ folders: ['people'] }), viewer, signal);
    expect([cited.after.excluded.size, cited.after.unchecked.size]).toEqual([1, 0]);

    const approval = approvalKey(reading, ticked);
    const same = await read(ends, rulesOf({}), viewer, signal);
    expect(approvalKey(same, ticked)).toBe(approval);

    await stop(first.child);
    config('');
    const second = await start();
    const later = await shareReader(second.api, scopes)(ends, rulesOf({}), viewer, signal);
    expect(later.after.notes).toEqual([]);
    expect(approvalKey(later, ticked)).not.toBe(approval);
    expect(publicModels(later, ticked)).toEqual({ before: null, after: null });
  }, 60_000);
});
