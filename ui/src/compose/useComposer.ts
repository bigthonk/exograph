// The life of one composer (design spec 8.4): its write session, the read of its target
// note inside that session, and its one `note_append`, with the error rules of 8.4.
// The form is Composer.tsx; this hook holds what talks to the server.
//
// One rule keeps a line from being written twice, or over something the person has not
// seen: a save goes out only against a note read whole, in the session that writes, at
// the checksum it is sent with. Until then there is nothing to save to. What that text
// holds beyond the one the person last answered for is shown before they can save.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import type { AppendResult, Lines, NoteLoc, ObsLine, ReadResult } from '../api/generated';
import { useSession, useReadySession } from '../app/session-context';
import { canRestore, destinationVisible, draftOwner } from './access';
import { CONFIG_UNREADABLE } from '../components/states';
import { noteTitle, type ComposeRequest } from '../provenance';
import { appendArgs, initialDraft, withNoteChange, type Draft, type DraftField } from './draft';
import {
  holdsLine,
  linesSaying,
  noteChange,
  replacementsIn,
  titleIn,
  without,
  type NoteChange,
} from './note-change';
import { useWriteTransport } from './transport';
import type { LostSave } from './recovery';
import { decisionUpdate, type DecisionRevision, type DecisionUpdate } from './decision-revision';

/** A session idle this long is opened again before a write: the server ends it at five minutes. */
export const SESSION_REFRESH_MS = 4 * 60 * 1000;

export type Phase = 'opening' | 'ready' | 'appending' | 'done';

/** What the server said about the last write or read, in the words the composer shows. */
export interface ServerProblem {
  /** The sentence the error summary leads with. */
  summary: string;
  /** The server's own message, and its code when it is the server's. */
  message: string;
  code?: string | undefined;
  /** The field the server named, when it named one. */
  field?: DraftField;
}

/** What the person has to compare with their draft before it is saved, and why. */
export interface DraftChange extends NoteChange {
  /** Lines that are no news, but that the draft would repeat or compete with. */
  there: string[];
  /**
   * `opened`: the note as first read already holds a replacement of the line, or these
   * words; `stale`: it changed since the person last answered for it; `lost`: it changed
   * since a save that got no answer. `returned`: it changed during a comparison.
   */
  when: 'opened' | 'stale' | 'lost' | 'returned';
}

/** Where the target note stands. Only `existing` and `create` can be saved to. */
export type NoteState =
  | { state: 'idle' }
  /** Being read: so far `read` lines of `of`, once a first part of a long note came. */
  | { state: 'checking'; read?: number; of?: number }
  /** Read whole. */
  | {
      state: 'existing';
      title: string;
      /** The line the draft is about is not in the note any more, as the request had it. */
      gone: boolean;
      change?: DraftChange | undefined;
    }
  | { state: 'create'; change?: DraftChange | undefined }
  /** It could not be read, or not whole. */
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
      if (error.configProblem !== undefined) {
        return {
          ...base,
          summary: `${configText(error.configProblem)} Your draft is kept: append again once the file is corrected.`,
        };
      }
      return error.status === 503
        ? { ...base, summary: 'The server is busy. Your draft is kept: append again.' }
        : { ...base, summary: 'The write did not go through. Your draft is kept.' };
  }
}

/** That the server cannot read its config, and where the reason is when it is not said. */
function configText(reason: string): string {
  return reason === ''
    ? `${CONFIG_UNREADABLE}, and the reason is in the server’s log.`
    : `${CONFIG_UNREADABLE}.`;
}

class DestinationError extends Error {}

/** Why nothing can be saved: the destination or its contents could not be verified. */
function describeReadError(error: unknown, vault: string): ServerProblem {
  if (error instanceof DestinationError)
    return {
      summary: 'Could not verify the destination. Your draft is kept.',
      message: error.message,
    };
  const { summary, message, code } = describeWriteError(error, vault);
  if (code === 'not_found') return { summary, message, code };
  const why =
    code === 'network'
      ? 'The server could not be reached.'
      : error instanceof ApiError && error.configProblem !== undefined
        ? configText(error.configProblem)
        : error instanceof ApiError && error.status === 503
          ? 'The server is busy.'
          : 'The note could not be read whole.';
  return {
    summary: `${why} Nothing can be saved until the whole note was read. Your draft is kept.`,
    message,
    code,
  };
}

/** Said beside a save that waits for the note; undefined when it does not. */
export function readingText(note: NoteState): string | undefined {
  if (note.state !== 'checking') return undefined;
  return note.of === undefined
    ? 'Reading the whole note first…'
    : `Reading the whole note first: ${String(note.read)} of ${String(note.of)} lines…`;
}

interface Session {
  id: string;
  /** When the last request it carried was sent, by `Date.now()`: the server counts from later. */
  used: number;
}

/** How often a note that changes while it is read is read from its start again. */
const MAX_READS = 4;

export interface WholeNote {
  vault: string;
  /** Its path, as the server has it. */
  note: string;
  checksum: string;
  text: string;
  /** Only present when every part supplied uncut observation details. */
  observations?: ObsLine[];
}

function details(read: ReadResult): ObsLine[] | undefined {
  const { loc, lines } = read;
  if (
    read.cut ||
    loc.cut ||
    !('note' in loc) ||
    !Array.isArray(lines) ||
    (read.vaults && !read.vaults.includes(loc.vault))
  )
    return undefined;
  return lines.every(
    ({ loc: at, cut }) =>
      !cut &&
      !at.cut &&
      at.vault === loc.vault &&
      at.note === loc.note &&
      at.checksum === loc.checksum &&
      at.lines &&
      at.lines[0] === at.lines[1] &&
      (!loc.lines || (at.lines[0] >= loc.lines[0] && at.lines[0] <= loc.lines[1])),
  )
    ? lines
    : undefined;
}

const ENDED = 'The session ended before the note was read.';
const CUT = 'The server left out a part of the note, or did not say where it goes on.';

/** Keep the server's next range, shrinking the page size when the byte cap
 * cut details. Never join a shortened page to an uncut one. A destination
 * comparison can still use complete text if even one record is too large. */
export function detailedPages(
  read: (page: {
    lines?: Lines;
    verbosity: 'detailed' | 'concise';
    max_lines?: number;
  }) => Promise<ReadResult>,
  textFallback = false,
) {
  return async (lines?: Lines) => {
    const range = lines ? { lines } : {};
    // Start each new span at the usual size. A single very long row
    // shouldn't force a request per line for the rest of the note.
    for (const limit of [undefined, 100, 25, 6, 1]) {
      const page = await read({
        ...range,
        verbosity: 'detailed',
        ...(limit ? { max_lines: limit } : {}),
      });
      if (
        !page.cut &&
        !page.loc.cut &&
        !page.lines?.some((line) => line.cut || line.loc.cut || (line.author.cut && limit !== 1))
      )
        return page;
    }
    if (!textFallback) throw new Error(CUT);
    const text = await read({ ...range, verbosity: 'concise' });
    if (text.cut || text.loc.cut) throw new Error(CUT);
    return text;
  };
}

/** The place and the text of one part, when the answer has both; else it is no part at all. */
function partOf(read: ReadResult): { loc: NoteLoc; text: string } {
  const { loc, text, truncated, next }: { [K in keyof ReadResult]?: unknown } = read;
  const at = loc as { vault?: unknown; note?: unknown; checksum?: unknown } | null | undefined;
  if (
    typeof at?.vault !== 'string' ||
    typeof at.note !== 'string' ||
    typeof at.checksum !== 'string' ||
    typeof text !== 'string' ||
    typeof truncated !== 'boolean'
  ) {
    throw new ApiError(0, 'internal', 'The server answered with something other than a note.');
  }
  // What goes on says where, and what ends does not.
  if (truncated !== Boolean(next)) throw new ApiError(0, 'internal', CUT);
  return { loc: loc as NoteLoc, text };
}

/** Whether a text holds as many lines as its span: only a note's last may lack its end. */
function spans(text: string, [from, to]: Lines, last: boolean): boolean {
  if (!Number.isInteger(from) || !Number.isInteger(to) || from < 1 || to < from) return false;
  const whole = text.endsWith('\n');
  return (
    text !== '' && (whole || last) && text.split('\n').length - (whole ? 1 : 0) === to - from + 1
  );
}

/**
 * All of a note, at one checksum: every part `next` leads to (400 lines each), each where
 * the one before it ends. A note that changes on the way is read from its start again.
 * Rejects when a part cannot be read or is not the one asked for, so that no one takes a
 * part for the whole. `onPart` gets the lines read, and how many there are, after every
 * part but the last.
 */
export async function wholeNote(
  readPart: (lines?: Lines) => Promise<ReadResult>,
  onPart?: (read: number, of: number) => void,
): Promise<WholeNote> {
  /** The note; undefined when it changed between two parts. */
  const read = async (): Promise<WholeNote | undefined> => {
    let last = await readPart();
    const first = partOf(last);
    const { vault, note, checksum } = first.loc;
    let observations = details(last)?.slice();
    let text = first.text;
    // A note read in one go is named without lines; a part always with them.
    let span: Lines | undefined = first.loc.lines;
    if (last.truncated ? span?.[0] !== 1 || !spans(text, span, false) : span) {
      throw new ApiError(0, 'internal', CUT);
    }
    while (last.truncated) {
      const next = last.next;
      if (!next || !span || next[0] !== span[1] + 1 || next[1] < next[0]) {
        throw new ApiError(0, 'internal', CUT);
      }
      onPart?.(span[1], next[1]);
      try {
        last = await readPart(next);
      } catch (error) {
        // Removed, or shorter by now.
        if (
          error instanceof ApiError &&
          (error.code === 'not_found' || error.code === 'invalid_argument')
        ) {
          return undefined;
        }
        throw error;
      }
      const part = partOf(last);
      if (part.loc.checksum !== checksum) return undefined;
      span = part.loc.lines;
      if (
        part.loc.vault !== vault ||
        part.loc.note !== note ||
        span?.[0] !== next[0] ||
        !spans(part.text, span, !last.truncated) ||
        (last.truncated ? last.next?.[1] !== next[1] : span[1] !== next[1])
      ) {
        throw new ApiError(0, 'internal', CUT);
      }
      text += part.text;
      if (observations) {
        const more = details(last);
        if (more) observations.push(...more);
        else observations = undefined;
      }
    }
    return { vault, note, checksum, text, ...(observations ? { observations } : {}) };
  };
  for (let reads = 0; reads < MAX_READS; reads += 1) {
    const whole = await read();
    if (whole) return whole;
  }
  throw new ApiError(0, 'internal', 'The note keeps changing while it is read.');
}

/** The target note as last read whole: what a save is sent against. */
interface Seen {
  revision?: WholeNote;
  /** The vault and path the draft names it by. */
  at: string;
  /** Its own vault and path, whatever the draft names it by. */
  of: string;
  /** The write session it was read in. */
  session: string;
  /** Null, with an empty text, when there is no such note yet. */
  checksum: string | null;
  text: string;
  /** The line the draft is about is not in it any more, as far as anyone can tell. */
  gone: boolean;
  /** What is on the screen of it, to compare with the draft. */
  change?: DraftChange | undefined;
}

/** The note before a comparison or a save. */
interface Answered {
  checksum: string | null;
  text: string;
  /** What became of that save, for as long as nothing else is known. */
  when: 'stale' | 'lost' | 'returned';
}

const place = (vault: string, note: string) => JSON.stringify([vault, note]);
const placeOf = (draft: Draft) => place(draft.vault, draft.note.trim());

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

const CHANGED = { message: 'The note changed since it was read.', code: 'stale_checksum' } as const;

/** What the note, now that it was read again, says about the save before. */
const AFTER = {
  returned: {
    summary: 'The destination changed while you compared decisions. Review the changes below.',
    message: 'Keep this destination or choose another. Nothing has been written.',
  },
  stale: describeWriteError(new ApiError(409, CHANGED.code, CHANGED.message), ''),
  lost: {
    ...CHANGED,
    summary:
      'Your earlier try got no answer, and the note has changed since. Nothing more was sent. Your draft is kept: compare before you send it again.',
  },
  gone: {
    ...CHANGED,
    summary:
      'The line is not in its note any more, so nothing more is sent. Your draft is kept: find the line again.',
  },
  same: 'No clear answer came to your last try. The note was read again and is as it was before it. Your draft is kept. The request could still be in flight.',
};

export interface Composer {
  lostSave: LostSave | undefined;
  draft: Draft;
  /** Changes the draft; while a save runs it does nothing, so what was confirmed is sent. */
  setDraft: (update: (draft: Draft) => Draft) => void;
  phase: Phase;
  note: NoteState;
  /** A failure to open the session or read the note: the composer cannot write until retried. */
  openProblem: ServerProblem | undefined;
  /** The last save of this note that did not go through. */
  writeProblem: ServerProblem | undefined;
  /** What to compare with the draft before it is saved: the next save answers it. */
  change: DraftChange | undefined;
  /** The line is on its way to the server: it can no longer be cancelled. */
  sent: boolean;
  /** Opens the session and reads the note again, after `openProblem`. */
  retry: () => void;
  /** Looks the note of a new observation up again, after its vault or path changed. */
  checkNote: () => void;
  /** Reading a possible duplicate suspends submission until the destination is checked again. */
  decision: {
    comparing: boolean;
    selected: boolean;
    open: (selected?: DecisionRevision) => void;
    update: DecisionUpdate | undefined;
    accept: () => void;
    back: () => void;
    blocked: string | undefined;
    confirm: (() => void) | undefined;
  };
  /**
   * Sends the draft; resolves to the answer, or undefined when nothing was written, or
   * it is not known. Does nothing until the note was read whole (`note`). `mayWrite` is
   * asked last, right before the line goes out.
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
  const { api, retry: refreshSession, signOut } = useSession();
  const current = useReadySession();
  const owner = draftOwner(current);
  const [comparing, setComparing] = useState(false);
  const [reviewed, setReviewed] = useState<DecisionRevision>();
  const [update, setUpdate] = useState<DecisionUpdate>();
  const checking = useRef<AbortController | null>(null);
  const access = JSON.stringify([owner, current.cut, current.vaults]);
  useLayoutEffect(() => () => checking.current?.abort(), [access, reviewed]);
  // Once a comparison has opened, even a retry must check access. Remember
  // what the typed path actually resolved to, so a missing note or a new
  // title match cannot silently turn it into a different destination.
  const [compared, setCompared] = useState(false);
  const destinations = useRef(new Map<string, Pick<Seen, 'of' | 'checksum'>>());
  const [draft, setDraftState] = useState<Draft>(() => start(initialDraft(request)));
  const [phase, setPhase] = useState<Phase>('opening');
  const [stand, setStand] = useState<{ at: string; note: NoteState }>({
    at: '',
    note: { state: 'idle' },
  });
  const [openProblem, setOpenProblem] = useState<ServerProblem>();
  const [told, setTold] = useState<{ at: string; problem: ServerProblem }>();
  const [sent, setSent] = useState(false);
  const [lostSave, setLostSave] = useState<LostSave>();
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
  // The target note read whole: null while it is read, and when it could not be.
  const seen = useRef<Seen | null>(null);
  // The baseline for a later read after a save or a comparison.
  const answered = useRef(new Map<string, Answered>());
  // The words (and category) of drafts that were shown to be in a note already, by note.
  const repeated = useRef(new Map<string, Set<string>>());
  const lookup = useRef<AbortController | null>(null);

  const [asked] = useState({
    checksum: request.checksum,
    raw: request.raw,
    replacing: request.kind === 'replace' ? request.line?.loc.line_id : undefined,
  });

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
    if (session.current) {
      if (Date.now() - session.current.used <= SESSION_REFRESH_MS) {
        return Promise.resolve(session.current.id);
      }
      // The server may have ended it, and answers then as if there were no such note.
      dropSession(true);
    }
    if (opening.current) return opening.current;
    const mine = epoch.current;
    const sentAt = Date.now();
    const opened = transport.open().then((id) => {
      if (epoch.current !== mine || finished.current) {
        // Given up while it opened: the person left, or StrictMode remounted.
        void transport.close(id);
        throw CLOSED;
      }
      session.current = { id, used: sentAt };
      return id;
    });
    const settled = opened.finally(() => {
      if (opening.current === settled) opening.current = null;
    });
    opening.current = settled;
    return settled;
  }, [dropSession, transport]);

  /** What the person has to compare before they save to a note as it was just read. */
  const compare = useCallback(
    (now: Seen): DraftChange | undefined => {
      const base = answered.current.get(now.of);
      if (base) {
        return base.checksum === now.checksum
          ? undefined
          : { ...noteChange(base.text, now.text), there: [], when: base.when };
      }
      if (asked.replacing === undefined) return undefined;
      // Every replacement there is, also when the request knew of one: there may be more.
      const there = replacementsIn(now.text, asked.replacing);
      const removed = now.gone && asked.raw !== undefined ? [asked.raw] : [];
      return there.length + removed.length > 0
        ? { added: [], removed, said: [], there, when: 'opened' }
        : undefined;
    },
    [asked],
  );

  /**
   * Reads the target note in the session `open`, to its end, and takes it as what a save is
   * sent against. If that session may have ended on the way, a new one is asked. Undefined
   * when there was nothing to read or the answer is stale: another lookup replaced it, the
   * vault or path changed meanwhile, or the composer is over.
   */
  const readNote = useCallback(
    async (open: string, signal: AbortSignal): Promise<Seen | undefined> => {
      const d = draftRef.current;
      const path = d.note.trim();
      const at = placeOf(d);
      const stale = () => signal.aborted || finished.current || placeOf(draftRef.current) !== at;
      if (stale()) return undefined;
      seen.current = null;
      const tell = (note: NoteState) => {
        setStand({ at, note });
      };
      if (path === '' || d.vault === '') {
        tell({ state: 'idle' });
        if (d.kind === 'new') applyDraft((x) => ({ ...x, noteMode: 'unknown' }));
        return undefined;
      }
      tell({ state: 'checking' });
      let id = open;
      const readPart = detailedPages(async (page) => {
        if (stale()) throw CLOSED;
        const sentAt = Date.now();
        const part = await transport.read({ vault: d.vault, note: path, ...page }, id, signal);
        if (compared && (part.loc.cut || !('note' in part.loc) || !part.loc.checksum)) {
          throw new Error(CUT);
        }
        if (session.current?.id === id) session.current.used = sentAt;
        return part;
      }, true);
      const readWhole = () =>
        wholeNote(readPart, (lines, of) => {
          if (!stale()) tell({ state: 'checking', read: lines, of });
        });
      /** A session that ended answers like a note that is not there: only one in time can say so. */
      const ended = (error: unknown) =>
        error instanceof ApiError &&
        error.code === 'not_found' &&
        session.current?.id === id &&
        Date.now() - session.current.used > SESSION_REFRESH_MS;
      let read: WholeNote | { vault: string; note: string; text: string; checksum: null };
      try {
        if (compared) {
          const fresh = await api.session({ signal }).catch(() => {
            throw new DestinationError('Could not verify access to the destination. Try again.');
          });
          if (stale()) return undefined;
          if (
            fresh.cut ||
            fresh.caller.cut ||
            fresh.vaults.cut ||
            !Array.isArray(fresh.vaults.read) ||
            !Array.isArray(fresh.vaults.write)
          ) {
            throw new DestinationError('The server did not confirm access to the destination.');
          }
          if (draftOwner(fresh) !== owner) {
            refreshSession();
            throw new DestinationError('The signed-in person changed. Reopen the form.');
          }
          if (!destinationVisible(fresh, d.vault)) {
            throw new DestinationError(
              'You need read and write access to this destination. Check your access and try again.',
            );
          }
        }
        read = await readWhole().catch(async (error: unknown) => {
          if (stale() || !ended(error)) throw error;
          id = await ensureSession();
          return readWhole().catch((again: unknown) => {
            // Still not known whether there is a note: no answer, and not a missing one.
            throw ended(again) ? new ApiError(0, 'internal', ENDED) : again;
          });
        });
        if (
          (compared || destinations.current.has(at)) &&
          (read.vault !== d.vault ||
            place(read.vault, read.note) !== (destinations.current.get(at)?.of ?? at))
        ) {
          throw new DestinationError(
            'The destination now points to another note. Check the path and try again.',
          );
        }
      } catch (error) {
        if (stale()) return undefined;
        const previous = destinations.current.get(at);
        const knownNote = previous !== undefined && previous.checksum !== null;
        if (
          knownNote ||
          !(error instanceof ApiError && error.code === 'not_found' && d.kind === 'new')
        ) {
          tell({ state: 'failed', problem: describeReadError(error, d.vault) });
          if (d.kind === 'new') applyDraft((x) => ({ ...x, noteMode: 'failed' }));
          throw error;
        }
        read = { vault: d.vault, note: path, checksum: null, text: '' };
      }
      if (stale()) return undefined;
      const { checksum, text } = read;
      const of = place(read.vault, read.note);
      // In a text that is not the one it was opened from, the line has to turn up. One
      // whose words are not known cannot.
      const gone =
        d.kind !== 'new' &&
        checksum !== asked.checksum &&
        (asked.raw === undefined || !holdsLine(text, asked.raw));
      const now: Seen = { at, of, session: id, checksum, text, gone };
      if (read.checksum !== null) now.revision = read;
      const change = compare(now);
      now.change = change;
      seen.current = now;
      setOpenProblem(undefined);
      const when = answered.current.get(of)?.when;
      if (when) {
        // What is known of the save before this read, now that the note was read.
        setTold((before) => {
          const problem: ServerProblem | undefined = gone
            ? AFTER.gone
            : change
              ? AFTER[when]
              : undefined;
          if (problem) return { at, problem };
          if (when !== 'lost') return before;
          const { message, code } = before?.at === at ? before.problem : CHANGED;
          return { at, problem: { summary: AFTER.same, message, code } };
        });
      }
      if (checksum === null) {
        tell({ state: 'create', change });
        applyDraft((x) => ({ ...x, noteMode: 'create', checksum: '' }));
      } else {
        tell({
          state: 'existing',
          title: titleIn(text) ?? noteTitle(new Map(), path),
          gone,
          change,
        });
        applyDraft((x) => ({ ...x, noteMode: 'existing', checksum }));
      }
      return now;
    },
    [transport, applyDraft, asked, compare, ensureSession, api, owner, refreshSession, compared],
  );

  // Opening the composer opens its write session, which first reads the target note. So
  // does every further attempt: after a failure, and after a save that needs a new look.
  useEffect(() => {
    let live = true;
    // StrictMode runs effects twice: the unmount cleanup below has run once by now.
    finished.current = false;
    const controller = new AbortController();
    lookup.current = controller;
    ensureSession()
      .then((id) => readNote(id, controller.signal))
      .then(
        () => {
          if (live) setPhase('ready');
        },
        (error: unknown) => {
          if (!live || error === CLOSED) return;
          // Another lookup took over: it says for itself how it went.
          if (!controller.signal.aborted) {
            // Another try opens a session of its own.
            dropSession(true);
            setOpenProblem(describeReadError(error, draftRef.current.vault));
          }
          setPhase('ready');
        },
      );
    return () => {
      live = false;
      controller.abort();
    };
  }, [attempt, dropSession, ensureSession, readNote]);

  // A composer that goes away without writing ends its session.
  useEffect(
    () => () => {
      finished.current = true;
      lookup.current?.abort();
      dropSession(true);
    },
    [dropSession],
  );

  /** Forgets what was read of the note, for a read that is about to start. */
  const readAfresh = useCallback(() => {
    lookup.current?.abort();
    seen.current = null;
    const { vault, note } = draftRef.current;
    const state = vault === '' || note.trim() === '' ? 'idle' : 'checking';
    setStand({ at: placeOf(draftRef.current), note: { state } });
    setOpenProblem(undefined);
  }, []);

  const retry = useCallback(() => {
    readAfresh();
    dropSession(true);
    setPhase('opening');
    setAttempt((n) => n + 1);
  }, [readAfresh, dropSession]);

  const checkNote = useCallback(() => {
    readAfresh();
    const controller = new AbortController();
    lookup.current = controller;
    ensureSession()
      .then(
        (id) => readNote(id, controller.signal),
        (error: unknown) => {
          if (controller.signal.aborted || finished.current) return;
          // No session, so no read: said where a failed read is, with its way to retry.
          const { vault, kind } = draftRef.current;
          setStand({
            at: placeOf(draftRef.current),
            note: { state: 'failed', problem: describeReadError(error, vault) },
          });
          if (kind === 'new') applyDraft((x) => ({ ...x, noteMode: 'failed' }));
        },
      )
      .catch(() => undefined);
  }, [readAfresh, ensureSession, readNote, applyDraft]);

  const openDecision = (selected?: DecisionRevision) => {
    if (saving.current) return;
    setReviewed(selected);
    setUpdate(undefined);
    const before = seen.current;
    if (before && before.at === placeOf(draftRef.current)) {
      destinations.current.set(before.at, { of: before.of, checksum: before.checksum });
      if (!before.change && answered.current.get(before.of)?.when !== 'lost') {
        answered.current.set(before.of, {
          checksum: before.checksum,
          text: before.text,
          when: 'returned',
        });
      }
    }
    // Retire this read immediately, even for a submit callback kept by a previous render.
    seen.current = null;
    setComparing(true);
  };
  const back = useCallback(() => {
    setComparing(false);
    setCompared(true);
    retry();
  }, [retry, setComparing, setCompared]);

  const at = placeOf(draft);
  const lostHere =
    lostSave &&
    lostSave.owner === owner &&
    place(lostSave.args.vault ?? '', lostSave.args.note) === at
      ? lostSave
      : undefined;
  const accessLost = (compared || !!lostHere) && !destinationVisible(current, draft.vault);
  const hidden = reviewed && (accessLost || !current.vaults.read.includes(reviewed.loc.vault));
  const accept = () => {
    if (!update || hidden) return;
    setReviewed(update.current);
    setUpdate(undefined);
  };
  const submit = useCallback(
    async (mayWrite?: () => boolean): Promise<AppendResult | undefined> => {
      // What the person confirmed: this draft, for this note as they saw it, is sent or
      // nothing is.
      const confirmed = draftRef.current;
      const shown = seen.current;
      if (comparing || accessLost || hidden || update || shown?.change?.when === 'returned')
        return undefined;
      if (
        finished.current ||
        saving.current ||
        !shown ||
        shown.at !== placeOf(confirmed) ||
        shown.gone
      ) {
        return undefined;
      }
      const { at, of } = shown;
      const tell = (problem: ServerProblem) => {
        setTold({ at, problem });
      };
      const before = answered.current.get(of);
      // Pressing Save answers for the note as it is on the screen.
      answered.current.set(of, {
        checksum: shown.checksum,
        text: shown.text,
        when: before?.when === 'lost' && before.checksum === shown.checksum ? 'lost' : 'stale',
      });
      // Words the note holds already are said once for each draft that repeats them:
      // it may be the line of a save whose answer was lost, here or in an earlier form.
      const again = linesSaying(shown.text, confirmed.category, confirmed.text);
      const words = JSON.stringify([confirmed.category, confirmed.text]);
      const said = repeated.current.get(of) ?? new Set<string>();
      const { said: news = [], there = [] } = shown.change ?? {};
      const unseen = said.has(words) ? [] : without(again, [...news, ...there]);
      if (again.length > 0) repeated.current.set(of, said.add(words));
      if (unseen.length > 0) {
        const change: DraftChange = shown.change
          ? { ...shown.change, there: [...there, ...unseen] }
          : { added: [], removed: [], said: [], there: unseen, when: 'opened' };
        seen.current = { ...shown, change };
        setStand((s) => (s.note.state === 'existing' ? { ...s, note: { ...s.note, change } } : s));
        tell({
          summary: 'The note holds these words already, so nothing was sent yet.',
          message: 'Your draft is kept: compare, then send it again if you still want to.',
        });
        return undefined;
      }
      saving.current = true;
      // Cover the entire wait, including refreshing an expired write session.
      const controller =
        reviewed || (current.rootId && !api.isBound) ? new AbortController() : null;
      checking.current = controller;
      // Asked again after every wait: the person may have cancelled meanwhile.
      const left = () => finished.current || controller?.signal.aborted;
      let sent: LostSave | 'create' | undefined;
      setPhase('appending');
      setTold(undefined);
      try {
        let now = shown;
        const open = session.current;
        if (open?.id !== shown.session || Date.now() - open.used > SESSION_REFRESH_MS) {
          // That session is over, or the server may have ended it: the note is read again
          // in the one that writes. `cancel` aborts it.
          const reading = new AbortController();
          lookup.current?.abort();
          lookup.current = reading;
          dropSession(true);
          const read = await readNote(await ensureSession(), reading.signal);
          if (left()) return undefined;
          if (!read) throw new Error('The note was not read, so nothing was sent.');
          now = read;
        }
        if (now.gone || now.checksum !== shown.checksum) return undefined;
        if (reviewed && controller) {
          const { signal } = controller;
          const stale = () => left() || seen.current !== now;
          try {
            const fresh = await api.session({ signal });
            if (stale()) return undefined;
            if (!fresh.cut && !fresh.caller.cut && draftOwner(fresh) !== owner) {
              refreshSession();
              return undefined;
            }
            if (
              !Array.isArray(fresh.vaults.read) ||
              !Array.isArray(fresh.vaults.write) ||
              !destinationVisible(fresh, confirmed.vault) ||
              !fresh.vaults.read.includes(reviewed.loc.vault)
            ) {
              throw new Error('Access changed');
            }
            const changed = await decisionUpdate(api, reviewed, signal);
            if (stale()) return undefined;
            if (changed) {
              setUpdate(changed);
              return undefined;
            }
          } catch {
            if (!stale())
              tell({
                summary: 'Could not verify the compared decision. Your draft is kept.',
                message: 'Check your access and try again, or open another related decision.',
              });
            return undefined;
          }
        }
        if (current.rootId && !api.isBound && controller) {
          let fresh;
          try {
            fresh = await api.session({ signal: controller.signal });
          } catch (error) {
            if (!left()) tell(describeWriteError(error, confirmed.vault));
            return undefined;
          }
          if (left() || seen.current !== now) return undefined;
          if (!canRestore(fresh, { rootId: current.rootId, owner, vault: confirmed.vault })) {
            const changedRoot = Boolean(fresh.rootId && fresh.rootId !== current.rootId);
            const changedCaller = !fresh.cut && !fresh.caller.cut && draftOwner(fresh) !== owner;
            if (changedRoot || changedCaller) signOut();
            else refreshSession();
            return undefined;
          }
        }
        if (mayWrite?.() === false) return undefined;
        setTold(undefined);
        // What the person saw, now answered for, is no news any more.
        seen.current = { ...now, change: undefined };
        setStand((s) =>
          'change' in s.note ? { ...s, note: { ...s.note, change: undefined } } : s,
        );
        const args = appendArgs({
          ...confirmed,
          noteMode: now.checksum === null ? 'create' : 'existing',
          checksum: now.checksum ?? '',
        });
        sent = now.revision
          ? { before: now.revision, args, owner, version: current.server.version }
          : 'create';
        setLostSave(undefined);
        sending.current = true;
        setSent(true);
        const result = await transport.append(args, now.session, mayWrite);
        if (!saysWhatItWrote(result) || place(result.vault, result.note) !== now.of) {
          throw new ApiError(200, 'internal', 'The server did not say that it wrote this line.');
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
        if (left() || (mayWrite?.() === false && surelyRefused(error))) return undefined;
        if (!sent) {
          setOpenProblem(describeReadError(error, confirmed.vault));
          return undefined;
        }
        const problem = describeWriteError(error, confirmed.vault);
        const lost = !surelyRefused(error);
        // Somebody made the note first: the server refuses the title of a note that exists.
        const made =
          error instanceof ApiError &&
          error.code === 'invalid_argument' &&
          error.field === 'title' &&
          shown.checksum === null;
        if (lost) {
          if (sent !== 'create') {
            setLostSave(sent);
            destinations.current.set(at, { of, checksum: shown.checksum });
          }
          // Neither the answer nor the line is known: the note itself has to say.
          answered.current.set(of, { checksum: shown.checksum, text: shown.text, when: 'lost' });
          tell({
            ...problem,
            summary:
              'No clear answer came back, so it is not known whether the line was written. Your draft is kept. Nothing more is sent until the note was read again.',
          });
        } else if (made || problem.code === 'stale_checksum') {
          tell({
            ...CHANGED,
            summary:
              'The note changed since it was read, so nothing was written. Your draft is kept.',
          });
        } else {
          tell(problem);
          return undefined;
        }
        retry();
        return undefined;
      } finally {
        checking.current = null;
        saving.current = false;
        sending.current = false;
        setSent(false);
        setPhase((p) => (p === 'appending' ? 'ready' : p));
      }
    },
    [
      dropSession,
      ensureSession,
      readNote,
      retry,
      transport,
      comparing,
      accessLost,
      hidden,
      update,
      reviewed,
      setUpdate,
      api,
      owner,
      current.rootId,
      current.server.version,
      refreshSession,
      signOut,
    ],
  );

  const cancel = useCallback(() => {
    if (sending.current) return false;
    finished.current = true;
    checking.current?.abort();
    lookup.current?.abort();
    dropSession(true);
    return true;
  }, [dropSession]);

  // What was read or refused is said of the note the draft goes to now, and of no other.
  const elsewhere: NoteState = {
    state: draft.note.trim() === '' || draft.vault === '' ? 'idle' : 'checking',
  };
  const note = stand.at === at ? stand.note : elsewhere;
  const change = !accessLost && 'change' in note ? note.change : undefined;
  const confirm =
    change?.when === 'returned'
      ? () => {
          const now = seen.current;
          if (!now || now.change !== change) return;
          answered.current.set(now.of, {
            checksum: now.checksum,
            text: now.text,
            when: 'returned',
          });
          seen.current = { ...now, change: undefined };
          setTold(undefined);
          setStand((s) =>
            'change' in s.note ? { ...s, note: { ...s.note, change: undefined } } : s,
          );
        }
      : undefined;
  const blocked = comparing
    ? 'Return to the draft before saving.'
    : accessLost
      ? 'Read and write access to the destination is required.'
      : hidden
        ? 'Read access to the compared decision is required.'
        : update
          ? 'Review the updated comparison before saving.'
          : change?.when === 'returned'
            ? 'Review what changed before saving.'
            : undefined;
  return {
    lostSave: phase === 'ready' ? lostHere : undefined,
    decision: {
      comparing,
      selected: !!reviewed,
      open: openDecision,
      back,
      blocked,
      confirm,
      update: hidden ? undefined : update,
      accept,
    },
    draft,
    setDraft,
    phase,
    note,
    openProblem,
    writeProblem: told?.at === at ? told.problem : undefined,
    change,
    sent,
    retry,
    checkNote,
    submit,
    cancel,
  };
}
