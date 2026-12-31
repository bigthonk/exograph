// How a composer writes (design spec 8.4, 16). Browse calls and write calls do not share
// a read-set: a composer opens a write session (`POST /api/session/new`), sends its id as
// `Exograph-Session` on the reads it makes and on its one `note_append`, and ends it with
// `DELETE /api/session/<id>` when the person cancels or the write is refused. The server
// ends the session itself once `note_append` has written, and after five minutes without
// a request.
//
// The composer talks to this interface only, so tests give it a fake, and the typed
// client is the one place that knows the routes.

import { createContext, useContext, useMemo } from 'react';

import type { ApiClient, CallOptions } from '../api/client';
import type { AppendResult, NoteAppendArgs, ReadArgs, ReadResult } from '../api/generated';
import { useApi } from '../app/session-context';

export interface WriteTransport {
  /** Opens a write session; resolves to its id. */
  open(): Promise<string>;
  /** Ends a write session the person gave up on. Never rejects: the server expires it anyway. */
  close(session: string): Promise<void>;
  /** `read`, inside the write session. */
  read(args: ReadArgs, session: string, signal?: AbortSignal): Promise<ReadResult>;
  /** The one `note_append` of the session. */
  append(args: NoteAppendArgs, session: string, canSend?: () => boolean): Promise<AppendResult>;
}

/** Call options that carry the write session as `Exograph-Session`. */
function inSession(session: string, signal?: AbortSignal, canSend?: () => boolean): CallOptions {
  const options: CallOptions & { session: string } = { session };
  if (signal) options.signal = signal;
  if (canSend) options.canSend = canSend;
  return options;
}

/** The write transport over the tab's typed client. */
export function clientTransport(api: ApiClient): WriteTransport {
  return {
    open: () => api.openSession(),
    close: async (session) => {
      try {
        await api.closeSession(session);
      } catch {
        // Gone already, or unreachable: the server ends an idle session after five minutes.
      }
    },
    read: (args, session, signal) => api.call('read', args, inSession(session, signal)),
    append: (args, session, canSend) =>
      api.call('note_append', args, inSession(session, undefined, canSend)),
  };
}

/** Lets tests (and later a host) give composers another transport. */
export const WriteTransportContext = createContext<WriteTransport | null>(null);

/** The write transport composers use: the context's, else the tab's client. */
export function useWriteTransport(): WriteTransport {
  const given = useContext(WriteTransportContext);
  const api = useApi();
  return useMemo(() => given ?? clientTransport(api), [given, api]);
}
