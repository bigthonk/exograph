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
/** How often a note that changed between `links` and `read` is asked again. */
const MAX_AGAIN = 2;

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

  // Every `links` and `read` call of one opening is one of these.
  let calls = MAX_LINES + MAX_NOTES;
  // A missing page might contain the citation. Never score its evidence as a miss.
  const pages = new Map<string, { edges: Link[]; versions: Set<string> }>();
  // Each call says itself what it left out, the first time and when it is asked again.
  const askLinks = async (key: string, place: Required<PlaceRef>): Promise<void> => {
    signal.throwIfAborted();
    calls--;
    const page = await api
      .call(
        'links',
        { ...place, direction: 'out', kind: ['relation', 'evidence'], limit: 100 },
        { signal },
      )
      .catch(() => null);
    if (!page || page.more || page.cut || page.edges?.some((e) => e.cut)) {
      linkGaps.add(!page ? 'failed' : page.more ? 'more' : 'cut');
      return;
    }
    const found = { edges: [] as Link[], versions: new Set<string>() };
    for (const edge of page.edges ?? []) {
      const { from, to } = edge;
      if (!isNote(from) || placeKey(from) !== key) continue;
      if (from.checksum) found.versions.add(from.checksum);
      if (!isNote(to) || !readable.includes(to.vault) || edge.name === 'src') continue;
      if (!notes.has(noteKey(to)) && notes.size >= MAX_NOTES) {
        lineGaps.add('more');
        continue;
      }
      notes.set(noteKey(to), { vault: to.vault, note: to.note });
      found.edges.push(edge);
    }
    pages.set(key, found);
  };
  for (const [key, { place }] of selected) await askLinks(key, place);
  if (selected.size && !pages.size) return { writes: SKIPPED, lines: SKIPPED, links: FAILED };

  const read = new Map<string, ObsLine[]>();
  const asked = new Set<string>();
  const askRead = async (key: string, { vault, note }: NoteRef): Promise<void> => {
    signal.throwIfAborted();
    calls--;
    asked.add(key);
    const result = await api
      .call('read', { vault, note, verbosity: 'detailed' }, { signal })
      .catch(() => null);
    if (
      !result ||
      !isNote(result.loc) ||
      noteKey(result.loc) !== key ||
      result.truncated ||
      result.cut
    ) {
      lineGaps.add(result ? 'cut' : 'failed');
      return;
    }
    // Every observation is kept: the history of a source is in the lines beside it.
    read.set(
      key,
      (result.lines ?? []).filter((line) => noteKey(line.loc) === key),
    );
  };
  for (const [key, place] of notes) await askRead(key, place);

  // `links` and `read` can have seen two versions of a note, when it was written to between
  // the two calls. An edge then says nothing of which writing of a repeated line it leaves
  // (`leaves` in records.ts). Ask both again, a fixed number of times and out of the same
  // calls, until they speak of one version. If they never do, the edges stay as they are
  // and the lines they leave are listed as unresolved.
  const stale = () =>
    [...pages].flatMap(([key, { versions }]) => {
      const place = selected.get(key)?.place;
      const lines = place ? (read.get(noteKey(place)) ?? []) : [];
      const seen = lines.filter((line) => placeKey(line.loc) === key).map((l) => l.loc.checksum);
      return place && seen.some((version) => [...versions].some((other) => other !== version))
        ? [{ key, place }]
        : [];
    });
  for (let again = 0; again < MAX_AGAIN && calls > 0 && stale().length > 0; again++) {
    for (const { key, place } of stale()) if (calls > 0) await askLinks(key, place);
    // The page may now be ahead of the read, or name a note that was not read yet.
    const late = new Map<string, NoteRef>(stale().map(({ place }) => [noteKey(place), place]));
    for (const [key, place] of notes) if (!asked.has(key)) late.set(key, place);
    for (const [key, place] of late) if (calls > 0) await askRead(key, place);
  }
  // A note the second answer named, with no call left to read it.
  if ([...notes.keys()].some((key) => !asked.has(key))) lineGaps.add('more');

  // The notes and links are as they stood when the last of them was answered, which is
  // after the end of the window was taken, also when the clock has not moved since. A line
  // in them may have been written after the window, and the log to its end says nothing of
  // such a line. A write the log lists was made by that end (`linesOf` in records.ts).
  const readAt = new Date(Math.max(Date.now(), Date.parse(at) + 1)).toISOString();
  const visible = new Set(read.keys());
  const lines = [...read.values()].flat();
  if (lines.some((line) => line.cut)) lineGaps.add('cut');
  const edges = [...pages.values()].flatMap((page) => page.edges);
  const verifiedByKey = new Map<string, Set<string>>();
  for (const line of lines) {
    const key = placeKey(line.loc);
    const sel = selected.get(key);
    if (!sel || !line.write_id || !sel.writeIds.has(line.write_id)) continue;
    const set = verifiedByKey.get(key) ?? new Set<string>();
    set.add(line.write_id);
    verifiedByKey.set(key, set);
  }
  const ready = new Set([...verifiedByKey.keys()].filter((key) => pages.has(key)));
  const missingWrite = [...selected].some(
    ([key, { writeIds }]) => (verifiedByKey.get(key)?.size ?? 0) < writeIds.size,
  );
  if (verifiedByKey.size < selected.size || missingWrite) lineGaps.add('failed');
  if (selected.size && !ready.size) return NO_EVIDENCE;

  // Every write the log lists for a line that was linked and read, also one that the read
  // did not return: the rule finds it in the log and leaves the line unresolved.
  const destinationWrites: DestinationWriteRef[] = [...ready].flatMap((key) => {
    const sel = selected.get(key);
    return sel ? [...sel.writeIds].map((write_id) => ({ ...sel.place, write_id })) : [];
  });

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
    lines: { state: 'read', at: readAt, records: lines, gaps: [...lineGaps] },
    destinationWrites,
    links: {
      state: 'read',
      at: readAt,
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
