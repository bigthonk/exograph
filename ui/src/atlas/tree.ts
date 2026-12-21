// The tree "Vaults you can read" (design spec 7 and 11) as data: vaults, their top
// folders and notes, with the names, levels and positions assistive technology reads.
// Only expanded branches are listed, so the tree stays small at 1,000+ notes.

import type { VaultState } from './data';
import { noteKey } from './layout';
import type { GraphNote } from './types';

export type TreeKind = 'vault' | 'folder' | 'note';

export interface TreeRow {
  id: string;
  kind: TreeKind;
  level: number;
  setsize: number;
  posinset: number;
  /** What it is called on screen. */
  text: string;
  /** Its accessible name (spec 11). */
  name: string;
  vault: string;
  /** The folder of a folder or note row; "" for the vault's top. */
  folder?: string;
  /** The note of a note row, and its key. */
  note?: GraphNote;
  key?: string;
  /** Children count shown beside the name. */
  count: number;
  expandable: boolean;
  expanded: boolean;
  /** Notes are still loading under this vault. */
  busy: boolean;
  parent: string | null;
}

export function vaultRowId(vault: string): string {
  return `v:${vault}`;
}

export function folderRowId(vault: string, folder: string): string {
  return `f:${vault}\u0000${folder}`;
}

export function noteRowId(key: string): string {
  return `n:${key}`;
}

function plural(n: number, one: string, many: string): string {
  return `${n.toLocaleString()} ${n === 1 ? one : many}`;
}

/** The lines a note shows: on a past date, only those valid then. */
export function shownLines(note: GraphNote, asOf: string | null): number {
  return asOf === null ? note.lines : note.valid_lines;
}

/** The accessible name of a note: "<title>, <n> lines, <vault>" (spec 11). */
export function noteName(note: GraphNote, asOf: string | null): string {
  return `${note.title}, ${plural(shownLines(note, asOf), 'line', 'lines')}, ${note.vault}`;
}

export interface TreeInput {
  vaults: ReadonlyArray<{ id: string; notes: number }>;
  states: ReadonlyMap<string, VaultState>;
  expanded: ReadonlySet<string>;
  asOf: string | null;
  /** Notes the filters let through; the tree lists only those. */
  visible: (note: GraphNote) => boolean;
}

/** The visible rows, in reading order. */
export function treeRows(input: TreeInput): TreeRow[] {
  const rows: TreeRow[] = [];
  const vaults = [...input.vaults].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0));
  vaults.forEach((vault, v) => {
    const id = vaultRowId(vault.id);
    const expanded = input.expanded.has(id);
    const state = input.states.get(vault.id);
    rows.push({
      id,
      kind: 'vault',
      level: 1,
      setsize: vaults.length,
      posinset: v + 1,
      text: vault.id,
      name: `${vault.id}, ${plural(vault.notes, 'note', 'notes')}`,
      vault: vault.id,
      count: vault.notes,
      expandable: vault.notes > 0,
      expanded: expanded && vault.notes > 0,
      busy:
        expanded &&
        (state === undefined || state.status === 'loading') &&
        (state?.loaded ?? 0) === 0,
      parent: null,
    });
    if (!expanded || !state) return;
    const folders = state.folders
      .map((f) => ({ path: f.path, notes: f.notes.filter(input.visible) }))
      .filter((f) => f.notes.length > 0);
    const named = folders.filter((f) => f.path !== '');
    const top = folders.find((f) => f.path === '')?.notes ?? [];
    const siblings = named.length + top.length;
    named.forEach((folder, f) => {
      const fid = folderRowId(vault.id, folder.path);
      const open = input.expanded.has(fid);
      rows.push({
        id: fid,
        kind: 'folder',
        level: 2,
        setsize: siblings,
        posinset: f + 1,
        text: folder.path,
        name: `${folder.path}, ${plural(folder.notes.length, 'note', 'notes')}`,
        vault: vault.id,
        folder: folder.path,
        count: folder.notes.length,
        expandable: true,
        expanded: open,
        busy: false,
        parent: id,
      });
      if (!open) return;
      const notes = [...folder.notes].sort((a, b) => (a.path < b.path ? -1 : 1));
      notes.forEach((note, n) => {
        const key = noteKey(note.vault, note.path);
        rows.push({
          id: noteRowId(key),
          kind: 'note',
          level: 3,
          setsize: notes.length,
          posinset: n + 1,
          text: note.title,
          name: noteName(note, input.asOf),
          vault: vault.id,
          folder: folder.path,
          note,
          key,
          count: shownLines(note, input.asOf),
          expandable: false,
          expanded: false,
          busy: false,
          parent: fid,
        });
      });
    });
    [...top]
      .sort((a, b) => (a.path < b.path ? -1 : 1))
      .forEach((note, n) => {
        const key = noteKey(note.vault, note.path);
        rows.push({
          id: noteRowId(key),
          kind: 'note',
          level: 2,
          setsize: siblings,
          posinset: named.length + n + 1,
          text: note.title,
          name: noteName(note, input.asOf),
          vault: vault.id,
          folder: '',
          note,
          key,
          count: shownLines(note, input.asOf),
          expandable: false,
          expanded: false,
          busy: false,
          parent: id,
        });
      });
  });
  return rows;
}

/** The row ids to expand so a note's row is listed. */
export function pathTo(vault: string, folder: string): string[] {
  return folder ? [vaultRowId(vault), folderRowId(vault, folder)] : [vaultRowId(vault)];
}
