import { waitFor } from '@testing-library/react';
import { expect, it } from 'vitest';

import { SESSION } from '../../test/fixtures';
import { ambientScene, restingInputs } from '../ambient/fixture';
import { AtlasStore } from '../data';
import { sampleSource } from '../fixture';
import { confirmedRing, ringFrame } from './ring';

it('releases the same synthetic ring regardless of inaccessible notes and fails closed on incomplete data', async () => {
  const session = { ...SESSION, vaults: { read: ['org'], write: [] } };
  const store = new AtlasStore(sampleSource(['org'], { notes: 60 }), ['org']);
  await store.load();
  store.ensureVault('org');
  await waitFor(() => expect(store.getSnapshot().held).toBe(60));
  const snapshot = store.getSnapshot();
  store.dispose();
  const view = { ...restingInputs(ambientScene(['org'], 60)), focusedVault: 'org', snapshot };
  const model = confirmedRing(view, session);
  if (!model) throw new Error('Expected a complete vault');
  expect(ringFrame(model).nodes).toHaveLength(8);
  const notes = new Map(view.scene.notes);
  for (const [id, note] of ambientScene(['team/other'], 500).notes) notes.set(id, note);
  expect(confirmedRing({ ...view, scene: { ...view.scene, notes } }, session)).toEqual(model);
  expect(
    confirmedRing({ ...view, snapshot: { ...snapshot, asOf: '2026-10-01' } }, session),
  ).toBeNull();
  if (!snapshot.overview) throw new Error('Missing overview');
  const overview = { ...snapshot.overview, vaults: [{ id: 'org', notes: 61 }] };
  expect(confirmedRing({ ...view, snapshot: { ...snapshot, overview } }, session)).toBeNull();
  const vault = snapshot.vaults.get('org');
  if (!vault) throw new Error('Missing vault');
  for (const change of [
    { partial: true },
    { refreshing: true },
    { folder: 'one' },
    { total: 61 },
  ]) {
    const vaults = new Map([['org', { ...vault, ...change }]]);
    expect(confirmedRing({ ...view, snapshot: { ...snapshot, vaults } }, session)).toBeNull();
  }
  const filters = { ...view.filters, hiddenVaults: new Set(['org']) };
  expect(confirmedRing({ ...view, filters }, session)).toBeNull();
});
