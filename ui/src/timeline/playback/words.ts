// The timelapse in words: the same for the live region, for the list of every day and for the
// notices. Only what a frame of that day or an earlier one shows is ever named, so no title
// turns up before its day. (`absent` and `places` hold such names: neither is read here.)

import { noteKey } from '../../atlas/layout';
import type {
  FrameChanges,
  Gap,
  GraphHistory,
  HistoryEdge,
  HistoryFrame,
  HistoryNode,
  TimeMeaning,
  VaultCoverage,
} from '../history';
import type { Step, Sure } from './stage';

/** The words around the numbers are English, and so are these. */
const LOCALE = 'en';

export function count(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString(LOCALE)} ${n === 1 ? one : many}`;
}

function list(parts: readonly string[]): string {
  return parts.length < 2
    ? (parts[0] ?? '')
    : `${parts.slice(0, -1).join(', ')} and ${parts.at(-1) ?? ''}`;
}

/** What each reading of time shows, said where it is chosen and beside what it gave. */
export const READINGS: Record<TimeMeaning, { label: string; says: string }> = {
  effective: {
    label: 'When lines apply',
    says: 'Each day shows the lines that apply then, as the notes record it now. A line written down later counts from the day it says it applies.',
  },
  knowledge: {
    label: 'When written down',
    says: 'Each day shows the lines stamped by then. A stamp is what a line says about when it was written down. It does not prove when the vault first held it.',
  },
};

const KINDS = { relation: 'link', citation: 'citation', anchor: 'code link' } as const;

function links(edges: readonly HistoryEdge[]): string[] {
  return (['relation', 'citation', 'anchor'] as const).flatMap((kind) => {
    const n = edges.filter((edge) => edge.kind === kind).length;
    return n === 0 ? [] : [count(n, KINDS[kind])];
  });
}

/** What a day holds: "3 notes, 2 links and 4 citations". */
export function totalsText(frame: HistoryFrame): string {
  if (frame.state === 'missing') return 'Not known';
  const all = list([count(frame.nodes.length, 'note'), ...links(frame.edges)]);
  return frame.state === 'part' ? `${all} (known in part)` : all;
}

/** What came and went between two days: "1 note came, 2 changed, 1 link ended". */
export function changesText({ nodes, edges }: FrameChanges, sure: Sure): string {
  const parts = [
    tell(nodes.entered.length, 'note', 'came'),
    tell(nodes.changed.length, 'note', 'changed'),
    tell(nodes.ended.length, 'note', 'has no line that counts any more', 'have none any more'),
    tell(nodes.removed.length, 'note', 'was removed from the vault', 'were removed from the vault'),
    ...links(edges.entered).map((some) => `${some} came`),
    ...links(edges.ended).map((some) => `${some} ended`),
    ...links(edges.removed).map((some) => `${some} removed`),
  ].filter(Boolean);
  const doubt = nodes.unknown.length + edges.unknown.length;
  if (parts.length === 0 && sure === 'missing') return 'What changed is not known';
  const known = parts.length === 0 ? 'No change that is known' : list(parts);
  if (doubt === 0 && parts.length === 0) {
    if (sure === 'whole') return 'No change';
    if (sure === 'counts') return 'No change in the counts';
  }
  if (doubt === 0) return known;
  return `${known}. Whether ${count(doubt, 'more note or link', 'more notes or links')} came or went is not known`;
}

function tell(n: number, one: string, verb: string, many = verb): string {
  return n === 0 ? '' : `${count(n, one)} ${n === 1 ? verb : many}`;
}

/** A step for the live region and for the list. */
/** `against` is the day of the changes, when it is not the one before. */
export function stepText(
  { frame, changes, sure }: Pick<Step, 'frame' | 'changes' | 'sure'>,
  against?: string,
): string {
  const parts = [
    `${frame.day}: ${totalsText(frame)}`,
    ...(changes
      ? [`${against === undefined ? '' : `Since ${against}: `}${changesText(changes, sure)}`]
      : []),
  ];
  return `${parts.join('. ')}.`;
}

export function skippedText({ skipped }: HistoryFrame, time: TimeMeaning): string | null {
  if (skipped === 0) return null;
  const maybe = time === 'effective' ? 'possible ' : '';
  return `${count(skipped, `${maybe}day of change`, `${maybe}days of change`)} before this one left out.`;
}

const WHY: Record<Gap, string> = {
  access: 'you cannot read it, or no longer can',
  pages: 'it holds more notes than were listed',
  budget: 'this timelapse reached its limit of requests',
  busy: 'the server asked for time',
  failed: 'a call to the server failed',
  changed: 'it changed while it was read',
  cut: 'the server shortened an answer',
  future: 'the day has not come yet',
};

function coverageText(c: VaultCoverage): string | null {
  const place = c.folder === null ? c.vault : `${c.vault}, folder ${c.folder}`;
  if (c.state === 'whole') return null;
  const why = list(c.gaps.map((gap) => WHY[gap]));
  const some =
    c.state === 'part' && c.total !== null && c.answered < c.total
      ? ` (${c.answered.toLocaleString(LOCALE)} of ${count(c.total, 'note')} read)`
      : '';
  return `${place} is ${c.state === 'none' ? 'not shown' : 'shown in part'}${some}: ${why}.`;
}

/** What a day leaves out, and why. Empty when it leaves out nothing. */
export function gapsOf(frame: HistoryFrame, unplaced: number): string[] {
  const undated = frame.undatedEdges.length;
  const lines = frame.coverage.reduce((sum, c) => sum + (c.unplacedLines ?? 0), 0);
  return [
    ...frame.coverage.flatMap((c) => coverageText(c) ?? []),
    ...(lines > 0
      ? [
          `${count(lines, 'line has', 'lines have')} no stamp of a day, and ${lines === 1 ? 'is' : 'are'} in no count.`,
        ]
      : []),
    ...(undated > 0
      ? [
          `${count(undated, 'link has', 'links have')} no date and may be younger than this day. ${undated === 1 ? 'It is' : 'They are'} in no count, and dashed on the map where there is room.`,
        ]
      : []),
    ...(unplaced > 0 ? [`${count(unplaced, 'note has', 'notes have')} no place on the map.`] : []),
  ];
}

/** What the whole range leaves out. */
export function rangeNotes({ frames, changes, time }: GraphHistory): string[] {
  const skipped = frames.reduce((sum, frame) => sum + frame.skipped, 0);
  return [
    ...(skipped > 0
      ? [
          `${skipped.toLocaleString(LOCALE)} of ${changes.days.toLocaleString(LOCALE)} ${time === 'effective' ? 'possible ' : ''}days of change are left out. Choose a shorter range to see more of them.`,
        ]
      : []),
    ...(changes.known ? [] : ['There may be more days of change than are known here.']),
  ];
}

/** What of a note's kinds of line the evidence is about. */
const TAGS: ReadonlyMap<string, string> = new Map([
  ['supersedes', 'replacement'],
  ['prediction', 'prediction'],
  ['outcome', 'outcome'],
  ['contradiction', 'objection'],
]);

/** The kinds of line of a note on its day that a reversal or a prediction is made of. */
export function tagsOf({ categories }: HistoryNode): string[] {
  return categories.flatMap((category) => TAGS.get(category) ?? []);
}

/** A note of the day's list, with what the day says of it. */
export interface ListedNote {
  node: HistoryNode;
  says: string;
  tags: string[];
}

function holds({ lines, applies, unclear, applyingIds }: HistoryNode): string {
  if (applyingIds === null) return count(lines, 'line applies', 'lines apply');
  // An end that cannot be placed: neither "applies" nor "does not".
  const doubt = unclear > 0 ? `, not known of ${unclear.toLocaleString(LOCALE)}` : '';
  return `${count(lines, 'line')} written down, ${applies.toLocaleString(LOCALE)} of them ${applies === 1 ? 'applies' : 'apply'}${doubt}`;
}

function changedText(before: HistoryNode, after: HistoryNode): string {
  const [was, now] = [holds(before), holds(after)];
  // Only frames by stamp say which lines apply.
  const kept = new Set(after.applyingIds);
  const over = (before.applyingIds ?? []).filter((id) => !kept.has(id)).length;
  // One that is in doubt now may be among those that are gone from the list.
  const ended = over > 0 && after.unclear === 0 ? `. ${count(over, 'line')} stopped applying` : '';
  return was === now ? `${now}, not the same as before${ended}` : `${now}. Before: ${was}${ended}`;
}

/** The notes of a step: those that changed, and those of `frame` that may have. */
export function changedNotes({ nodes }: FrameChanges, frame: HistoryFrame): ListedNote[] {
  const unsure = new Set(nodes.unknown.flatMap(({ id, side }) => (side === 'before' ? [id] : [])));
  const all = [
    ...nodes.changed.map(({ before, after }) => ({
      node: after,
      says: changedText(before, after),
    })),
    ...nodes.entered.map((node) => ({ node, says: holds(node) })),
    ...frame.nodes
      .filter(({ id }) => unsure.has(id))
      .map((node) => ({
        node,
        says: `${holds(node)}. Whether it was there before is not known`,
      })),
    ...nodes.ended.map((node) => ({
      node,
      says: `No line of it counts any more. Before: ${holds(node)}`,
    })),
    ...nodes.removed.map((node) => ({
      node,
      says: 'It was taken out of the vault while this was read',
    })),
  ];
  return telling(all);
}

/** The notes of the first day. */
export function firstNotes({ nodes }: HistoryFrame): ListedNote[] {
  return telling(nodes.map((node) => ({ node, says: holds(node) })));
}

/** Those that hold a replacement, a prediction or the like first: they have the evidence. */
function telling(notes: ReadonlyArray<Omit<ListedNote, 'tags'>>): ListedNote[] {
  const all = notes.map((note) => ({ ...note, tags: tagsOf(note.node) }));
  // The order is stable, so within each half the kinds of change stay together.
  return all.sort((a, b) => Number(b.tags.length > 0) - Number(a.tags.length > 0));
}

export interface ListedLink {
  edge: HistoryEdge;
  /** Said after its ends; empty when there is nothing to add. */
  says: string;
}

/** The links of a step: those that changed, and those of `frame` that may have. */
export function changedLinks({ edges }: FrameChanges, frame: HistoryFrame): ListedLink[] {
  const unsure = new Set(edges.unknown.flatMap(({ id, side }) => (side === 'before' ? [id] : [])));
  return [
    ...edges.entered.map((edge) => ({ edge, says: '' })),
    ...frame.edges
      .filter(({ id }) => unsure.has(id))
      .map((edge) => ({ edge, says: 'not known whether it was there before' })),
    ...edges.ended.map((edge) => ({ edge, says: 'ended' })),
    ...edges.removed.map((edge) => ({ edge, says: 'removed' })),
  ];
}

/** A link by its ends: the names of its notes, else the paths. */
export function linkText(edge: HistoryEdge, titles: ReadonlyMap<string, string>): string {
  const from = titles.get(noteKey(edge.from.vault, edge.from.note)) ?? edge.from.note;
  const { note, vault = edge.from.vault, repo } = edge.to;
  // A path is of its vault: another one can have the same.
  const path = vault === edge.from.vault ? note : `${note ?? ''} (${vault})`;
  const to = note === undefined ? (repo ?? '') : (titles.get(noteKey(vault, note)) ?? path);
  const name = KINDS[edge.kind];
  return `${name.charAt(0).toUpperCase()}${name.slice(1)}: ${from} → ${to}${edge.kind === 'relation' && edge.name ? ` (${edge.name.replaceAll('_', ' ')})` : ''}`;
}
