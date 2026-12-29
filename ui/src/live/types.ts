// Live activity events (design spec 8.6 and 16). The page loads GET /api/trace, then
// reads GET /api/events as a fetch stream so it can send Authorization.

/** A place an event names: a note, a span of code, a commit, or a repository. */
export interface Place {
  kind: string;
  vault?: string;
  note?: string;
  line_id?: string;
  rank?: number;
  repo?: string;
  path?: string;
  symbol?: string;
  commit?: string;
}

export interface EventCounts {
  hits?: number;
  edges?: number;
  lines?: number;
}

export interface EventWrite {
  vault: string;
  note: string;
  line_ids: string[];
}

export interface EventError {
  code: string;
  message?: string;
}

/** One tool call as the viewer may see it. */
export interface LiveEvent {
  seq: number;
  t: string;
  session: string;
  tool: string;
  ok: boolean;
  ms: number;
  transport?: 'stdio' | 'http';
  via?: 'ui';
  chain?: string[];
  client?: string;
  args_summary?: string;
  counts?: EventCounts;
  subject?: Place;
  touched?: Place[];
  write?: EventWrite;
  error?: EventError;
  /** The SSE id, `<epoch>-<seq>`, used to resume with Last-Event-ID. */
  cursor?: string;
}

export type StreamStatus = 'idle' | 'connecting' | 'live' | 'lost' | 'denied';

export interface StreamHandlers {
  /** The history's file, even when no calls are visible. Absent epoch means no file. */
  onHistory?: (epoch: string | undefined) => void;
  onEvent: (event: LiveEvent, history?: boolean) => void;
  onReset: () => void;
  onGap: (reason?: 'limit') => void;
  onOpen: (polling?: boolean) => void;
  /**
   * A refusal (403), or a trace that is not there (404), ends access to the trace
   * without signing the viewer out.
   */
  onLost: (message?: string, refused?: boolean) => void;
  onDenied: (message: string, token?: string | null) => void;
}

export interface LiveSource {
  start: (handlers: StreamHandlers, signal: AbortSignal) => void;
}
