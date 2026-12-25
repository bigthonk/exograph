import { expect, it, vi } from 'vitest';

import { rulesOf } from '../../briefing/rediscovery/exclusions';
import { SCOPES, SESSION, TODAY, VAULT, World } from '../../recap/review/testing';
import * as movie from '../movie';
import { makeFile, type Look } from './file';
import { shareReader } from './read';
import { publicModels } from './selection';

vi.mock('../movie', { spy: true });

const LOOK: Look = { kind: 'movie', format: 'png', theme: 'light', gentle: false };

it.each(['still', 'video'] as const)('describes no more than a %s shows', async (kind) => {
  const made = {
    ...{ blob: new Blob(['x']), fileName: 'graph-timelapse.x', width: 1280, height: 720 },
    ...{ description: 'As drawn.', kind, reason: 'no-encoder' },
  };
  vi.mocked(movie.exportMovie).mockResolvedValue(made as never);
  const { signal } = new AbortController();
  const ends = { before: '2026-12-20', after: TODAY };
  const reading = await shareReader(new World().api, SCOPES)(ends, rulesOf({}), SESSION, signal);
  const models = publicModels(reading, new Set([VAULT]));
  const { words, still } = await makeFile(models, LOOK, signal, () => undefined);
  expect(words).toMatch(/50–199.*As drawn\.$/);
  // The closing picture has one end on it, so its words tell nothing of the other.
  expect(words.includes('10–49')).toBe(kind === 'video');
  expect(still).toBe(kind === 'video' ? null : 'no-encoder');
});
