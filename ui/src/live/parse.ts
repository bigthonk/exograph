// Server-sent events, as GET /api/events writes them: `id`, `event` and `data` lines,
// comments (`:`), and a blank line between frames. Incomplete frames stay in the buffer.

import type { EventCounts, EventError, EventWrite, LiveEvent, Place } from './types';

export interface SseFrame {
  id?: string;
  event: string;
  data: string;
}

export interface SseParser {
  /** Bytes or text from the stream. Returns every complete frame. */
  push: (chunk: string) => SseFrame[];
  /** The leftover after the stream ends; a trailing incomplete frame is dropped. */
  rest: () => string;
}

function parseBlock(block: string): SseFrame | null {
  let id: string | undefined;
  let event = 'message';
  const data: string[] = [];
  let sawField = false;
  for (const raw of block.split('\n')) {
    const line = raw.endsWith('\r') ? raw.slice(0, -1) : raw;
    if (line === '' || line.startsWith(':')) continue;
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'id') {
      id = value;
      sawField = true;
    } else if (field === 'event') {
      event = value;
      sawField = true;
    } else if (field === 'data') {
      data.push(value);
      sawField = true;
    } else if (field === 'retry') {
      sawField = true;
    }
  }
  if (!sawField || (data.length === 0 && event === 'message' && id === undefined)) return null;
  const frame: SseFrame = { event, data: data.join('\n') };
  if (id !== undefined) frame.id = id;
  return frame;
}

export function createSseParser(): SseParser {
  let buffer = '';
  return {
    push(chunk: string): SseFrame[] {
      buffer += chunk.replace(/\r\n/g, '\n').replace(/\r/g, '\n');
      const frames: SseFrame[] = [];
      let split = buffer.indexOf('\n\n');
      while (split !== -1) {
        const block = buffer.slice(0, split);
        buffer = buffer.slice(split + 2);
        const frame = parseBlock(block);
        if (frame) frames.push(frame);
        split = buffer.indexOf('\n\n');
      }
      return frames;
    },
    rest() {
      return buffer;
    },
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function asString(value: unknown): string | undefined {
  return typeof value === 'string' ? value : undefined;
}

function asNumber(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

function parsePlace(value: unknown): Place | undefined {
  if (!isRecord(value) || typeof value['kind'] !== 'string') return undefined;
  const place: Place = { kind: value['kind'] };
  const vault = asString(value['vault']);
  const note = asString(value['note']);
  const lineId = asString(value['line_id']);
  const rank = asNumber(value['rank']);
  const repo = asString(value['repo']);
  const path = asString(value['path']);
  const symbol = asString(value['symbol']);
  const commit = asString(value['commit']);
  if (vault !== undefined) place.vault = vault;
  if (note !== undefined) place.note = note;
  if (lineId !== undefined) place.line_id = lineId;
  if (rank !== undefined) place.rank = rank;
  if (repo !== undefined) place.repo = repo;
  if (path !== undefined) place.path = path;
  if (symbol !== undefined) place.symbol = symbol;
  if (commit !== undefined) place.commit = commit;
  return place;
}

function parseCounts(value: unknown): EventCounts | undefined {
  if (!isRecord(value)) return undefined;
  const counts: EventCounts = {};
  const hits = asNumber(value['hits']);
  const edges = asNumber(value['edges']);
  const lines = asNumber(value['lines']);
  if (hits !== undefined) counts.hits = hits;
  if (edges !== undefined) counts.edges = edges;
  if (lines !== undefined) counts.lines = lines;
  return counts;
}

function parseWrite(value: unknown): EventWrite | undefined {
  if (!isRecord(value)) return undefined;
  const vault = asString(value['vault']);
  const note = asString(value['note']);
  const ids = value['line_ids'];
  if (vault === undefined || note === undefined || !Array.isArray(ids)) return undefined;
  const line_ids = ids.filter((id): id is string => typeof id === 'string');
  return { vault, note, line_ids };
}

function parseError(value: unknown): EventError | undefined {
  if (!isRecord(value) || typeof value['code'] !== 'string') return undefined;
  const error: EventError = { code: value['code'] };
  const message = asString(value['message']);
  if (message !== undefined) error.message = message;
  return error;
}

/** Reads one `call` payload. Unknown fields are ignored; a missing required field fails. */
export function parseLiveEvent(data: string, cursor?: string): LiveEvent | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(data) as unknown;
  } catch {
    return null;
  }
  if (!isRecord(parsed)) return null;
  const seq = asNumber(parsed['seq']);
  const t = asString(parsed['t']);
  const session = asString(parsed['session']);
  const tool = asString(parsed['tool']);
  const ok = parsed['ok'];
  const ms = asNumber(parsed['ms']);
  if (
    seq === undefined ||
    t === undefined ||
    session === undefined ||
    tool === undefined ||
    typeof ok !== 'boolean' ||
    ms === undefined
  ) {
    return null;
  }
  const event: LiveEvent = { seq, t, session, tool, ok, ms };
  if (cursor !== undefined) event.cursor = cursor;
  const transport = parsed['transport'];
  if (transport === 'stdio' || transport === 'http') event.transport = transport;
  if (parsed['via'] === 'ui') event.via = 'ui';
  if (Array.isArray(parsed['chain'])) {
    event.chain = parsed['chain'].filter((c): c is string => typeof c === 'string');
  }
  const client = asString(parsed['client']);
  if (client !== undefined) event.client = client;
  const summary = asString(parsed['args_summary']);
  if (summary !== undefined) event.args_summary = summary;
  const counts = parseCounts(parsed['counts']);
  if (counts) event.counts = counts;
  const subject = parsePlace(parsed['subject']);
  if (subject) event.subject = subject;
  if (Array.isArray(parsed['touched'])) {
    event.touched = parsed['touched']
      .map(parsePlace)
      .filter((place): place is Place => place !== undefined);
  }
  const write = parseWrite(parsed['write']);
  if (write) event.write = write;
  const error = parseError(parsed['error']);
  if (error) event.error = error;
  return event;
}

export function deniedMessage(data: string): string {
  try {
    const parsed = JSON.parse(data) as unknown;
    if (
      isRecord(parsed) &&
      isRecord(parsed['error']) &&
      typeof parsed['error']['message'] === 'string'
    ) {
      return parsed['error']['message'];
    }
  } catch {
    // The stream ended; the page treats this as a lost credential.
  }
  return 'unauthorized';
}
