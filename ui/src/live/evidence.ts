import type { LiveEvent, Place } from './types';

export const MAX_PLACES = 50; // Event.touched in api-v1

export function location(place: Place): string | undefined {
  if (place.kind === 'note' && place.vault && place.note) {
    return `${place.vault} · ${place.note}${place.line_id ? ` · line ${place.line_id}` : ''}`;
  }
  if (!place.repo || !['code', 'repo', 'commit'].includes(place.kind)) return undefined;
  return [place.repo, place.path, place.symbol, place.commit && `commit ${place.commit}`]
    .filter(Boolean)
    .join(' · ');
}

export function counts({ counts }: LiveEvent) {
  const parts = [];
  if (counts?.hits !== undefined)
    parts.push(`${String(counts.hits)} visible ${counts.hits === 1 ? 'hit' : 'hits'}`);
  if (counts?.edges !== undefined)
    parts.push(`${String(counts.edges)} visible ${counts.edges === 1 ? 'edge' : 'edges'}`);
  if (counts?.lines !== undefined)
    parts.push(`${String(counts.lines)} visible ${counts.lines === 1 ? 'line' : 'lines'}`);
  return parts.join(' · ') || 'Count unavailable';
}

export function written(event: LiveEvent) {
  const write = event.write;
  if (!write) return undefined;
  const ids = write.line_ids.slice(0, MAX_PLACES).join(', ');
  return `${write.vault} · ${write.note} · ${ids || 'Line IDs unavailable'}${write.line_ids.length > MAX_PLACES ? ' …' : ''}`;
}

export function targetOf(event: LiveEvent): Place | undefined {
  if (event.write) return { kind: 'note', vault: event.write.vault, note: event.write.note };
  return event.subject;
}

export function observedScope(places: readonly Place[]) {
  const scopes = new Set<string>();
  for (const p of places) {
    if (p.kind === 'note' && p.vault) scopes.add(`vault ${p.vault}`);
    if (p.repo) scopes.add(`repository ${p.repo}`);
  }
  return [...scopes].join(', ') || 'Unknown';
}
