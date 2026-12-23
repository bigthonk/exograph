// The life of one composer (design spec 8.4): its write session, the read of its target
// note inside that session, and its one `note_append`, with the error rules of 8.4.
// The form is Composer.tsx; this hook holds what talks to the server.

import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import type { AppendResult, Lines, ReadResult } from '../api/generated';
import { noteTitle, type ComposeRequest } from '../provenance';
import { appendArgs, initialDraft, withNoteChange, type Draft, type DraftField } from './draft';
import {
  holdsLine,
  noteChange,
  replacementsIn,
  titleIn,
  type NoteChange,
  type NoteText,
} from './note-change';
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
  /** `known`: the title is the note's; else it is its path's, and a part was not read. */
  | {
      state: 'existing';
      title: string;
      known: boolean;
      /** The line the draft is about is not in the note any more, as the request had it. */
      gone: boolean;
    }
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

/** The most further parts of a long note read for a comparison (400 lines each). */
const MAX_PARTS = 50;

/**
 * The whole text of a note from the first part read, following `next`. A part that
 * fails, or is of a note that changed in between, leaves the text incomplete: the
 * comparison says so, and the checksum still guards the write. `onPart` gets what there
 * is after every part, for a caller that may not wait for the end.
 */
export async function wholeText(
  first: ReadResult,
  readPart: (lines: Lines) => Promise<ReadResult>,
  onPart?: (soFar: NoteText) => void,
): Promise<NoteText> {
  const checksum = loc(first)?.checksum;
  let text = first.text;
  let last = first;
  onPart?.({ text, complete: !last.truncated });
  for (let parts = 0; last.truncated; parts += 1) {
    if (!last.next || parts === MAX_PARTS) return { text, complete: false };
    try {
      last = await readPart(last.next);
    } catch {
      return { text, complete: false };
    }
    if (loc(last)?.checksum !== checksum) return { text, complete: false };
    text += (text.endsWith('\n') ? '' : '\n') + last.text;
    onPart?.({ text, complete: !last.truncated });
  }
  return { text, complete: true };
}

/** A note as last read: what a draft is based on. `checksum` is null when there was none. */
interface Seen extends NoteText {
  /** Its vault and path. */
  of: string;
  checksum: string | null;
  /** The line the draft is about is surely not in it any more. */
  gone: boolean;
}

/** Whether a text holds more than another read of the same note at the same checksum. */
function saysMore(now: NoteText, before: NoteText): boolean {
  return (now.complete && !before.complete) || now.text.length > before.text.length;
}

function placeOf(draft: Draft): string {
  return JSON.stringify([draft.vault, draft.note.trim()]);
}

/** What changed in the note, and when the person comes to compare it with their draft. */
export interface DraftChange extends NoteChange {
  /**
   * `opened`: before anything was sent, the line to replace had a replacement already;
   * `stale`: a save was refused, nothing of it was written; `lost`: an earlier save got
   * no answer, and the note is not what it was before that save.
   */
  when: 'opened' | 'stale' | 'lost';
}

/** Whether an answer to an append names the one line it wrote; the client takes any object for one. */
function saysWhatItWrote(answer: AppendResult): boolean {
  const result: { [K in keyof AppendResult]?: unknown } = answer;
  const author = result.author as { actor?: unknown } | null | undefined;
  return (
    typeof result.vault === 'string' &&
    typeof result.note === 'string' &&
    typeof author?.actor === 'string' &&
    Array.isArray(result.written) &&
    result.written.length === 1 &&
    result.written.every(
      (w: { line_id?: unknown } | null) =>
        typeof w?.line_id === 'string' && /^[0-9a-f]{12}$/.test(w.line_id),
    ) &&
    (result.text === undefined ||
      (Array.isArray(result.text) && result.text.every((t) => typeof t === 'string')))
  );
}

/** What a save, or the opening read, had to say about one note. */
interface Told {
  /** The note's vault and path: about another one it says nothing. */
  of: string;
  /** The checksum the change was read at: of a later text it says nothing. */
  checksum?: string | null;
  problem?: ServerProblem;
  change?: DraftChange;
}

/**
 * Whether the server surely wrote nothing: it refused the call (any 4xx), or was too busy
 * to take it. An answer that never came, or that no one can read, or a failure inside the
 * server leaves it open whether the line was written.
 */
function surelyRefused(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    ((error.status >= 400 && error.status < 500) || error.status === 503)
  );
}

/** How a session given up while it opened ends: by the person, not by the network. */
const CLOSED = new DOMException('closed', 'AbortError');

const STALE = new ApiError(409, 'stale_checksum', 'The note changed since it was read.');

const GONE: ServerProblem = {
  summary:
    'The line is not in its note any more, so nothing was sent. Your draft is kept: find the line again.',
  message: 'The note changed since the line was opened.',
  code: 'stale_checksum',
};

export interface Composer {
  draft: Draft;
  /** Changes the draft; while a save runs it does nothing, so what was confirmed is sent. */
  setDraft: (update: (draft: Draft) => Draft) => void;
  phase: Phase;
  note: NoteState;
  /** A failure to open the session or read the note: the composer cannot write until retried. */
  openProblem: ServerProblem | undefined;
  /** The last refused write. */
  writeProblem: ServerProblem | undefined;
  /** What changed in the note since the person's draft was based on it, until the next save. */
  change: DraftChange | undefined;
  /** The line is on its way to the server: it can no longer be cancelled. */
  sent: boolean;
  /** Opens the session and reads the note again, after `openProblem`. */
  retry: () => void;
  /** Looks the note of a new observation up again, after its vault or path changed. */
  checkNote: () => void;
  /**
   * Sends the draft; resolves to the answer, or undefined when the write failed.
   * `mayWrite` is asked last, right before the line goes out.
   */
  submit: (mayWrite?: () => boolean) => Promise<AppendResult | undefined>;
  /**
   * Ends the session the person gave up on, with nothing written. False once the line
   * was sent: then the answer decides, and the composer stays open for it.
   */
  cancel: () => boolean;
}

/** `start` adapts the draft the composer opens with, once. */
export function useComposer(
  request: ComposeRequest,
  start: (draft: Draft) => Draft = (draft) => draft,
): Composer {
  const transport = useWriteTransport();
  const [draft, setDraftState] = useState<Draft>(() => start(initialDraft(request)));
  const [phase, setPhase] = useState<Phase>('opening');
  const [note, setNote] = useState<NoteState>({ state: 'idle' });
  const [openProblem, setOpenProblem] = useState<ServerProblem>();
  const [told, setTold] = useState<Told>();
  const [sent, setSent] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const session = useRef<Session | null>(null);
  // A session being opened, so two callers never open two; and a count that goes up
  // whenever the sessions in hand are given up, so an open that lands late is closed.
  const opening = useRef<Promise<string> | null>(null);
  const epoch = useRef(0);
  const draftRef = useRef(draft);
  const finished = useRef(false);
  const sending = useRef(false);
  const saving = useRef(false);
  const seen = useRef<Seen | null>(null);
  // Once a save of a note did not go through: the note as the person last knew it, which
  // is what the next save compares with. It moves on only when a comparison was shown,
  // unlike `seen`, which any lookup moves.
  // `partly` is what was shown of a text that could only be read in part; `opened`: no
  // save yet, but the form opened on such a part.
  const owed = useRef(
    new Map<string, { base: Seen; when: 'stale' | 'lost'; partly?: Seen; opened?: boolean }>(),
  );
  // The most that was read of each note at each checksum, part by part: neither a lookup
  // given up nor a later read that is cut off earlier takes anything back.
  const fullest = useRef(new Map<string, Map<string | null, NoteText>>());
  const lookup = useRef<AbortController | null>(null);

  // The line to replace, when the caller knew of no replacement for it.
  const [unreplaced] = useState(() =>
    request.kind === 'replace' && !request.line?.superseded_by?.length
      ? request.line?.loc.line_id
      : undefined,
  );

  const [asked] = useState({ checksum: request.checksum, raw: request.raw });

  const applyDraft = useCallback((update: (draft: Draft) => Draft) => {
    setDraftState((d) => {
      const next = withNoteChange(d, update(d));
      draftRef.current = next;
      return next;
    });
  }, []);
  const setDraft = useCallback(
    (update: (draft: Draft) => Draft) => {
      if (!saving.current) applyDraft(update);
    },
    [applyDraft],
  );

  /** Gives up the session in hand, and any being opened; `close` ends it on the server. */
  const dropSession = useCallback(
    (close: boolean) => {
      const open = session.current;
      session.current = null;
      opening.current = null;
      epoch.current += 1;
      if (open && close) void transport.close(open.id);
    },
    [transport],
  );

  /** The write session: the one in hand, the one being opened, or a new one. */
  const ensureSession = useCallback((): Promise<string> => {
    if (session.current) return Promise.resolve(session.current.id);
    if (opening.current) return opening.current;
    const mine = epoch.current;
    const opened = transport.open().then((id) => {
      if (epoch.current !== mine || finished.current) {
        // Given up while it opened: the person left, or StrictMode remounted.
        void transport.close(id);
        throw CLOSED;
      }
      session.current = { id, used: Date.now() };
      return id;
    });
    const settled = opened.finally(() => {
      if (opening.current === settled) opening.current = null;
    });
    opening.current = settled;
    return settled;
  }, [transport]);

  /** Keeps what was read of a note, and gives the most that is known of it at `checksum`. */
  const remember = useCallback((of: string, checksum: string | null, got: NoteText): NoteText => {
    const versions = fullest.current.get(of) ?? new Map<string | null, NoteText>();
    const before = versions.get(checksum);
    const most = before && !saysMore(got, before) ? before : got;
    // Other versions matter only while a comparison of the note is still to come.
    if (!owed.current.has(of)) versions.clear();
    versions.set(checksum, most);
    fullest.current.set(of, versions);
    return most;
  }, []);

  /**
   * Reads the target note in `id`: its checksum for `expected_checksum`, and, for a new
   * observation, whether it exists. Resolves to the checksum, `null` when the note does
   * not exist yet, or undefined when there was nothing to read or the answer is stale
   * (another lookup replaced it, or the vault or path changed meanwhile).
   */
  const readNote = useCallback(
    async (id: string, signal?: AbortSignal): Promise<string | null | undefined> => {
      const d = draftRef.current;
      const path = d.note.trim();
      const of = placeOf(d);
      const stale = () =>
        signal?.aborted === true ||
        draftRef.current.vault !== d.vault ||
        draftRef.current.note.trim() !== path;
      if (path === '' || d.vault === '') {
        setNote({ state: 'idle' });
        if (d.kind === 'new') applyDraft((x) => ({ ...x, noteMode: 'unknown' }));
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
        if (!found) {
          if (stale()) return undefined;
          throw new ApiError(
            0,
            'internal',
            'The server answered with something other than a note.',
          );
        }
        // What was read is kept also when the lookup is over by then.
        const keep = (soFar: NoteText) => {
          remember(of, found.checksum, soFar);
        };
        const got = await wholeText(
          read,
          (lines) =>
            stale()
              ? Promise.reject(CLOSED)
              : transport.read(
                  { vault: d.vault, note: path, verbosity: 'concise', lines },
                  id,
                  signal,
                ),
          keep,
        );
        if (stale()) return undefined;
        const whole = remember(of, found.checksum, got);
        const gone =
          whole.complete &&
          asked.raw !== undefined &&
          found.checksum !== asked.checksum &&
          !holdsLine(whole.text, asked.raw);
        seen.current = { ...whole, of, checksum: found.checksum, gone };
        const title = titleIn(whole.text);
        setNote({
          state: 'existing',
          title: title ?? noteTitle(new Map(), path),
          known: title !== undefined || whole.complete,
          gone,
        });
        applyDraft((x) => ({ ...x, noteMode: 'existing', checksum: found.checksum }));
        return found.checksum;
      } catch (error) {
        if (stale()) return undefined;
        if (error instanceof ApiError && error.code === 'not_found' && d.kind === 'new') {
          seen.current = { text: '', complete: true, of, checksum: null, gone: false };
          setNote({ state: 'create' });
          applyDraft((x) => ({ ...x, noteMode: 'create', checksum: '' }));
          return null;
        }
        const problem = describeWriteError(error, d.vault);
        setNote({ state: 'failed', problem });
        if (d.kind === 'new') applyDraft((x) => ({ ...x, noteMode: 'failed' }));
        throw error;
      }
    },
    [transport, applyDraft, asked, remember],
  );

  // Opening the composer opens its write session, which first reads the target note.
  useEffect(() => {
    let live = true;
    // StrictMode runs effects twice: the unmount cleanup below has run once by now.
    finished.current = false;
    ensureSession()
      .then((id) => readNote(id))
      .then(
        () => {
          if (!live) return;
          // The request may be older than this read: a replacement written in between is
          // shown before the person can save.
          const now = seen.current;
          // A note that changed may hold one in a part not read, or the line no more.
          const moved = now?.checksum !== asked.checksum;
          const due = now && owed.current.get(now.of);
          if (now && draftRef.current.kind !== 'new' && (!due || due.opened)) {
            // The next save tries to read the rest first.
            if (!moved || now.complete) owed.current.delete(now.of);
            else owed.current.set(now.of, { base: now, when: 'stale', partly: now, opened: true });
          }
          if (now && unreplaced) {
            const added = replacementsIn(now.text, unreplaced);
            if (added.length > 0 || now.gone || (moved && !now.complete)) {
              const removed = now.gone && asked.raw !== undefined ? [asked.raw] : [];
              setTold({
                of: now.of,
                checksum: now.checksum,
                change: { added, said: added, removed, complete: now.complete, when: 'opened' },
              });
            }
          }
          setPhase('ready');
        },
        (error: unknown) => {
          if (!live || error === CLOSED) return;
          setOpenProblem(describeWriteError(error, draftRef.current.vault) satisfies ServerProblem);
          setPhase('ready');
        },
      );
    return () => {
      live = false;
    };
  }, [attempt, ensureSession, readNote, unreplaced, asked]);

  // A composer that goes away without writing ends its session.
  useEffect(
    () => () => {
      finished.current = true;
      lookup.current?.abort();
      dropSession(true);
    },
    [dropSession],
  );

  const retry = useCallback(() => {
    dropSession(true);
    setPhase('opening');
    setOpenProblem(undefined);
    setAttempt((n) => n + 1);
  }, [dropSession]);

  const checkNote = useCallback(() => {
    lookup.current?.abort();
    const controller = new AbortController();
    lookup.current = controller;
    ensureSession()
      .then(
        (id) => readNote(id, controller.signal),
        (error: unknown) => {
          if (controller.signal.aborted || finished.current) return;
          // No session, so no read: said where a failed read is, with its way to retry.
          setNote({
            state: 'failed',
            problem: describeWriteError(error, draftRef.current.vault),
          });
          if (draftRef.current.kind === 'new') {
            applyDraft((x) => ({ ...x, noteMode: 'failed' }));
          }
        },
      )
      .catch(() => undefined);
  }, [ensureSession, readNote, applyDraft]);

  const submit = useCallback(
    async (mayWrite?: () => boolean): Promise<AppendResult | undefined> => {
      if (saving.current) return undefined;
      saving.current = true;
      // What the person confirmed: this draft, for this note, is sent or nothing is.
      const confirmed = draftRef.current;
      const of = placeOf(confirmed);
      // Asked again after every wait: the person may have cancelled meanwhile.
      const left = () => finished.current;
      // `cancel` aborts it, so a long note is not read on for nobody.
      const reading = new AbortController();
      lookup.current?.abort();
      lookup.current = reading;
      const due = owed.current.get(of);
      const base = due?.base ?? seen.current;
      setPhase('appending');
      setTold(undefined);
      let sent = false;
      // The note was read again and is not what the draft was based on.
      const compared = (): DraftChange | undefined => {
        const now = seen.current;
        if (!base || base.of !== of || now?.of !== of) return undefined;
        const change = { ...noteChange(base, now), when: due?.when ?? ('stale' as const) };
        // What they know from here on: a save after it is their answer to this. What was
        // not read they do not know: the next save tries to read it once more.
        owed.current.set(
          of,
          now.complete ? { base: now, when: 'stale' } : { base, when: change.when, partly: now },
        );
        // All of it was shown: what other versions held is settled.
        if (now.complete) fullest.current.set(of, new Map([[now.checksum, now]]));
        return change;
      };
      const tell = (problem: ServerProblem, change?: DraftChange) => {
        setTold({
          of,
          problem,
          ...(change ? { change, checksum: seen.current?.checksum ?? null } : {}),
        });
        setPhase('ready');
      };
      try {
        // A session the server may have ended is opened again, and the note read again in
        // it; a note that changed meanwhile is handled as stale_checksum.
        const idle = session.current ? Date.now() - session.current.used : Infinity;
        let id = session.current?.id;
        const partly = due?.partly;
        if (id === undefined || idle > SESSION_REFRESH_MS || partly) {
          if (id === undefined || idle > SESSION_REFRESH_MS) {
            dropSession(true);
            id = await ensureSession();
          }
          await readNote(id, reading.signal);
          if (left()) return undefined;
        }
        const now = seen.current;
        if (now?.of !== of) throw new Error('The note was not read, so nothing was sent.');
        const known = confirmed.noteMode === 'create' ? null : confirmed.checksum;
        // Told that a part cannot be read, and still no more of it can: saving is their
        // answer. Any more that could be read is compared first.
        const answered =
          partly !== undefined && now.checksum === partly.checksum && !saysMore(now, partly);
        // The form opened on a part of the note, and the rest replaces the line already.
        const shown = partly ?? base;
        const replaced =
          unreplaced !== undefined &&
          shown?.of === of &&
          replacementsIn(now.text, unreplaced).length >
            replacementsIn(shown.text, unreplaced).length;
        if (now.gone) {
          tell(GONE, compared());
          return undefined;
        }
        if (
          now.checksum !== known ||
          replaced ||
          (due && !answered && now.checksum !== due.base.checksum)
        ) {
          tell(describeWriteError(STALE, confirmed.vault), compared());
          return undefined;
        }
        if (mayWrite?.() === false) {
          setPhase('ready');
          return undefined;
        }
        const args = appendArgs(confirmed);
        sent = true;
        sending.current = true;
        setSent(true);
        const result = await transport.append(args, id);
        if (!saysWhatItWrote(result)) {
          throw new ApiError(200, 'internal', 'The server answered without saying what it wrote.');
        }
        // The server ends the session with the write.
        dropSession(false);
        finished.current = true;
        setPhase('done');
        return result;
      } catch (error) {
        // Only a write ends its session: a refused one leaves it open, and it counts
        // toward the server's limit until it is closed.
        dropSession(true);
        // Whatever comes next is not the write: it can be cancelled again.
        sending.current = false;
        setSent(false);
        if (left()) return undefined;
        let problem = describeWriteError(error, confirmed.vault);
        let change: DraftChange | undefined;
        let when = due?.when ?? 'stale';
        if (sent && !surelyRefused(error)) {
          // Neither the answer nor the line is known: a next try reads the note first.
          when = 'lost';
          problem = {
            ...problem,
            summary:
              'No clear answer came back, so it is not known whether the line was written. Your draft is kept: when you try again, the note is read first.',
          };
        }
        // Somebody made the note first: the server refuses the title of a note that exists.
        const made =
          error instanceof ApiError &&
          error.code === 'invalid_argument' &&
          error.field === 'title' &&
          confirmed.noteMode === 'create';
        if (made || (error instanceof ApiError && error.code === 'stale_checksum')) {
          // Reload the note and keep the draft (spec 8.4).
          try {
            const id = await ensureSession();
            const checksum = await readNote(id, reading.signal);
            if (left()) return undefined;
            if (!made) change = compared();
            else if (typeof checksum === 'string') {
              problem = describeWriteError(STALE, confirmed.vault);
              change = compared();
            }
          } catch (reload) {
            dropSession(true);
            if (left()) return undefined;
            problem = {
              ...problem,
              summary:
                'The note changed since it was read, and reading it again failed. Your draft is kept: append again to try once more.',
              message: reload instanceof Error ? reload.message : String(reload),
              code: reload instanceof ApiError ? reload.code : 'internal',
            };
          }
        }
        // Not compared yet: still to be, whichever read of the note comes next.
        if (!change && base?.of === of) owed.current.set(of, { base, when });
        tell(problem, change);
        return undefined;
      } finally {
        saving.current = false;
        sending.current = false;
        setSent(false);
      }
    },
    [dropSession, ensureSession, readNote, transport, unreplaced],
  );

  const cancel = useCallback(() => {
    if (sending.current) return false;
    finished.current = true;
    lookup.current?.abort();
    dropSession(true);
    return true;
  }, [dropSession]);

  // Said of the note the draft goes to now; of another one, once the person is back at it.
  const here = told?.of === placeOf(draft) ? told : undefined;
  const later =
    here?.checksum !== undefined &&
    draft.noteMode === 'existing' &&
    here.checksum !== draft.checksum;
  return {
    draft,
    setDraft,
    phase,
    note,
    openProblem,
    writeProblem: here?.problem,
    change: later ? undefined : here?.change,
    sent,
    retry,
    checkNote,
    submit,
    cancel,
  };
}
