import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ReadResult, Session } from '../../api/generated';
import { readToken } from '../../api/token';
import type { LiveEvent } from '../../live/types';
import { lineBody, textByLine } from '../../provenance';
import {
  AccessChanged,
  classifyTransfers,
  loadTransferInput,
  type TransferInput,
} from '../transfers';
import { callsFrom, measureValue, type PlaceRef, type ValueInput } from '../value';

export const placeKey = ({ vault, note, line_id }: PlaceRef) =>
  JSON.stringify([vault, note, line_id]);

export function viewerKey({ caller, vaults }: Session) {
  return JSON.stringify([caller.actor, caller.chain, vaults.read]);
}

// The detector reads the targets of links. For session reuse the metrics also
// need the observation lines at their origins, including the writing session.
export async function loadImpact(api: ApiClient, viewer: Session, signal: AbortSignal) {
  const until = new Date().toISOString();
  const token = readToken();
  const check = () => {
    signal.throwIfAborted();
    if (readToken() !== token) throw new AccessChanged();
  };
  const session = async () => {
    check();
    const latest = await api.session({ signal });
    check();
    if (viewerKey(latest) !== viewerKey(viewer)) throw new AccessChanged();
    return latest;
  };
  const input = await loadTransferInput(
    { session, get: api.get.bind(api), call: api.call.bind(api) },
    { signal },
  );
  const reads = [...(input.reads ?? [])];
  const seen = new Set(reads.flatMap(({ loc }) => ('note' in loc ? [placeKey(loc)] : [])));
  let left = 10;
  for (const { from } of input.links ?? []) {
    if (!('note' in from) || from.cut || !input.readable.includes(from.vault)) continue;
    const { vault, note } = from;
    const key = placeKey({ vault, note });
    if (seen.has(key)) continue;
    if (left === 0) break;
    seen.add(key);
    left--;
    check();
    try {
      const read = await api.call(
        'read',
        { vault, note, verbosity: 'detailed', max_lines: 2000 },
        { signal },
      );
      if (
        !('note' in read.loc) ||
        read.loc.vault !== vault ||
        read.loc.note !== note ||
        read.lines?.some(({ loc }) => loc.vault !== vault || loc.note !== note)
      )
        throw new AccessChanged();
      reads.push(read);
    } catch (error) {
      if (!(error instanceof ApiError && error.status === 404)) throw error;
    }
  }
  if (left < 10) await session();
  check();
  return reportOf(input, reads, viewer, until);
}

export interface RecordDetails {
  loc?: NoteLoc;
  writtenAt?: string;
  words?: string;
}

function details(input: TransferInput, reads: ReadResult[]) {
  const records = new Map<string, RecordDetails>();
  for (const write of input.writes ?? []) {
    for (const line of write.lines) {
      records.set(placeKey({ ...write, line_id: line.line_id }), {
        writtenAt: write.t,
        ...(!line.cut && { words: lineBody(line.text) }),
      });
    }
  }
  for (const read of reads) {
    const text = textByLine(read);
    for (const { loc, cut } of read.lines ?? []) {
      if (loc.cut || !loc.line_id || cut) continue;
      const key = placeKey(loc);
      const record = records.get(key);
      const raw = loc.lines && text.get(loc.lines[0]);
      records.set(key, { ...(raw && !read.cut ? { words: lineBody(raw) } : {}), ...record, loc });
    }
  }
  return records;
}

const unread = { state: 'unread', why: 'not-asked' } as const;

function reportOf(input: TransferInput, reads: ReadResult[], viewer: Session, until: string) {
  const { transfers, gaps } = classifyTransfers(input, { asOf: until });
  const { readable, writes = [], links = [], missing = [] } = input;
  const records = details(input, reads);
  // The trace route already excludes this viewer's own UI calls. Use only
  // the detector's rechecked events, never the initial trace page.
  const events = input.calls?.map(
    ({ seq, t, session, tool, ok, ms, chain, counts, subject, touched, write }): LiveEvent => ({
      seq,
      t,
      session,
      tool,
      ok,
      ms,
      ...(chain && { chain }),
      ...(counts && { counts }),
      ...(subject && { subject }),
      ...(touched && { touched: [...touched] }),
      ...(write && { write: { ...write, line_ids: [...write.line_ids] } }),
    }),
  );
  // Span starts are exclusive. Include the oldest event, even on a one-record page.
  let start = Date.parse(until) - 86_400_000;
  for (const { t } of [...writes, ...(events ?? [])]) {
    if (Date.parse(t) <= start) start = Date.parse(t) - 1000;
  }
  const window = { since: new Date(start).toISOString(), until };
  const calls = callsFrom(events ? [{ events }] : [], until);
  const lines = reads.flatMap((read) => read.lines ?? []);
  // Neither the retained trace nor the subset of linked notes is a census.
  // A dated stamp alone isn't an exact event time for the counters.
  const partial = { state: 'read', gaps: ['more'], at: until } as const;
  const cross = transfers.filter((t) => t.time.basis !== 'stamp');
  const values: ValueInput = {
    window,
    readable,
    viewer: viewer.caller.chain,
    calls:
      calls.state === 'read' && missing.includes('trace-partial')
        ? { ...calls, gaps: ['more'] }
        : calls,
    writes: {
      state: 'read',
      ...window,
      records: writes,
      gaps: missing.includes('writes-partial') || writes.some((w) => w.cut) ? ['more'] : [],
    },
    lines: lines.length ? { ...partial, records: lines } : unread,
    links: links.length ? { ...partial, records: links } : unread,
    origins: unread,
    baseline: unread,
    relations: unread,
    crossAgent:
      !cross.length && (!events?.length || missing.includes('writes-partial'))
        ? unread
        : {
            state: 'read',
            ...window,
            gaps: ['more'],
            records: cross.map(({ source, destination, kind, receiver, time }) => ({
              from: source.author.actor,
              to: receiver.actor,
              source,
              t: time.at,
              strength: kind,
              ...(destination && { destination }),
            })),
          },
  };
  return {
    transfers: transfers.reverse(),
    gaps,
    readable,
    records,
    links,
    metrics: measureValue(values),
    hasStamps: cross.length !== transfers.length,
    readsUnknown: !events?.length,
    writesUnknown: !writes.length && missing.includes('writes-partial'),
  };
}

export type ImpactReport = ReturnType<typeof reportOf>;
