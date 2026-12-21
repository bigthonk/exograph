// The life of one composer (design spec 8.4): its write session, the read of its target
// note inside that session, and its one `note_append`, with the error rules of 8.4.
// The form is Composer.tsx; this hook holds what talks to the server.

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import type { AppendResult, ReadResult } from '../api/generated';
import type { ComposeRequest } from '../provenance';
import { noteTitle, textByLine } from '../provenance';
import { appendArgs, initialDraft, type Draft, type DraftField } from './draft';
import { useWriteTransport } from './transport';

/** A session idle this long is opened again before a write: the server ends it at five minutes. */
export const SESSION_REFRESH_MS = 4 * 60 * 1000;

export type Phase = 'opening' | 'ready' | 'appending' | 'done';

/** What the server said about the last write or read, in the words the composer shows. */
export interface ServerProblem {
  /** The sentence the error summary leads with. */
  summary: string;
  /** The server's own message, and its code. */
  message: string;
  code: string;
  /** The field the server named, when it named one. */
  field?: DraftField;
}

/** Where the target note stands, for the Note field of a new observation. */
export type NoteState =
  | { state: 'idle' }
  | { state: 'checking' }
  | { state: 'existing'; title: string }
  | { state: 'create' }
  | { state: 'failed'; problem: ServerProblem };

/** The field a server error names: `invalid_argument` has `field`, `invalid_line` a reason. */
export function fieldOf(error: ApiError): DraftField | undefined {
  const named = (error.field ?? '').toLowerCase();
  const reason = (error.body?.error.reason ?? '').toLowerCase();
  const hint = named || reason;
  if (hint === '') return undefined;
  if (/unsourced/.test(hint)) return 'unsourced';
  if (/source/.test(hint)) return 'sources';
  if (/effective_to/.test(hint)) return 'effectiveTo';
  if (/effective_from/.test(hint)) return 'effectiveFrom';
  if (/categor/.test(hint)) return 'category';
  if (/evidence/.test(hint)) return 'evidence';
  if (/\bdate\b/.test(hint)) return 'date';
  if (/title/.test(hint)) return 'title';
  if (/\btype\b/.test(hint)) return 'type';
  if (/vault/.test(hint)) return 'vault';
  if (/note|path/.test(named)) return 'note';
  return 'text';
}

/** The words of 8.4's error list for a failed write. */
export function describeWriteError(error: unknown, vault: string): ServerProblem {
  if (!(error instanceof ApiError)) {
    return {
      summary: 'The write did not go through.',
      message: error instanceof Error ? error.message : String(error),
      code: 'internal',
    };
  }
  const base = { message: error.message, code: error.code };
  const field = fieldOf(error);
  switch (error.code) {
    case 'stale_checksum':
      return {
        ...base,
        summary:
          'The note changed since it was read. It has been read again and your draft is kept: check it and append again.',
      };
    case 'invalid_line':
      return {
        ...base,
        summary: 'The server refused the line.',
        message: error.body?.error.reason ?? error.message,
        ...(field ? { field } : {}),
      };
    case 'invalid_argument':
      return { ...base, summary: 'The server refused an argument.', ...(field ? { field } : {}) };
    case 'refused':
      return error.status === 429
        ? { ...base, summary: 'Too many requests. Wait a moment, then append again.' }
        : { ...base, summary: `You cannot write to ${vault}.` };
    case 'not_found':
      return { ...base, summary: 'The note or its vault is gone, or was never readable.' };
    case 'network':
      return { ...base, summary: 'The server could not be reached. Your draft is kept.' };
    default:
      return error.status === 503
        ? { ...base, summary: 'The server is busy. Your draft is kept: append again.' }
        : { ...base, summary: 'The write did not go through. Your draft is kept.' };
  }
}

interface Session {
  id: string;
  /** When the session last carried a request, by `Date.now()`. */
  used: number;
}

function loc(read: ReadResult): { checksum: string } | undefined {
  return 'note' in read.loc ? { checksum: read.loc.checksum } : undefined;
}

export interface Composer {
  draft: Draft;
  setDraft: (update: (draft: Draft) => Draft) => void;
  phase: Phase;
  note: NoteState;
  /** A failure to open the session or read the note: the composer cannot write until retried. */
  openProblem: ServerProblem | undefined;
  /** The last refused write. */
  writeProblem: ServerProblem | undefined;
  /** Opens the session and reads the note again, after `openProblem`. */
  retry: () => void;
  /** Looks the note of a new observation up again, after its vault or path changed. */
  checkNote: () => void;
  /** Sends the draft; resolves to the answer, or undefined when the write failed. */
  submit: () => Promise<AppendResult | undefined>;
  /** Ends the session the person gave up on. */
  cancel: () => void;
}

export function useComposer(request: ComposeRequest): Composer {
  const transport = useWriteTransport();
  const [draft, setDraftState] = useState<Draft>(() => initialDraft(request));
  const [phase, setPhase] = useState<Phase>('opening');
  const [note, setNote] = useState<NoteState>({ state: 'idle' });
  const [openProblem, setOpenProblem] = useState<ServerProblem>();
  const [writeProblem, setWriteProblem] = useState<ServerProblem>();
  const [attempt, setAttempt] = useState(0);
  const session = useRef<Session | null>(null);
  const draftRef = useRef(draft);
  const finished = useRef(false);
  const lookup = useRef<AbortController | null>(null);

  const setDraft = useCallback((update: (draft: Draft) => Draft) => {
    setDraftState((d) => {
      const next = update(d);
      draftRef.current = next;
      return next;
    });
  }, []);

  /**
   * Reads the target note in `id`: its checksum for `expected_checksum`, and, for a new
   * observation, whether it exists. Resolves to the checksum, `null` when the note does
   * not exist yet, or undefined when there was nothing to read or the read failed.
   */
  const readNote = useCallback(
    async (id: string, signal?: AbortSignal): Promise<string | null | undefined> => {
      const d = draftRef.current;
      const path = d.note.trim();
      if (path === '' || d.vault === '') {
        setNote({ state: 'idle' });
        if (d.kind === 'new') setDraft((x) => ({ ...x, noteMode: 'unknown' }));
        return undefined;
      }
      setNote({ state: 'checking' });
      try {
        const read = await transport.read(
          { vault: d.vault, note: path, verbosity: 'concise' },
          id,
          signal,
        );
        if (session.current?.id === id) session.current.used = Date.now();
        const found = loc(read);
        if (!found)
          throw new ApiError(
            0,
            'internal',
            'The server answered with something other than a note.',
          );
        setNote({ state: 'existing', title: noteTitle(textByLine(read), path) });
        setDraft((x) => ({ ...x, noteMode: 'existing', checksum: found.checksum }));
        return found.checksum;
      } catch (error) {
        if (signal?.aborted) return undefined;
        if (error instanceof ApiError && error.code === 'not_found' && d.kind === 'new') {
          setNote({ state: 'create' });
          setDraft((x) => ({ ...x, noteMode: 'create', checksum: '' }));
          return null;
        }
        const problem = describeWriteError(error, d.vault);
        setNote({ state: 'failed', problem });
        if (d.kind === 'new') setDraft((x) => ({ ...x, noteMode: 'unknown' }));
        throw error;
      }
    },
    [transport, setDraft],
  );

  const openSession = useCallback(async (): Promise<string> => {
    const id = await transport.open();
    if (finished.current) {
      // The person left while it opened.
      void transport.close(id);
      throw new DOMException('closed', 'AbortError');
    }
    session.current = { id, used: Date.now() };
    return id;
  }, [transport]);

  // Opening the composer opens its write session, which first reads the target note.
  useEffect(() => {
    let live = true;
    // StrictMode runs effects twice: the unmount cleanup below has run once by now.
    finished.current = false;
    openSession()
      .then((id) => readNote(id))
      .then(
        () => {
          if (live) setPhase('ready');
        },
        (error: unknown) => {
          if (!live || (error instanceof DOMException && error.name === 'AbortError')) return;
          setOpenProblem(describeWriteError(error, draftRef.current.vault) satisfies ServerProblem);
          setPhase('ready');
        },
      );
    return () => {
      live = false;
    };
  }, [attempt, openSession, readNote]);

  // A composer that goes away without writing ends its session.
  useEffect(
    () => () => {
      finished.current = true;
      lookup.current?.abort();
      const open = session.current;
      session.current = null;
      if (open) void transport.close(open.id);
    },
    [transport],
  );

  const retry = useCallback(() => {
    const open = session.current;
    session.current = null;
    if (open) void transport.close(open.id);
    setPhase('opening');
    setOpenProblem(undefined);
    setAttempt((n) => n + 1);
  }, [transport]);

  const checkNote = useCallback(() => {
    lookup.current?.abort();
    const controller = new AbortController();
    lookup.current = controller;
    const run = async () => {
      const id = session.current?.id ?? (await openSession());
      await readNote(id, controller.signal);
    };
    run().catch(() => undefined);
  }, [openSession, readNote]);

  const submit = useCallback(async (): Promise<AppendResult | undefined> => {
    const before = draftRef.current;
    setPhase('appending');
    setWriteProblem(undefined);
    try {
      // A session the server may have ended is opened again, and the note read again in
      // it; a note that changed meanwhile is handled as stale_checksum.
      let id = session.current?.id;
      const idle = session.current ? Date.now() - session.current.used : Infinity;
      if (id === undefined || idle > SESSION_REFRESH_MS) {
        if (id !== undefined) void transport.close(id);
        session.current = null;
        id = await openSession();
        const checksum = await readNote(id);
        if (before.noteMode === 'existing' && checksum !== before.checksum) {
          setWriteProblem(
            describeWriteError(
              new ApiError(409, 'stale_checksum', 'The note changed since it was read.'),
              before.vault,
            ),
          );
          setPhase('ready');
          return undefined;
        }
      }
      const args = appendArgs(draftRef.current);
      const result = await transport.append(args, id);
      // The server ends the session once note_append returns.
      session.current = null;
      finished.current = true;
      setPhase('done');
      return result;
    } catch (error) {
      // Whatever the answer, the server has ended this session.
      session.current = null;
      if (error instanceof DOMException && error.name === 'AbortError') return undefined;
      const problem = describeWriteError(error, before.vault);
      setWriteProblem(problem);
      if (error instanceof ApiError && error.code === 'stale_checksum') {
        // Reload the note and keep the draft (spec 8.4).
        try {
          const id = await openSession();
          await readNote(id);
        } catch {
          // The summary already says what happened; the next Append tries again.
        }
      }
      setPhase('ready');
      return undefined;
    }
  }, [openSession, readNote, transport]);

  const cancel = useCallback(() => {
    finished.current = true;
    lookup.current?.abort();
    const open = session.current;
    session.current = null;
    if (open) void transport.close(open.id);
  }, [transport]);

  return {
    draft,
    setDraft,
    phase,
    note,
    openProblem,
    writeProblem,
    retry,
    checkNote,
    submit,
    cancel,
  };
}
