// Listings shaped as the server answers them, for the tests of this directory: notes
// in path order, `PAGE` to a page, the folder index and the sources on the first page.

import type { Graph, GraphEdge, GraphFolder, GraphNote } from '../types';
import { vaultFiles } from './seed-plan';

export function noteAt(vault: string, path: string, lines = 4): GraphNote {
  return {
    vault,
    path,
    title: path.replace(/\.md$/, ''),
    lines,
    valid_lines: lines,
    cites: false,
    anchored: false,
    prov: { stated: lines, inferred: 0, hunch: 0, none: 0 },
    kinds: { human: 0, ai: lines },
    categories: [],
    drifted: 0,
    superseded: 0,
  };
}

const top = (path: string) => (path.includes('/') ? (path.split('/')[0] ?? '') : '');

/** The note paths of a seeded vault of `notes` notes (seed-plan.ts), in path order. */
export function seededPaths(vault: string, notes: number): string[] {
  const paths: string[] = [];
  for (const file of vaultFiles(vault, notes, 1)) {
    if (!file.path.startsWith('sources/')) paths.push(file.path);
  }
  return paths.sort();
}

export interface ListingOptions {
  pageSize?: number;
  sources?: Array<{ path: string; title: string }>;
  edges?: GraphEdge[];
}

/** The pages of a vault's listing; the cursor of page n is `c<n>`. */
export function listingPages(
  vault: string,
  paths: readonly string[],
  options: ListingOptions = {},
): Graph[] {
  const pageSize = options.pageSize ?? 200;
  const sorted = [...paths].sort();
  const index = new Map<string, number>();
  for (const path of sorted) index.set(top(path), (index.get(top(path)) ?? 0) + 1);
  const pages: Graph[] = [];
  for (let start = 0; start === 0 || start < sorted.length; start += pageSize) {
    const page = sorted.slice(start, start + pageSize);
    const folders = new Map<string, GraphFolder>();
    for (const path of page) {
      const folder = folders.get(top(path)) ?? { path: top(path), notes: [] };
      folder.notes.push(noteAt(vault, path));
      folders.set(folder.path, folder);
    }
    const shown = new Set(page);
    const more = start + pageSize < sorted.length;
    pages.push({
      vaults: [
        {
          id: vault,
          notes: sorted.length,
          folders: [...folders.values()].sort((a, b) => (a.path < b.path ? -1 : 1)),
          ...(start === 0
            ? {
                folder_index: [...index]
                  .map(([path, notes]) => ({ path, notes }))
                  .sort((a, b) => (a.path < b.path ? -1 : 1)),
                sources: options.sources ?? [],
              }
            : { sources: [] }),
        },
      ],
      reefs: [],
      edges: (options.edges ?? []).filter(
        (edge) => edge.from.vault === vault && shown.has(edge.from.note),
      ),
      ticks: [],
      more,
      ...(more ? { cursor: `c${String(pages.length + 1)}` } : {}),
    });
  }
  return pages;
}
