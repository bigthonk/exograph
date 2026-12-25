import { expect, it } from 'vitest';

import { rulesOf } from '../../briefing/rediscovery/exclusions';
import { SCOPES, TODAY, VAULT, World, HIDDEN, SMALL } from '../../recap/review/testing';
import { shareReader } from './read';
import {
  accessKey,
  approvalKey,
  publicModels,
  vaultRows,
  type Choice,
  type ShareReading,
} from './selection';

const ENDS = { before: '2026-12-20', after: TODAY };
const NONE = rulesOf({});
const pick = (vaults: string[], rules = NONE): Choice => ({ vaults: new Set(vaults), rules });
const readOf = (world: World) => shareReader(world.api, SCOPES)(ENDS, new AbortController().signal);

it('makes the two templates of a ticked vault, and nothing until one is ticked', async () => {
  const reading = await readOf(new World());
  const models = publicModels(reading, pick([VAULT]));
  expect([models.before?.band, models.after?.band]).toEqual(['10–49', '50–199']);
  expect(publicModels(reading, pick([]))).toEqual({ before: null, after: null });
  expect(publicModels(reading, pick([SMALL]))).toEqual({ before: null, after: null });
});

it('gives the same bytes whatever the counted notes are called or hold', async () => {
  const world = new World();
  const plain = JSON.stringify(publicModels(await readOf(world), pick([VAULT])));
  world.notes = world.notes.map((note, i) => ({ ...note, path: `other-${i}/x.md` }));
  world.pageSize = 7;
  expect(JSON.stringify(publicModels(await readOf(world), pick([VAULT])))).toBe(plain);
});

it('never counts a vault out of reach, an unticked one or a source', async () => {
  const reading = await readOf(new World());
  const extra = (vault: string, path: string) =>
    reading.after.notes
      .slice(0, 30)
      .map((note, i) => ({ ...note, vault, path: `${path}/${i}.md` }));
  const mixed: ShareReading = {
    ...reading,
    before: {
      ...reading.before,
      notes: [
        ...reading.before.notes,
        ...extra(HIDDEN, 'secret'),
        ...extra(VAULT, 'sources').map((n) => ({ ...n, valid_lines: 1 })),
        ...extra('org', 'more').map((n) => ({ ...n, valid_lines: 1 })),
      ],
    },
  };
  // 15 notes and not 45 or more, so the band before the period is the first one.
  expect(publicModels(mixed, pick([VAULT, HIDDEN]))).toEqual(
    publicModels(reading, pick([VAULT, HIDDEN])),
  );
  expect(vaultRows(mixed, NONE).map((row) => row.vault)).not.toContain(HIDDEN);
});

it.each([
  ['folder', { folders: ['canary-week'] }],
  ['word in the title or path', { words: ['CANARY-WEEK'] }],
  ['note', { notes: Array.from({ length: 55 }, (_, i) => `canary-week/canary-file-${i}`) }],
])('leaves out an excluded %s', async (_name, exclusions) => {
  const reading = await readOf(new World());
  const rules = rulesOf(exclusions);
  expect(publicModels(reading, pick([VAULT], rules)).after?.band).toBe('10–49');
  expect(vaultRows(reading, rules)[0]).toMatchObject({ before: 15, after: 15, excluded: 55 });
});

it('makes nothing from a listing that is not whole, or holds a cut note', async () => {
  const reading = await readOf(new World());
  const partial = { ...reading, after: { ...reading.after, complete: false } };
  expect(publicModels(partial, pick([VAULT])).after).toBeNull();
  const [first, ...rest] = reading.after.notes;
  if (!first) throw new Error('no note');
  const cut = {
    ...reading,
    after: { ...reading.after, notes: [{ ...first, cut: true as const }, ...rest] },
  };
  expect(publicModels(cut, pick([VAULT])).after).toBeNull();
});

it('takes an approval back for any change of the access or of what counts', async () => {
  const world = new World();
  const choice = pick([VAULT]);
  const key = async () => approvalKey(await readOf(world), choice);
  const first = await key();
  world.pageSize = 9;
  expect(await key()).toBe(first);
  // A vault nobody ticked changes nothing that was approved.
  world.write('org');
  expect(await key()).toBe(first);
  world.write(VAULT);
  const second = await key();
  expect(second).not.toBe(first);
  world.revoke(SMALL);
  expect(await key()).not.toBe(second);
});

it('tells viewers and reaches apart, and not the order of the vaults', () => {
  const { session } = new World();
  const { read } = session.vaults;
  const other = (change: Partial<typeof session>) => accessKey({ ...session, ...change });
  expect(other({ vaults: { ...session.vaults, read: [...read].reverse() } })).toBe(
    accessKey(session),
  );
  expect(other({ caller: { ...session.caller, actor: 'person:bob' } })).not.toBe(
    accessKey(session),
  );
  expect(other({ vaults: { ...session.vaults, read: read.slice(1) } })).not.toBe(
    accessKey(session),
  );
});
