import { ApiError, type ApiClient } from '../../api/client';
import type { NoteLoc, ReadResult, Session } from '../../api/generated';
import { readToken } from '../../api/token';
import type { LiveEvent } from '../../live/types';
import { lineBody, textByLine } from '../../provenance';
import {
  AccessChanged,
  classifyTransfers,
  loadTransferInput,
  type GapReason,
  type TransferInput,
} from '../transfers';
import { callsFrom, measureValue, type PlaceRef, type ValueInput } from '../value';

export const placeKey = ({ vault, note, line_id }: PlaceRef) =>
  JSON.stringify([vault, note, line_id]);

export function viewerKey({ caller, vaults }: Session) {
  return JSON.stringify([caller.actor, caller.chain, vaults.read]);
}

const EXTRA_READS = 10;
const SOFT = new Set(['not_found', 'ambiguous', 'not_indexed', 'cursor_expired']);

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
  const missing = new Set<GapReason>();
  let left = EXTRA_READS;
  for (const { from } of input.links ?? []) {
    if (!('note' in from) || from.cut || !input.readable.includes(from.vault)) continue;
    const { vault, note } = from;
    const key = placeKey({ vault, note });
    if (seen.has(key)) continue;
    seen.add(key);
    let span: [number, number] | undefined;
    for (;;) {
      if (!left) {
        missing.add('call-limit');
        break;
      }
      left--;
      check();
      try {
        const read = await api.call(
          'read',
          { vault, note, verbosity: 'detailed', max_lines: 2000, ...(span && { lines: span }) },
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
        if (read.cut) missing.add('answer-missing');
        if (!read.truncated) break;
        if (!read.next || read.next[0] <= (span?.[0] ?? 1)) {
          missing.add('answer-missing');
          break;
        }
        span = read.next;
      } catch (error) {
        if (!(error instanceof ApiError) || (error.status !== 404 && !SOFT.has(error.code)))
          throw error;
        missing.add('answer-missing');
        break;
      }
    }
  }
  if (left < EXTRA_READS) await session();
  check();
  const report = reportOf(input, reads, viewer, until);
  // The supplement can limit previews and metrics, never the detector's totals.
  for (const reason of missing) {
    if (!report.gaps.some((gap) => gap.reason === reason))
      report.gaps.push({ reason, count: 0, examples: [] });
  }
  return report;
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
  const end = Date.parse(until);
  let start = end - 86_400_000;
  let afterCutoff = false;
  for (const { t } of [...writes, ...(events ?? [])]) {
    if (Date.parse(t) > end) afterCutoff = true;
    if (Date.parse(t) <= start) start = Date.parse(t) - 1000;
  }
  const window = { since: new Date(start).toISOString(), until };
  const calls = callsFrom(events ? [{ events }] : [], until);
  const lines = reads.flatMap((read) => read.lines ?? []);
  // Neither the retained trace nor the subset of linked notes is a census.
  // A dated stamp alone isn't an exact event time for the counters.
  const partial = { state: 'read', gaps: ['more'], at: until } as const;
  const cross = transfers.filter((t) => t.time.basis !== 'stamp');
  const uncertain = (...reasons: GapReason[]) => gaps.some((gap) => reasons.includes(gap.reason));
  const either =
    afterCutoff ||
    uncertain(
      'call-limit',
      'answer-missing',
      'line-unknown',
      'time-unclear',
      'author-unverified',
      'writes-partial',
    );
  const readsUnknown =
    !events?.length || either || uncertain('trace-missing', 'trace-partial', 'read-lines-unknown');
  const writesUnknown = either || uncertain('links-partial', 'pointer-unresolved');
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
      !cross.length && (readsUnknown || writesUnknown || transfers.length > 0)
        ? unread
        : {
            state: 'read',
            ...window,
            gaps: ['more'],
            records: cross.map(({ source, destination, kind, receiver, time }) => ({
              from: source.author.actor,
              to: receiver.actor,
              source: { vault: source.vault, note: source.note, line_id: source.line_id },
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
    afterCutoff,
    readsUnknown,
    writesUnknown,
  };
}

export type ImpactReport = ReturnType<typeof reportOf>;
