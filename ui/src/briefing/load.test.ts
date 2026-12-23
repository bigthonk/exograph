import { describe, expect, it } from 'vitest';

import { ApiError } from '../api/client';
import type { Graph, ReadResult, Review } from '../api/generated';
import { isWatched, loadProject } from './load';
import {
  DESK,
  HARBOR,
  LINE,
  PROJECT,
  REFUNDS,
  SHIPPING,
  VAULT,
  harborClient,
  harborRead,
} from './testing';

const WHOLE = { vault: VAULT, folder: null };

function harborGraph(): Graph {
  const [page] = HARBOR.vaults[VAULT] ?? [];
  if (!page) throw new Error('no captured graph');
  return page;
}

describe('reading a project', () => {
  it('reads the notes of the folder, and the project part of the review queue', async () => {
    const api = harborClient();
    const loaded = await loadProject(api, PROJECT);
    expect(loaded.listed.map((n) => n.path)).toEqual([REFUNDS, SHIPPING]);
    expect(loaded.notes.map((n) => n.path)).toEqual([REFUNDS, SHIPPING]);
    expect(loaded.folders).toEqual([
      { path: 'decisions', notes: 2 },
      { path: 'ops', notes: 1 },
    ]);
    // The queue lists every readable vault; only this folder's item is kept.
    expect(HARBOR.review.inference[0]?.items).toHaveLength(3);
    expect(loaded.review.inference.map((i) => i.line_id)).toEqual([LINE.inference]);
    expect(loaded.review.drift).toEqual([]);
    expect(loaded.gaps).toEqual([]);
  });

  it('asks only for what it shows, and writes nothing', async () => {
    const api = harborClient();
    await loadProject(api, PROJECT);
    expect(api.calls).toEqual([
      { route: 'graph', args: { vault: VAULT, folder: 'decisions' } },
      { route: 'read', args: { vault: VAULT, note: REFUNDS, verbosity: 'detailed' } },
      { route: 'read', args: { vault: VAULT, note: SHIPPING, verbosity: 'detailed' } },
      { route: 'review', args: { kind: 'inference', limit: 200 } },
      { route: 'review', args: { kind: 'drift', limit: 200 } },
    ]);
  });

  it('reads a whole vault when no folder is named', async () => {
    const loaded = await loadProject(harborClient(), WHOLE);
    expect(loaded.notes.map((n) => n.path)).toEqual([REFUNDS, SHIPPING, DESK]);
    expect(loaded.review.inference.map((i) => i.line_id)).toEqual([LINE.inference, LINE.deskHunch]);
  });

  it('keeps each line with its text and both of its times', async () => {
    const loaded = await loadProject(harborClient(), PROJECT);
    const refunds = loaded.notes.find((n) => n.path === REFUNDS);
    const late = refunds?.lines.find((l) => l.loc.line_id === LINE.late);
    expect(late).toMatchObject({ written: '2026-03-10', valid: { from: '2026-02-16' } });
    expect(refunds?.text.get(late?.loc.lines?.[0] ?? 0)).toContain('refund limit is 80 euros');
    expect(refunds?.title).toBe('Harbor refunds');
  });

  it('rejects when the project cannot be listed at all', async () => {
    const down = new ApiError(409, 'not_indexed', 'the index is not built yet');
    const api = harborClient({ override: ({ route }) => (route === 'graph' ? down : undefined) });
    await expect(loadProject(api, PROJECT)).rejects.toBe(down);
  });
});

describe('what was not read is a gap', () => {
  it('names the notes the budget left unread, the watched ones first in line', async () => {
    const loaded = await loadProject(harborClient(), WHOLE, { budget: { notes: 2 } });
    // The desk note holds a decision too, so it counts as watched.
    expect(loaded.notes.map((n) => n.path)).toEqual([REFUNDS, SHIPPING]);
    expect(loaded.gaps).toEqual([{ kind: 'unread', count: 1, watched: 1 }]);
  });

  it('reads a pinned note before any other', async () => {
    const loaded = await loadProject(harborClient(), WHOLE, {
      budget: { notes: 1 },
      first: [DESK],
    });
    expect(loaded.notes.map((n) => n.path)).toEqual([DESK]);
    expect(loaded.gaps).toEqual([{ kind: 'unread', count: 2, watched: 2 }]);
  });

  it('reads notes without decisions last, and says when one was left', async () => {
    const graph = harborGraph();
    const plain: Graph = {
      ...graph,
      vaults: graph.vaults.map((v) => ({
        ...v,
        folders: (v.folders ?? []).map((f) => ({
          ...f,
          notes: f.notes.map((n) => (n.path === REFUNDS ? { ...n, categories: ['fact'] } : n)),
        })),
      })),
    };
    expect(isWatched({ categories: ['fact'] })).toBe(false);
    const api = harborClient({ override: ({ route }) => (route === 'graph' ? plain : undefined) });
    const loaded = await loadProject(api, WHOLE, { budget: { notes: 2 } });
    expect(loaded.notes.map((n) => n.path)).toEqual([SHIPPING, DESK]);
    expect(loaded.gaps).toEqual([{ kind: 'unread', count: 1, watched: 0 }]);
  });

  it('keeps going when one note cannot be read', async () => {
    const refused = new ApiError(500, 'internal', 'the note could not be opened');
    const api = harborClient({
      override: ({ route, args }) =>
        route === 'read' && (args as { note: string }).note === SHIPPING ? refused : undefined,
    });
    const loaded = await loadProject(api, PROJECT);
    expect(loaded.notes.find((n) => n.path === REFUNDS)?.lines).toHaveLength(4);
    expect(loaded.notes.find((n) => n.path === SHIPPING)?.lines).toEqual([]);
    expect(loaded.gaps).toEqual([
      { kind: 'note', note: SHIPPING, title: 'Harbor shipping', error: refused },
    ]);
  });

  it('follows a long note span by span, up to its budget', async () => {
    const whole = harborRead(REFUNDS);
    const lines = whole.lines ?? [];
    const asked: unknown[] = [];
    const api = harborClient({
      override: ({ route, args }) => {
        if (route !== 'read' || (args as { note: string }).note !== REFUNDS) return undefined;
        asked.push((args as { lines?: unknown }).lines);
        const first = (args as { lines?: [number, number] }).lines === undefined;
        const part: ReadResult = {
          ...whole,
          text: first ? whole.text.split('\n').slice(0, 13).join('\n') : '',
          lines: first ? lines.slice(0, 2) : lines.slice(2),
          truncated: true,
          next: first ? [14, 400] : [401, 800],
        };
        return part;
      },
    });
    const loaded = await loadProject(api, PROJECT, { budget: { spans: 2 } });
    expect(asked).toEqual([undefined, [14, 400]]);
    expect(loaded.notes.find((n) => n.path === REFUNDS)?.lines).toHaveLength(4);
    expect(loaded.gaps).toEqual([{ kind: 'note', note: REFUNDS, title: 'Harbor refunds' }]);
  });

  it('says when the list of notes stops before its end', async () => {
    const graph = harborGraph();
    const more: Graph = { ...graph, more: true, cursor: 'next' };
    const late = new ApiError(410, 'cursor_expired', 'the listing changed');
    const api = harborClient({
      override: ({ route, args }) =>
        route !== 'graph'
          ? undefined
          : (args as { cursor?: string }).cursor === undefined
            ? more
            : late,
    });
    const loaded = await loadProject(api, WHOLE);
    expect(loaded.gaps).toEqual([{ kind: 'listing', listed: 3, total: 3, error: late }]);
    // What was listed is still read.
    expect(loaded.notes).toHaveLength(3);
  });

  it('stops listing at its budget of pages, and says so', async () => {
    const graph = harborGraph();
    const api = harborClient({
      override: ({ route }) =>
        route === 'graph' ? { ...graph, more: true, cursor: 'again' } : undefined,
    });
    const loaded = await loadProject(api, WHOLE, { budget: { graphPages: 2 } });
    expect(api.calls.filter((c) => c.route === 'graph')).toHaveLength(2);
    // The same page twice lists each note once.
    expect(loaded.gaps[0]).toEqual({ kind: 'listing', listed: 3, total: 3 });
    expect(loaded.listed.map((n) => n.path)).toEqual([REFUNDS, SHIPPING, DESK]);
  });

  it('says when the review queue has more than it read', async () => {
    const [page] = HARBOR.review.inference;
    if (!page) throw new Error('no captured queue');
    const long: Review = { ...page, total: 900, more: true, cursor: 'next' };
    const api = harborClient({
      override: ({ route, args }) =>
        route === 'review' && (args as { kind: string }).kind === 'inference' ? long : undefined,
    });
    const loaded = await loadProject(api, PROJECT, { budget: { reviewPages: 2 } });
    expect(loaded.gaps).toEqual([{ kind: 'queue', queue: 'inference', read: 6, total: 900 }]);
    expect(api.calls.filter((c) => c.route === 'review').map((c) => c.args)).toEqual([
      { kind: 'inference', limit: 200 },
      { kind: 'inference', limit: 200, cursor: 'next' },
      { kind: 'drift', limit: 200 },
    ]);
  });

  it('says when a review queue cannot be read, and still gives the rest', async () => {
    const busy = new ApiError(503, 'internal', 'the server is busy');
    const api = harborClient({
      override: ({ route, args }) =>
        route === 'review' && (args as { kind: string }).kind === 'drift' ? busy : undefined,
    });
    const loaded = await loadProject(api, PROJECT);
    expect(loaded.review.inference).toHaveLength(1);
    expect(loaded.gaps).toEqual([
      { kind: 'queue', queue: 'drift', read: 0, total: null, error: busy },
    ]);
  });

  it('says when the server shortened an answer', async () => {
    const graph = harborGraph();
    const whole = harborRead(REFUNDS);
    const [page] = HARBOR.review.inference;
    if (!page) throw new Error('no captured queue');
    const api = harborClient({
      override: ({ route, args }) =>
        route === 'graph'
          ? { ...graph, cut: true }
          : route === 'read' && (args as { note: string }).note === REFUNDS
            ? { ...whole, cut: true }
            : route === 'review' && (args as { kind: string }).kind === 'inference'
              ? { ...page, cut: true }
              : undefined,
    });
    const loaded = await loadProject(api, WHOLE);
    expect(loaded.gaps).toEqual([
      { kind: 'cut', what: 'listing' },
      { kind: 'cut', what: 'note', note: REFUNDS },
      { kind: 'cut', what: 'inference' },
    ]);
  });

  it('stops when the page goes away', async () => {
    const controller = new AbortController();
    const api = harborClient();
    const loading = loadProject(api, PROJECT, { signal: controller.signal });
    controller.abort();
    await expect(loading).rejects.toMatchObject({ name: 'AbortError' });
    expect(api.calls).toHaveLength(1);
  });
});
