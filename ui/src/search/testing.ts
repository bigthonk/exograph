// A made-up memory for the tests of the grouped view: notes of one line each, answered as
// the server answers `search`, `links` and `read` (contract 3.2). Nothing here is real.

import { ApiError } from '../api/client';
import type { Hit, Link, NoteLoc, ObsLine, Pointer, ReadResult } from '../api/generated';

export interface MadeLine {
  /** The note's name; its path is `<name>.md`. */
  name: string;
  text: string;
  /** Names of `sources/` files, or of other notes here. One that is neither is not found. */
  cites?: string[];
  /** A code file it is anchored to. */
  anchor?: string;
  contradicts?: string[];
  replaces?: string[];
  endorses?: string[];
  category?: string;
  /** The day it stops holding. */
  until?: string;
}

export const VAULT = 'eng';
const SUM = `sha256:${'a'.repeat(64)}`;
const PINNED = '3'.repeat(40);

/** The id of the line of a note: made from its name, and as long as a real one. */
export function idOf(name: string): string {
  const code = Array.from(name).reduce(
    (sum, char) => (sum * 31 + char.charCodeAt(0)) % 0xffffff,
    7,
  );
  return code.toString(16).padStart(12, '0');
}

export function madeMemory(lines: MadeLine[], sources: string[]) {
  const known = new Map(lines.map((line) => [line.name, line]));
  const locOf = (name: string): NoteLoc => ({
    vault: VAULT,
    note: `${name}.md`,
    checksum: SUM,
    line_id: idOf(name),
    lines: [5, 5],
  });
  const targetOf = (name: string): NoteLoc | null =>
    sources.includes(name)
      ? { vault: VAULT, note: `sources/${name}.md`, checksum: SUM }
      : known.has(name)
        ? { vault: VAULT, note: `${name}.md`, checksum: SUM }
        : null;
  const pointersOf = (line: MadeLine): Pointer[] =>
    (
      [
        ['contradicts', line.contradicts],
        ['supersedes', line.replaces],
        ['endorses', line.endorses],
      ] as const
    ).flatMap(([type, names]) =>
      (names ?? []).map((name) => ({
        type,
        target: name,
        line_id: idOf(name),
        resolved: known.has(name),
      })),
    );
  const raw = (line: MadeLine) =>
    `- [${line.category ?? 'decision'}] ${line.text} #stated${(line.cites ?? [])
      .map((name) => ` src:[[${name}]]`)
      .join('')}`;
  const anchorOf = (line: MadeLine) => `code://payments/${line.anchor ?? ''}@${PINNED}`;
  const record = (line: MadeLine): ObsLine => ({
    loc: locOf(line.name),
    category: line.category ?? 'decision',
    provenance: 'stated',
    author: {
      id: 'abcd1234',
      kind: 'ai',
      actor: 'agent:helper',
      chain: ['person:alice', 'agent:helper'],
      owners: {},
      identity_trust: 'local',
      origin: 'record',
    },
    sources: (line.cites ?? []).map((name) => ({
      target: name,
      resolved: targetOf(name) !== null,
    })),
    pointers: pointersOf(line),
    ...(line.until === undefined ? {} : { valid: { from: '2026-12-01', to: line.until } }),
    anchors: line.anchor
      ? [{ anchor: anchorOf(line), line: 5, drift: 'none' as const, basis: 'blob' as const }]
      : [],
  });

  /** Every edge of the memory, as `links` gives them. */
  const edges = (): Link[] =>
    [...known.values()].flatMap((line) => {
      const from = locOf(line.name);
      const edge = (name: string, to: Link['to'] | null): Link[] =>
        to ? [{ kind: 'relation', name, from, to, depth: 1, text: raw(line) }] : [];
      return [
        ...(line.cites ?? []).flatMap((name) => edge('src', targetOf(name))),
        ...pointersOf(line).flatMap(({ type, target, resolved }) =>
          edge(type, resolved ? locOf(target) : null),
        ),
        ...(line.anchor
          ? record(line).anchors.map((drift): Link => ({
              kind: 'anchor',
              from,
              to: { repo: 'payments', path: line.anchor ?? '', commit: PINNED },
              depth: 1,
              drift,
            }))
          : []),
      ];
    });

  const answer = (tool: string, args: unknown): unknown => {
    const { note, line_id, direction } = args as {
      note: string;
      line_id?: string;
      direction?: string;
    };
    const line = known.get(note.replace(/\.md$/, ''));
    if (!line) throw new ApiError(404, 'not_found', `no note ${note}`);
    if (tool === 'read') {
      return {
        loc: { vault: VAULT, note, checksum: SUM },
        text: `---\ntitle: ${line.name}\n---\n\n${raw(line)}\n`,
        truncated: false,
        lines: [record(line)],
      } satisfies ReadResult;
    }
    const is = (end: Link['from']) => 'note' in end && end.note === note && end.line_id === line_id;
    return {
      more: false,
      edges: edges().filter(({ from, to }) => is(from) || (direction === 'both' && is(to))),
    };
  };

  return {
    /** Adds a line, or puts another in place of the one of that name. */
    put: (line: MadeLine) => known.set(line.name, line),
    /** Makes a source one that cannot be opened. */
    close: (name: string) => sources.splice(sources.indexOf(name), 1),
    answer,
    hit: (name: string): Hit => {
      const line = known.get(name);
      if (!line) throw new Error(`no line ${name}`);
      return {
        loc: locOf(name),
        scope: 'notes',
        score: 1,
        text: [raw(line)],
        line: record(line),
      };
    },
    /** A line of a source, as a search finds it. */
    sourceHit: (name: string, at: number, text: string): Hit => ({
      loc: { vault: VAULT, note: `sources/${name}.md`, checksum: SUM, lines: [at, at] },
      scope: 'notes',
      score: 1,
      text: [text],
    }),
  };
}

export type MadeMemory = ReturnType<typeof madeMemory>;

const COPIES = Array.from({ length: 10 }, (_, i) => `copy-${String(i + 1).padStart(2, '0')}`);

/**
 * Ten notes that copy one decision from one source, a survey that contradicts the third of
 * them, two desks that say the same words from sources of their own, and a line whose source
 * cannot be opened.
 */
export function ferry() {
  const memory = madeMemory(
    [
      ...COPIES.map((name) => ({
        name,
        text: 'The ferry moves to the east quay',
        cites: ['harbour-minutes'],
      })),
      {
        name: 'survey',
        text: 'The ferry cannot use the east quay',
        category: 'contradiction',
        cites: ['tide-survey'],
        contradicts: ['copy-03'],
      },
      { name: 'north-desk', text: 'The ferry costs four crowns', cites: ['north-ledger'] },
      { name: 'south-desk', text: 'The ferry costs four crowns', cites: ['south-ledger'] },
      { name: 'closed', text: 'The ferry plan is agreed', cites: ['closed-file'] },
    ],
    ['harbour-minutes', 'tide-survey', 'north-ledger', 'south-ledger'],
  );
  return {
    memory,
    copies: COPIES,
    hits: [...COPIES, 'survey', 'north-desk', 'south-desk', 'closed'].map(memory.hit),
  };
}
