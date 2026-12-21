// One-line labels for a live call, matching the trace drawer wireframe (design spec 13.8).

import type { LiveEvent, Place } from './types';

/** The actor at the end of the chain, without its `agent:` or `person:` prefix. */
export function agentName(event: LiveEvent): string {
  const chain = event.chain;
  const last = chain && chain.length > 0 ? chain[chain.length - 1] : undefined;
  const raw = last ?? event.client ?? 'agent';
  return raw.replace(/^(agent|person):/, '');
}

export type AgentTone = 'ai' | 'human' | 'accent';

/**
 * Each actor's colour in the drawer (spec 8.6: steps named by agent as well as colour):
 * a person's is the human tone; agents take the two AI tones in turn, in the order they
 * first appear, so two agents seen together are told apart. `known` is kept: an actor
 * keeps its colour while the drawer is open, even once its steps are pruned. The same
 * map comes back when `events` brings no one new.
 */
export function agentTones(
  known: ReadonlyMap<string, AgentTone>,
  events: readonly LiveEvent[],
): ReadonlyMap<string, AgentTone> {
  let tones: Map<string, AgentTone> | null = null;
  let agents = [...known.values()].filter((tone) => tone !== 'human').length;
  for (const event of events) {
    const name = agentName(event);
    if ((tones ?? known).has(name)) continue;
    tones ??= new Map(known);
    const chain = event.chain;
    const last = chain && chain.length > 0 ? chain[chain.length - 1] : undefined;
    if (last?.startsWith('person:')) tones.set(name, 'human');
    else {
      tones.set(name, agents % 2 === 0 ? 'ai' : 'accent');
      agents += 1;
    }
  }
  return tones ?? known;
}

function shortId(id: string): string {
  return id.length > 8 ? `${id.slice(0, 8)}…` : id;
}

function placeLabel(place: Place | undefined): string | undefined {
  if (!place) return undefined;
  if (place.note) {
    const leaf = place.note.split('/').pop() ?? place.note;
    return leaf.replace(/\.md$/, '');
  }
  if (place.symbol) return place.symbol;
  if (place.path) return place.path.split('/').pop() ?? place.path;
  if (place.repo) return place.repo;
  if (place.line_id) return `line ${shortId(place.line_id)}`;
  return undefined;
}

function countLabel(event: LiveEvent): string | undefined {
  const counts = event.counts;
  if (!counts) return undefined;
  if (counts.hits !== undefined) {
    return `${String(counts.hits)} ${counts.hits === 1 ? 'hit' : 'hits'}`;
  }
  if (counts.edges !== undefined) {
    return `${String(counts.edges)} ${counts.edges === 1 ? 'edge' : 'edges'}`;
  }
  if (counts.lines !== undefined) {
    return `${String(counts.lines)} ${counts.lines === 1 ? 'line' : 'lines'}`;
  }
  return undefined;
}

/** Target of the call: the query, the note, or the write. */
export function eventTarget(event: LiveEvent): string {
  if (event.write) {
    const n = event.write.line_ids.length;
    return `${String(n)} ${n === 1 ? 'line' : 'lines'}`;
  }
  if (event.args_summary) {
    const summary = event.args_summary;
    return event.tool === 'search' ? `"${summary}"` : summary;
  }
  const fromSubject = placeLabel(event.subject);
  if (fromSubject) return fromSubject;
  const first = event.touched?.[0];
  return placeLabel(first) ?? '';
}

/** `14:02:11` from an RFC 3339 timestamp; the raw value if it cannot be read. */
export function eventTime(t: string): string {
  const match = /T(\d{2}:\d{2}:\d{2})/.exec(t);
  return match?.[1] ?? t;
}

/** One line: tool, target, result counts. */
export function eventSummary(event: LiveEvent): string {
  if (!event.ok) {
    const message = event.error?.message ?? event.error?.code ?? 'refused';
    return `${event.tool} refused: ${message}`;
  }
  const parts = [event.tool];
  const target = eventTarget(event);
  if (target) parts.push(target);
  const counts = countLabel(event);
  if (counts && event.tool !== 'note_append') parts.push(counts);
  return parts.join('  ');
}

/** The collapsed handle: agent, summary, time. */
export function handleLine(event: LiveEvent): string {
  return `${agentName(event)}  ${eventSummary(event)}  ${eventTime(event.t)}`;
}

/** Spoken summary for the polite live region. */
export function spokenSummary(event: LiveEvent): string {
  return `${agentName(event)} ${eventSummary(event)}`;
}
