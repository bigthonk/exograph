// Shared by the history tests.

import { HistoryReader } from './reader';
import type { SyntheticServer, SyntheticVaults } from './synthetic';
import type { HistoryFrame, HistoryRequest } from './types';

export function readerFor(
  server: SyntheticServer,
  read: readonly string[],
  today = '2026-12-31',
): HistoryReader {
  // The server knows its viewer too.
  server.readable = new Set(read);
  const viewer = { vaults: { read: [...read], write: [] } };
  return new HistoryReader(server, viewer, { today: () => today });
}

/** The frame of a day, which must be there. */
export function on(frames: readonly HistoryFrame[], day: string): HistoryFrame {
  const frame = frames.find((f) => f.day === day);
  if (!frame) throw new Error(`no frame of ${day} among ${frames.map((f) => f.day).join(', ')}`);
  return frame;
}

/** "path lines/applies" of each note of a frame. */
export function notesOf(frame: HistoryFrame): string[] {
  return frame.nodes.map((n) => `${n.path} ${String(n.lines)}/${String(n.applies)}`);
}

const short = (path: string | undefined) => path?.split('/').at(-1)?.replace('.md', '') ?? '';

/** "from name to" of each link, by the file names. */
export function linksOf(edges: HistoryFrame['edges']): string[] {
  return edges
    .map((e) => `${short(e.from.note)} ${e.name ?? e.kind} ${short(e.to.note ?? e.to.repo)}`)
    .sort();
}

/** All that a history or a frame holds, as text: `JSON.stringify` leaves out maps and sets. */
export function textOf(value: unknown): string {
  return JSON.stringify(value, (_, held: unknown) =>
    held instanceof Map || held instanceof Set ? [...(held as Iterable<unknown>)] : held,
  );
}

/** `count` days from `from`, `step` days apart. */
export function daysFrom(from: string, count: number, step = 1): string[] {
  const start = Date.parse(`${from}T00:00:00Z`);
  return Array.from({ length: count }, (_, i) =>
    new Date(start + i * step * 86_400_000).toISOString().slice(0, 10),
  );
}

export const YEAR: Pick<HistoryRequest, 'from' | 'to'> = { from: '2026-01-01', to: '2026-12-31' };

/**
 * The late correction of eval/time_axes, invented there: a refund limit set on 2 February,
 * changed from the 16th, and written down only on 10 March. Beside it a shipping note whose
 * first line is of February, and which disputes the limit on 1 April.
 */
export const HARBOR = 'team/harbor';
export const REFUNDS = 'decisions/harbor-refunds.md';
export const SHIPPING = 'decisions/harbor-shipping.md';
const SYNC = 'sources/meetings/harbor-sync-2026-02-02.md';
const CALL = 'sources/meetings/harbor-call-2026-02-13.md';

export const HARBOR_VAULTS: SyntheticVaults = {
  [HARBOR]: [
    {
      path: REFUNDS,
      title: 'Harbor refunds',
      lines: [
        {
          id: 'limit-50',
          category: 'decision',
          written: '2026-02-02',
          date: '2026-02-02',
          links: [{ note: SYNC }],
        },
        {
          id: 'limit-80',
          written: '2026-03-10',
          date: '2026-02-13',
          effective: { from: '2026-02-16' },
          supersedes: `${REFUNDS}#limit-50`,
          links: [{ note: CALL }],
        },
      ],
      relations: [{ name: 'relates_to', note: SHIPPING }, { repo: 'example.test/harbor/pay' }],
    },
    {
      path: SHIPPING,
      title: 'Harbor shipping',
      lines: [
        {
          id: 'weekdays',
          category: 'decision',
          written: '2026-02-03',
          date: '2026-02-02',
          links: [{ note: SYNC }],
        },
        {
          id: 'dispute',
          category: 'contradiction',
          provenance: 'inferred',
          written: '2026-04-01',
          date: '2026-04-01',
          links: [{ name: 'contradicts', note: REFUNDS }, { note: CALL }],
        },
      ],
    },
  ],
};
