// Invented projects for the tests: note lines written as a vault holds them, and the
// reading (`Loaded`) the briefing would make of them. Imported by tests only, so none of
// it reaches the bundle. Every name, note and source here is made up.

import type { Author, ObsLine } from '../../api/generated';
import { parseLine } from '../../provenance';
import type { Gap, Loaded, LoadedNote } from '../load';

export const VAULT = 'team/orchard';
export const SCOPE = { vault: VAULT, folder: null } as const;
export const DAY = '2026-03-20';
export const VIEWER = { actor: 'person:robin', readable: [VAULT] } as const;

/** The people and agents of the orchard. Robin runs both agents. */
const PEOPLE = ['robin', 'noor'];

function authorOf(name: string | undefined): Author {
  const common = { id: '00000000', identity_trust: 'local', owners: {}, origin: 'record' } as const;
  if (name === undefined) {
    const actor = 'person:unknown';
    return { ...common, kind: 'unknown', actor, chain: [actor], origin: 'implicit' };
  }
  if (PEOPLE.includes(name)) {
    return { ...common, kind: 'human', actor: `person:${name}`, chain: [`person:${name}`] };
  }
  const actor = `agent:${name}`;
  return {
    ...common,
    kind: 'ai',
    actor,
    chain: ['person:robin', actor],
    owners: { [actor]: 'person:robin' },
  };
}

/** What a test says of a line beyond its text. */
export interface Extra {
  drift?: 'none' | 'changed' | 'gone' | 'unresolved';
  /** Where the lines that replace it are, as `note:number`. */
  replacedBy?: string[];
}

/** One line: its text without the leading `- `, and what the text does not say. */
export type Line = string | readonly [text: string, extra: Extra];

/** The id of the line `number` of `note`. */
export function idOf(note: string, number: number): string {
  let hash = 0;
  for (const char of `${note}:${String(number)}`) {
    hash = (hash * 31 + (char.codePointAt(0) ?? 0)) >>> 0;
  }
  return hash.toString(16).padStart(12, '0');
}

export function pathOf(note: string): string {
  return `notes/${note}.md`;
}

function recordOf(note: string, number: number, text: string, extra: Extra): ObsLine {
  const parsed = parseLine(`- ${text}`);
  const from = parsed.effective?.from ?? parsed.date;
  const at = (name: string, line: number, vault = VAULT) => ({
    vault,
    note: pathOf(name),
    checksum: 'sha256:0',
    lines: [line, line] as [number, number],
    line_id: idOf(name, line),
  });
  const anchors = [...text.matchAll(/code:\/\/\S+/g)].map(([anchor]) => ({
    anchor,
    line: number,
    drift: extra.drift ?? ('none' as const),
    basis: 'symbol' as const,
  }));
  return {
    loc: at(note, number),
    category: parsed.category ?? '',
    provenance: parsed.provenance ?? null,
    author: authorOf(parsed.stamp?.name),
    ...(parsed.stamp ? { written: parsed.stamp.date } : {}),
    ...(parsed.date ? { date: parsed.date } : {}),
    ...(from
      ? { valid: { from, ...(parsed.effective?.to ? { to: parsed.effective.to } : {}) } }
      : {}),
    // A source whose name starts with "Lost" is not in the vault.
    sources: parsed.sources.map((s) => ({ ...s, resolved: !s.target.startsWith('Lost') })),
    ...(parsed.unsourced ? { unsourced: parsed.unsourced } : {}),
    pointers: [],
    anchors,
    ...(extra.replacedBy
      ? {
          superseded_by: extra.replacedBy.map((place) => {
            const [name = '', line] = place.split(':');
            return at(name, Number(line));
          }),
        }
      : {}),
  };
}

export function noteOf(name: string, lines: readonly Line[]): LoadedNote {
  const parts = lines.map((line) => (typeof line === 'string' ? ([line, {}] as const) : line));
  return {
    vault: VAULT,
    path: pathOf(name),
    title: name,
    lines: parts.map(([text, extra], i) => recordOf(name, i + 1, text, extra)),
    text: new Map(parts.map(([text], i) => [i + 1, `- ${text}`])),
  };
}

/** A reading of a project: its notes by name, and what was not read. */
export function reading(
  notes: Readonly<Record<string, readonly Line[]>>,
  gaps: Gap[] = [],
): Loaded {
  return {
    scope: SCOPE,
    listed: [],
    folders: null,
    notes: Object.entries(notes).map(([name, lines]) => noteOf(name, lines)),
    review: { inference: [], drift: [] },
    gaps,
  };
}

/** Frost comes up in four sessions, each with a source of its own, in different words. */
export const SESSIONS: Record<string, readonly Line[]> = {
  Weather: [
    '[fact] Late frost killed a third of the blossom #stated (by:scout 2026-02-02) src:[[Session 2026-02-02]] @m4 (2026-02-02)',
    '[idea] Try straw between the rows when frost is forecast #stated (by:noor 2026-02-11) (unsourced - owner fiat, a walk) (2026-02-11)',
  ],
  Budget: [
    '[decision] Buy two heaters before the next frost #stated (by:scout 2026-02-20) src:[[Session 2026-02-20]] @m1 (2026-02-20)',
    '[fact] The insurer does not pay for frost damage #stated (by:quill 2026-03-05) src:[[Session 2026-03-05]] @m9 (2026-03-05)',
  ],
};

/** An agent that checks the pump every night, and a log somebody imports every night. */
export const LOOP: Record<string, readonly Line[]> = {
  Pump: Array.from({ length: 12 }, (_, i) => {
    const day = `2026-03-${String(i + 1).padStart(2, '0')}`;
    return `[status] Pump check ${String(400 + i)} passed, pressure ${String(20 + i)} psi #inferred (by:scout ${day}) (${day})`;
  }),
  'Pump log': Array.from({ length: 12 }, (_, i) => {
    const day = `2026-03-${String(i + 1).padStart(2, '0')}`;
    return `[status] Pump check ${String(400 + i)} passed at 02:${String(10 + i)}, pressure fine #stated (by:quill ${day}) src:[[Pump log ${day}]] (${day})`;
  }),
};
