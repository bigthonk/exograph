// The text view's rows (issue 423: preserve a text view while graph data loads): the
// vaults are readable as text from the overview on, a vault's folders from the first
// page of its listing, and each row says how much of what it names is shown.

import { describe, expect, it } from 'vitest';

import { ApiError } from '../../../api/client';
import { listingPages, seededPaths } from '../listing-fixture';
import { mergePages } from '../placement';
import type { ProgressiveSnapshot, ProgressiveVault } from './loader';
import { textRows, vaultStatus, waitStatus } from './text-rows';

const A = 'team/platform';
const paths = seededPaths(A, 120);
const pages = listingPages(A, paths, { pageSize: 50 });

function state(upTo: number, patch: Partial<ProgressiveVault> = {}): ProgressiveVault {
  const listing = mergePages(A, pages.slice(0, upTo));
  return {
    status: upTo === pages.length ? 'ready' : 'loading',
    folderIndex: upTo === 0 ? null : listing.folderIndex,
    folders: listing.folders,
    sources: [],
    edges: [],
    loaded: listing.loaded,
    total: 120,
    pages: upTo,
    partial: false,
    cut: false,
    restarts: 0,
    refreshing: false,
    stale: false,
    error: null,
    ...patch,
  };
}

function snapshot(vault?: ProgressiveVault): ProgressiveSnapshot {
  return {
    status: 'ready',
    overview: {
      vaults: [
        { id: A, notes: 120 },
        { id: 'org', notes: 1 },
      ],
      reefs: [],
      cut: false,
    },
    error: null,
    vaults: new Map(vault ? [[A, vault]] : []),
    held: vault?.loaded ?? 0,
    waitUntil: null,
  };
}

const brief = (rows: ReturnType<typeof textRows>) =>
  rows.filter((r) => r.kind !== 'note').map((r) => `${r.text}: ${r.detail}`);

describe('the text rows', () => {
  it('names every vault before any is listed', () => {
    expect(textRows(snapshot())).toEqual([
      { id: 'v:org', kind: 'vault', level: 1, text: 'org', detail: '1 note', vault: 'org' },
      { id: `v:${A}`, kind: 'vault', level: 1, text: A, detail: '120 notes', vault: A },
    ]);
    expect(textRows({ ...snapshot(), overview: null })).toEqual([]);
  });

  it('names every folder with its count from the first page, and the notes as they come', () => {
    const rows = textRows(snapshot(state(1)));
    expect(brief(rows)).toEqual([
      'org: 1 note',
      `${A}: 50 of 120 notes shown, listing`,
      '(top of the vault): 1 note, not listed yet',
      'decisions: 36 notes',
      'glossary: 6 notes',
      'incidents: 8 of 18 notes shown',
      'people: 7 notes, not listed yet',
      'projects: 12 notes, not listed yet',
      'research: 4 notes, not listed yet',
      'runbooks: 12 notes, not listed yet',
      'services: 24 notes, not listed yet',
    ]);
    const notes = rows.filter((r) => r.kind === 'note');
    expect(notes).toHaveLength(50);
    expect(notes[0]).toMatchObject({ level: 3, detail: '4 lines', vault: A });
    expect(notes[0]?.key).toBe(`${A}\u0000${paths.find((p) => p.startsWith('decisions/')) ?? ''}`);
    // Ids are unique: the list is keyed by them.
    expect(new Set(rows.map((r) => r.id)).size).toBe(rows.length);
  });

  it('lists every note when the listing is whole', () => {
    const rows = textRows(snapshot(state(3)));
    expect(rows.filter((r) => r.kind === 'note')).toHaveLength(120);
    expect(brief(rows).slice(1, 4)).toEqual([
      `${A}: 120 notes`,
      '(top of the vault): 1 note',
      'decisions: 36 notes',
    ]);
  });

  it('says what a vault that stopped at the cap does not show', () => {
    const rows = textRows(snapshot(state(1, { status: 'ready', partial: true })));
    expect(brief(rows)).toContain(`${A}: 50 of 120 notes shown`);
    expect(brief(rows)).toContain('services: 24 notes, not loaded');
  });

  it('says when a vault is being checked, may be out of date, was cut, or failed', () => {
    const detail = (patch: Partial<ProgressiveVault>, upTo = 3) =>
      textRows(snapshot(state(upTo, patch))).find((r) => r.id === `v:${A}`)?.detail;
    expect(detail({ refreshing: true })).toBe('120 notes, checking for changes');
    expect(detail({ stale: true, cut: true })).toBe(
      '120 notes, may be out of date, cut by the server',
    );
    expect(detail({ status: 'error', error: new ApiError(500, 'internal', 'Broken.') }, 0)).toBe(
      '120 notes, could not be listed',
    );
  });
});

describe('the status line', () => {
  it('says how much of the vault is shown, and why not all of it', () => {
    expect(vaultStatus(A, undefined, 2000)).toBe(`${A}: not listed yet.`);
    expect(vaultStatus(A, state(1), 2000)).toBe(`${A}: 50 of 120 notes shown, listing.`);
    expect(vaultStatus(A, state(3), 2000)).toBe(`${A}: 120 of 120 notes shown.`);
    expect(vaultStatus(A, state(1, { status: 'ready', partial: true }), 50)).toBe(
      `${A}: 50 of 120 notes shown. The map keeps at most 50 notes; the folders not loaded are named in the list.`,
    );
  });

  it('says when the listing started again, is out of date, was cut, or failed', () => {
    expect(vaultStatus(A, state(2, { restarts: 1 }), 2000)).toBe(
      `${A}: 100 of 120 notes shown, listing. The vault changed while it was listed; the listing started again 1 time.`,
    );
    expect(vaultStatus(A, state(3, { restarts: 9, stale: true, refreshing: true }), 2000)).toBe(
      `${A}: 120 of 120 notes shown. Checking for changes. The vault changed while it was listed; the listing started again 9 times. Some notes shown may be out of date.`,
    );
    expect(vaultStatus(A, state(3, { cut: true }), 2000)).toContain(
      'The server cut an answer at its size limit; some notes are missing.',
    );
    const broken = new ApiError(500, 'internal', 'Broken.');
    expect(vaultStatus(A, state(0, { status: 'error', error: broken }), 2000)).toBe(
      `${A} could not be listed: Broken. Check for changes tries again.`,
    );
    expect(vaultStatus(A, state(3, { stale: true, error: broken }), 2000)).toBe(
      `${A}: 120 of 120 notes shown. Some notes shown may be out of date. The last listing failed: Broken. Check for changes tries again.`,
    );
  });
});

describe('the wait the server asked for', () => {
  it('is said with the time it ends, and not at all when there is none', () => {
    expect(waitStatus(null)).toBe('');
    expect(waitStatus(new Date(2026, 11, 23, 9, 3, 7).getTime())).toBe(
      'The server asked for time: nothing is asked of it before 09:03:07.',
    );
  });
});
