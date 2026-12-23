// The prototype's text view as data (issue 423: preserve a text view while graph data
// loads). Every readable vault is a row from the overview on; a vault being listed names
// every one of its folders from the listing's first page, with its count, and its notes
// follow as their pages arrive. Nothing waits for the map.

import { noteKey } from '../../layout';
import type { GraphNote } from '../../types';
import type { ProgressiveSnapshot, ProgressiveVault } from './loader';

export interface TextRow {
  id: string;
  kind: 'vault' | 'folder' | 'note';
  level: 1 | 2 | 3;
  /** What the row names. */
  text: string;
  /** What it says of it: a count, or how much of it is shown. */
  detail: string;
  vault: string;
  /** The key of a note row's note. */
  key?: string;
  note?: GraphNote;
}

const count = (n: number, one: string, many: string) =>
  `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;

function vaultDetail(notes: number, state: ProgressiveVault | undefined): string {
  const all = count(notes, 'note', 'notes');
  if (!state) return all;
  if (state.error && state.loaded === 0) return `${all}, could not be listed`;
  const shown = `${state.loaded.toLocaleString('en-US')} of ${all} shown`;
  if (state.status === 'loading') return `${shown}, listing`;
  const parts = [state.loaded < state.total || state.partial ? shown : all];
  if (state.refreshing) parts.push('checking for changes');
  if (state.stale) parts.push('may be out of date');
  if (state.cut) parts.push('cut by the server');
  return parts.join(', ');
}

/** The rows of the text view, in reading order. */
export function textRows(snapshot: ProgressiveSnapshot): TextRow[] {
  const rows: TextRow[] = [];
  const vaults = [...(snapshot.overview?.vaults ?? [])].sort((a, b) =>
    a.id < b.id ? -1 : a.id > b.id ? 1 : 0,
  );
  for (const vault of vaults) {
    const state = snapshot.vaults.get(vault.id);
    rows.push({
      id: `v:${vault.id}`,
      kind: 'vault',
      level: 1,
      text: vault.id,
      detail: vaultDetail(vault.notes, state),
      vault: vault.id,
    });
    if (!state) continue;
    const held = new Map(state.folders.map((f) => [f.path, f.notes]));
    const whole = new Map((state.folderIndex ?? []).map((f) => [f.path, f.notes]));
    const paths = [...new Set([...whole.keys(), ...held.keys()])].sort();
    for (const path of paths) {
      const notes = held.get(path) ?? [];
      const total = Math.max(whole.get(path) ?? 0, notes.length);
      if (total === 0) continue;
      const all = count(total, 'note', 'notes');
      rows.push({
        id: `f:${vault.id}\u0000${path}`,
        kind: 'folder',
        level: 2,
        text: path === '' ? '(top of the vault)' : path,
        detail:
          notes.length === total
            ? all
            : notes.length === 0
              ? state.status === 'loading'
                ? `${all}, not listed yet`
                : `${all}, not loaded`
              : `${notes.length.toLocaleString('en-US')} of ${all} shown`,
        vault: vault.id,
      });
      for (const note of notes) {
        const key = noteKey(note.vault, note.path);
        rows.push({
          id: `n:${key}`,
          kind: 'note',
          level: 3,
          text: note.title,
          detail: count(note.lines, 'line', 'lines'),
          vault: vault.id,
          key,
          note,
        });
      }
    }
  }
  return rows;
}

const num = (value: number) => value.toLocaleString('en-US');

/**
 * What the page says while the server has asked to be left alone (`waitUntil` of the
 * store's snapshot): until when nothing is asked, by the clock on the wall.
 */
export function waitStatus(waitUntil: number | null): string {
  if (waitUntil === null) return '';
  const at = new Date(waitUntil);
  const two = (value: number) => String(value).padStart(2, '0');
  const clock = `${two(at.getHours())}:${two(at.getMinutes())}:${two(at.getSeconds())}`;
  return `The server asked for time: nothing is asked of it before ${clock}.`;
}

/** What the page says of the focused vault: how much is shown, and what is not. */
export function vaultStatus(id: string, state: ProgressiveVault | undefined, cap: number): string {
  if (!state) return `${id}: not listed yet.`;
  if (state.error && state.loaded === 0) {
    return `${id} could not be listed: ${state.error.message} Check for changes tries again.`;
  }
  const shown = `${id}: ${num(state.loaded)} of ${num(state.total)} notes shown`;
  const parts: string[] = [];
  if (state.status === 'loading') {
    parts.push(`${shown}, listing.`);
  } else {
    parts.push(`${shown}.`);
    if (state.partial) {
      parts.push(
        `The map keeps at most ${num(cap)} notes; the folders not loaded are named in the list.`,
      );
    }
  }
  if (state.refreshing) parts.push('Checking for changes.');
  if (state.restarts > 0) {
    parts.push(
      `The vault changed while it was listed; the listing started again ${num(state.restarts)} ${state.restarts === 1 ? 'time' : 'times'}.`,
    );
  }
  if (state.stale) parts.push('Some notes shown may be out of date.');
  if (state.cut) parts.push('The server cut an answer at its size limit; some notes are missing.');
  if (state.error && state.loaded > 0)
    parts.push(`The last listing failed: ${state.error.message} Check for changes tries again.`);
  return parts.join(' ');
}
