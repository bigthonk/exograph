import { expect, it } from 'vitest';

import { rulesOf } from '../../briefing/rediscovery/exclusions';
import { SCOPES, SESSION, TODAY, VAULT, World, HIDDEN, SMALL } from '../../recap/review/testing';
import { shareReader } from './read';
import {
  accessKey,
  approvalKey,
  noteKey,
  publicModels,
  vaultRows,
  type ShareReading,
} from './selection';

const ENDS = { before: '2026-12-20', after: TODAY };
const NONE = rulesOf({});
const pick = (vaults: string[]) => new Set(vaults);
const readOf = (world: World, rules = NONE) =>
  shareReader(world.api, SCOPES)(ENDS, rules, SESSION, new AbortController().signal);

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

it.each<[string, { vault: string; path: string }, string[]]>([
  ['a vault out of reach', { vault: HIDDEN, path: 'secret' }, [VAULT, HIDDEN]],
  ['an unticked vault', { vault: 'org', path: 'more' }, [VAULT]],
  ['a source', { vault: VAULT, path: 'sources' }, [VAULT]],
])('never counts %s', async (_name, { vault, path }, ticked) => {
  const reading = await readOf(new World());
  const [like] = reading.before.notes.filter((note) => note.valid_lines > 0);
  if (!like) throw new Error('no note');
  // Enough to go from the first size, of 15 notes, to the last one.
  const more = Array.from({ length: 200 }, (_, i) => ({ ...like, vault, path: `${path}/${i}.md` }));
  const notes = [...reading.before.notes, ...more];
  const mixed: ShareReading = { ...reading, before: { ...reading.before, notes } };
  expect(publicModels(mixed, pick(ticked)).before?.band).toBe('10–49');
  expect(vaultRows(mixed).find((row) => row.vault === VAULT)?.before).toBe(15);
  expect(vaultRows(mixed).map((row) => row.vault)).not.toContain(HIDDEN);
  // The same notes under a plain path of the ticked vault do count.
  const plain = more.map((note, i) => ({ ...note, vault: VAULT, path: `more/${i}.md` }));
  const counted = { ...reading.before, notes: [...reading.before.notes, ...plain] };
  expect(publicModels({ ...reading, before: counted }, pick([VAULT])).before?.band).toBe('200+');
});

it.each([
  ['folder', { folders: ['canary-week'] }],
  ['word in the title or path', { words: ['CANARY-WEEK'] }],
  ['note', { notes: Array.from({ length: 55 }, (_, i) => `canary-week/canary-file-${i}`) }],
])('leaves out an excluded %s', async (_name, exclusions) => {
  const reading = await readOf(new World(), rulesOf(exclusions));
  expect(publicModels(reading, pick([VAULT])).after?.band).toBe('10–49');
  // The 55 notes, and an old one that links to them.
  expect(vaultRows(reading)[0]).toMatchObject({ before: 14, after: 14, excluded: 56 });
});

it('tells what it left out at either end, once for each note', async () => {
  const world = new World();
  const reading = await readOf(world, rulesOf({ words: ['zebra'] }));
  const [first, second] = reading.before.notes.filter((note) => note.valid_lines > 0);
  if (!first || !second) throw new Error('no notes');
  const gone = new Set([noteKey(VAULT, first.path), noteKey(VAULT, second.path)]);
  // In effect before the period, and one of them no more at its end.
  const notes = reading.after.notes.map((n) =>
    n.path === first.path ? { ...n, valid_lines: 0 } : n,
  );
  const left: ShareReading = {
    ...reading,
    before: { ...reading.before, unchecked: gone },
    after: { ...reading.after, notes, unchecked: gone },
  };
  expect(vaultRows(left)[0]).toMatchObject({ before: 13, after: 68, unchecked: 2, excluded: 0 });
});

it('makes nothing from a listing that is not whole, or holds a cut note', async () => {
  const reading = await readOf(new World());
  // One end that is not whole says nothing sure about the other.
  for (const end of ['before', 'after'] as const) {
    const partial = { ...reading, [end]: { ...reading[end], complete: false } };
    expect(publicModels(partial, pick([VAULT]))).toEqual({ before: null, after: null });
  }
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
  // A note that counts already gets another title.
  const [note] = world.notes;
  if (!note) throw new Error('no note');
  note.title = 'Another';
  const renamed = await key();
  expect(renamed).not.toBe(first);
  world.write(VAULT);
  const second = await key();
  expect(second).not.toBe(renamed);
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
