// The page that runs the read-only rendering profile (profile.ts) in the browser the
// Atlas runs in: it lists one vault through the typed client, as the Atlas does, times
// each production stage on its answers, and shows the table. The benchmark reads the
// same numbers from `window.__exographAtlasProfile`.

import { useEffect, useState } from 'react';

import { ApiError, type ApiClient } from '../../../api/client';
import { MEMORY_CAP } from '../../data';
import { readPalette } from '../../render';
import type { GraphEdge, GraphFolder, GraphQuery } from '../../types';
import { runProfile, type ProfileInput, type StageTime } from './profile';
import type { FolderCount } from './stable-layout';

export interface ProfileResult {
  vault: string;
  /** Notes listed. */
  notes: number;
  /** How long each page of the listing took to arrive and parse, in milliseconds. */
  pages: number[];
  stages: StageTime[];
}

declare global {
  interface Window {
    __exographAtlasProfile?: ProfileResult;
  }
}

const VIEWPORT = { width: 1440, height: 900 };
/**
 * Notes listed at most: three times what the page may hold, to show what lifting the
 * cap would cost without listing a very large vault to its end.
 */
const MOST_NOTES = MEMORY_CAP * 3;
/** A listing the vault changed under is started again this many times. */
const RESTARTS = 3;

async function listVault(
  api: Pick<ApiClient, 'get'>,
  vault: string,
  signal: AbortSignal,
): Promise<{ input: ProfileInput; pages: number[] }> {
  const overview = await api.get('graph', {}, { signal });
  for (let attempt = 0; ; attempt++) {
    const folders = new Map<string, GraphFolder>();
    const edges: GraphEdge[] = [];
    const pages: number[] = [];
    let folderIndex: FolderCount[] | null = null;
    let sources: ProfileInput['sources'] = [];
    let cursor: string | undefined;
    let listed = 0;
    try {
      for (;;) {
        const query: GraphQuery = { vault };
        if (cursor !== undefined) query.cursor = cursor;
        const from = performance.now();
        const page = await api.get('graph', query, { signal });
        pages.push(performance.now() - from);
        const answer = page.vaults.find((v) => v.id === vault);
        for (const folder of answer?.folders ?? []) {
          listed += folder.notes.length;
          const had = folders.get(folder.path);
          folders.set(
            folder.path,
            had ? { path: folder.path, notes: [...had.notes, ...folder.notes] } : folder,
          );
        }
        if (cursor === undefined) {
          sources = answer?.sources ?? [];
          folderIndex = answer?.folder_index?.map(({ path, notes }) => ({ path, notes })) ?? null;
        }
        edges.push(...page.edges);
        if (!page.more || page.cursor === undefined || listed >= MOST_NOTES) break;
        cursor = page.cursor;
      }
    } catch (error) {
      if (error instanceof ApiError && error.code === 'cursor_expired' && attempt < RESTARTS)
        continue;
      throw error;
    }
    return {
      input: {
        vaults: overview.vaults.map((v) => ({ id: v.id, notes: v.notes })),
        reefs: overview.reefs.map((r) => r.repo),
        vault,
        folders: [...folders.values()],
        folderIndex,
        sources,
        edges,
      },
      pages,
    };
  }
}

export function Profile({ api, vault }: { api: Pick<ApiClient, 'get'>; vault: string }) {
  const [state, setState] = useState<
    | { phase: 'listing' }
    | { phase: 'done'; result: ProfileResult }
    | { phase: 'error'; message: string }
  >({ phase: 'listing' });

  useEffect(() => {
    const controller = new AbortController();
    void (async () => {
      try {
        const { input, pages } = await listVault(api, vault, controller.signal);
        const notes = input.folders.reduce((sum, f) => sum + f.notes.length, 0);
        const canvas = document.createElement('canvas');
        canvas.width = VIEWPORT.width;
        canvas.height = VIEWPORT.height;
        const ctx = canvas.getContext('2d', { willReadFrequently: false });
        if (!ctx) throw new Error('This browser gave no 2D canvas.');
        // Half of what the page holds, all of it, and every note listed (up to MOST_NOTES).
        const sizes = [
          ...new Set([MEMORY_CAP / 2, MEMORY_CAP, notes].map((s) => Math.min(s, notes))),
        ];
        const stages = runProfile(input, sizes, ctx, VIEWPORT, readPalette());
        const result = { vault, notes, pages, stages };
        window.__exographAtlasProfile = result;
        setState({ phase: 'done', result });
      } catch (error) {
        if (controller.signal.aborted) return;
        setState({
          phase: 'error',
          message: error instanceof Error ? error.message : String(error),
        });
      }
    })();
    return () => {
      controller.abort();
    };
  }, [api, vault]);

  return (
    <main className="min-h-screen bg-bg p-6 text-fg" data-profile={state.phase}>
      <h1 className="text-lg text-fg">Atlas rendering profile: {vault}</h1>
      {state.phase === 'listing' ? (
        <p role="status" className="mt-2 text-sm text-fg-muted">
          Listing the vault and timing each stage.
        </p>
      ) : state.phase === 'error' ? (
        <p role="alert" className="mt-2 text-sm text-fg">
          The profile could not run: {state.message}
        </p>
      ) : (
        <table className="mt-4 text-sm tabular-nums">
          <caption className="pb-2 text-left text-fg-muted">
            {state.result.notes.toLocaleString('en-US')} notes listed in {state.result.pages.length}{' '}
            pages. Each time is the mean of its runs.
          </caption>
          <thead>
            <tr className="text-left text-fg-muted">
              <th className="pr-6 font-medium">Stage</th>
              <th className="pr-6 font-medium">Notes</th>
              <th className="pr-6 font-medium">Milliseconds</th>
              <th className="font-medium">Runs</th>
            </tr>
          </thead>
          <tbody>
            {state.result.stages.map((stage) => (
              <tr key={`${stage.stage}:${stage.notes}`}>
                <td className="pr-6">{stage.stage}</td>
                <td className="pr-6">{stage.notes.toLocaleString('en-US')}</td>
                <td className="pr-6">{stage.ms.toFixed(2)}</td>
                <td>{stage.runs}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </main>
  );
}
