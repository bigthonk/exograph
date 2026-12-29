// A snapshot of the write log. Only lines in the filtered listing can be destinations.
// A source can be older or have another author or tag. Both ends must still be visible.
import type { ApiClient } from '../../api/client';
import type { Link, ObsLine, Session } from '../../api/generated';
import type { PagedList } from '../../components/usePagedList';
import { parseTracePage } from '../../live/trace';
import type { ActivityFilters, ActivityWrite } from '../data';
import { callsFrom } from './feeds';
import { isNote, noteKey, placeKey } from './records';
import type { DestinationWriteRef, Gap, NoteRef, PlaceRef, Unread, ValueInput } from './types';

export type Log = Pick<PagedList<ActivityWrite>, 'items' | 'more' | 'cut' | 'error'>;
const FAILED: Unread = { state: 'unread', why: 'failed' };
const SKIPPED: Unread = { state: 'unread', why: 'not-asked' };
const MAX_LINES = 12;
const MAX_NOTES = 24;

async function recall(
  api: ApiClient,
  filters: ActivityFilters,
  at: string,
  signal: AbortSignal,
): Promise<ValueInput['calls']> {
  if (filters.provenance) return { state: 'unread', why: 'provenance' };
  const raw = await api.get('trace', { limit: 100 }, { signal });
  const page = parseTracePage(raw);
  if (!page) return FAILED;
  const feed = callsFrom([page], at);
  if (feed.state === 'unread') return feed;
  const agent = filters.agent;
  const records = feed.records.filter((call) => {
    const actor = call.chain?.at(-1);
    return !agent || actor === agent || actor === `agent:${agent}`;
  });
  const gaps = [...(feed.gaps ?? [])];
  if (raw.cut || raw.events.length !== page.events.length || raw.events.some((event) => event.cut))
    gaps.push('cut');
  return { ...feed, records, gaps };
}

type Evidence = Pick<ValueInput, 'writes' | 'links' | 'lines' | 'destinationWrites'>;
const NO_EVIDENCE = { writes: FAILED, links: FAILED, lines: FAILED };

async function citations(
  api: ApiClient,
  log: Log,
  filters: ActivityFilters,
  readable: string[],
  window: ValueInput['window'],
  signal: AbortSignal,
): Promise<Evidence> {
  if (log.error) return NO_EVIDENCE;
  const at = window.until;
  const writeGaps = new Set<Gap>();
  const linkGaps = new Set<Gap>();
  const lineGaps = new Set<Gap>();
  if (log.cut) writeGaps.add('cut');
  if (log.more) writeGaps.add('more');
  const selected = new Map<string, { place: Required<PlaceRef>; writeIds: Set<string> }>();
  const notes = new Map<string, NoteRef>();
  const edges: Link[] = [];
  const writes = log.items.filter(
    (w) =>
      readable.includes(w.vault) &&
      Date.parse(w.t) > Date.parse(window.since) &&
      Date.parse(w.t) <= Date.parse(at),
  );
  for (const { vault, note, write_id, lines } of writes) {
    if (!lines.length) writeGaps.add('failed');
    for (const { line_id } of lines) {
      const place = { vault, note, line_id };
      const key = placeKey(place);
      const existing = selected.get(key);
      if (!existing && selected.size >= MAX_LINES) {
        writeGaps.add('more');
        continue;
      }
      if (existing) existing.writeIds.add(write_id);
      else selected.set(key, { place, writeIds: new Set([write_id]) });
      notes.set(noteKey(place), { vault, note });
    }
  }

  // A missing page might contain the citation. Never score its evidence as a miss.
  const linked = new Set<string>();
  for (const [key, { place }] of selected) {
    signal.throwIfAborted();
    const page = await api
      .call(
        'links',
        { ...place, direction: 'out', kind: ['relation', 'evidence'], limit: 100 },
        { signal },
      )
      .catch(() => null);
    if (!page || page.more || page.cut || page.edges?.some((e) => e.cut)) {
      linkGaps.add(!page ? 'failed' : page.more ? 'more' : 'cut');
      continue;
    }
    linked.add(key);
    for (const edge of page.edges ?? []) {
      const { from, to } = edge;
      if (
        !isNote(from) ||
        placeKey(from) !== key ||
        !isNote(to) ||
        !readable.includes(to.vault) ||
        edge.name === 'src'
      )
        continue;
      if (!notes.has(noteKey(to)) && notes.size >= MAX_NOTES) {
        lineGaps.add('more');
        continue;
      }
      notes.set(noteKey(to), { vault: to.vault, note: to.note });
      edges.push(edge);
    }
  }
  if (selected.size && !linked.size) return { writes: SKIPPED, lines: SKIPPED, links: FAILED };

  const visible = new Set<string>();
  const lines: ObsLine[] = [];
  for (const [key, place] of notes) {
    signal.throwIfAborted();
    const result = await api
      .call('read', { ...place, verbosity: 'detailed' }, { signal })
      .catch(() => null);
    if (
      !result ||
      !isNote(result.loc) ||
      noteKey(result.loc) !== key ||
      result.truncated ||
      result.cut
    ) {
      lineGaps.add(result ? 'cut' : 'failed');
      continue;
    }
    visible.add(key);
    let anyCut = false;
    for (const line of result.lines ?? []) {
      if (noteKey(line.loc) !== key) continue;
      if (line.cut) anyCut = true;
      // Retain every observation so full source history stays intact; verified destination
      // write identities are passed separately via `destinationWrites`.
      lines.push(line);
    }
    if (anyCut) lineGaps.add('cut');
  }
  const verifiedByKey = new Map<string, Set<string>>();
  for (const line of lines) {
    const key = placeKey(line.loc);
    const sel = selected.get(key);
    if (!sel || !line.write_id || !sel.writeIds.has(line.write_id)) continue;
    const set = verifiedByKey.get(key) ?? new Set<string>();
    set.add(line.write_id);
    verifiedByKey.set(key, set);
  }
  const ready = new Set([...verifiedByKey.keys()].filter((key) => linked.has(key)));
  const missingWrite = [...selected].some(
    ([key, { writeIds }]) => (verifiedByKey.get(key)?.size ?? 0) < writeIds.size,
  );
  if (verifiedByKey.size < selected.size || missingWrite) lineGaps.add('failed');
  if (selected.size && !ready.size) return NO_EVIDENCE;

  const destinationWrites: DestinationWriteRef[] = [];
  for (const key of ready) {
    const sel = selected.get(key);
    const writeIds = verifiedByKey.get(key);
    if (!sel || !writeIds) continue;
    // A selected write that the read did not return stays a candidate, marked unread: were
    // it dropped, a later copy of the line would stand as its first writing.
    for (const write_id of sel.writeIds) {
      destinationWrites.push({
        ...sel.place,
        write_id,
        ...(writeIds.has(write_id) ? {} : { unread: true as const }),
      });
    }
  }

  // The filtered log cannot date a different agent's source. Look up timestamps
  // once, without adding any destinations or following another page.
  const times = [...writes];
  if (edges.length) {
    signal.throwIfAborted();
    const history = await api
      .get(
        'activity',
        { ...(filters.vault ? { vault: filters.vault } : {}), until: at, limit: 200 },
        { signal },
      )
      .catch(() => null);
    if (!history) writeGaps.add('failed');
    else {
      if (history.cut) writeGaps.add('cut');
      if (history.more) writeGaps.add('more');
      times.push(...history.writes.filter((w) => visible.has(noteKey(w))));
    }
  }
  return {
    writes: { state: 'read', since: window.since, until: at, records: times, gaps: [...writeGaps] },
    lines: { state: 'read', at, records: lines, gaps: [...lineGaps] },
    destinationWrites,
    links: {
      state: 'read',
      at,
      gaps: [...linkGaps],
      records: edges.filter(
        ({ from, to }) =>
          isNote(from) && ready.has(placeKey(from)) && isNote(to) && visible.has(noteKey(to)),
      ),
    },
  };
}

export async function snapshot(
  api: ApiClient,
  session: Session,
  filters: ActivityFilters,
  log: Log,
  signal: AbortSignal,
): Promise<ValueInput> {
  const readable = session.vaults.read.filter((v) => !filters.vault || v === filters.vault);
  const now = Date.now();
  const end = filters.until ? Math.min(now, Date.parse(filters.until + 'T23:59:59.999Z')) : now;
  // Activity days include midnight. The measuring interval is open on the left.
  // With no lower bound, cover the trace retention period and every loaded write.
  let start = filters.since ? Date.parse(filters.since + 'T00:00:00Z') - 1 : end - 86_400_000;
  if (!filters.since) {
    for (const write of log.items) {
      const time = Date.parse(write.t);
      if (readable.includes(write.vault) && time <= start) start = time - 1;
    }
  }
  const window = { since: new Date(start).toISOString(), until: new Date(end).toISOString() };
  const [calls, evidence] = await Promise.all([
    recall(api, filters, new Date(now).toISOString(), signal).catch(() => FAILED),
    citations(api, log, filters, readable, window, signal),
  ]);
  return {
    window,
    readable,
    viewer: session.caller.chain,
    calls,
    ...evidence,
    origins: SKIPPED,
    relations: SKIPPED,
    baseline: SKIPPED,
  };
}
