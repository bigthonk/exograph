// A short use of the reader, kept honest by compare.test.ts: a history as lines of text,
// one to a frame, as a screen reader or a list beside the map would have it.

import { compareFrames } from './compare';
import type { GraphHistory, HistoryFrame } from './types';

function count(n: number, one: string): string {
  return `${String(n)} ${one}${n === 1 ? '' : 's'}`;
}

function gapsOf(frame: HistoryFrame): string {
  const gaps = frame.coverage.flatMap((c) => c.gaps.map((gap) => `${c.vault}: ${gap}`));
  return gaps.length === 0 ? '' : ` (${gaps.join(', ')})`;
}

export function describeHistory({ frames }: GraphHistory): string[] {
  return frames.map((frame, i) => {
    if (frame.state === 'missing') return `${frame.day}: not known${gapsOf(frame)}`;
    const now = `${count(frame.nodes.length, 'note')}, ${count(frame.edges.length, 'link')}`;
    const previous = frames[i - 1];
    if (!previous) return `${frame.day}: ${now}${gapsOf(frame)}`;
    const { nodes } = compareFrames(previous, frame);
    const step = [
      ...nodes.entered.map((n) => `+ ${n.title}`),
      ...nodes.ended.map((n) => `- ${n.title}`),
      ...nodes.changed.map((n) => `~ ${n.after.title}`),
      ...(nodes.unknown.length > 0 ? [`? ${count(nodes.unknown.length, 'note')}`] : []),
    ];
    const skipped = frame.skipped > 0 ? `, after ${count(frame.skipped, 'day')} left out` : '';
    return `${frame.day}: ${now}${skipped}${gapsOf(frame)}${step.length > 0 ? `; ${step.join('; ')}` : ''}`;
  });
}
