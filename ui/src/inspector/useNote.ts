// One note for the inspector: `read` at `detailed`, and, when the answer is truncated,
// the next span from `next`, until the note is complete or the person stops (design
// spec 8.3). A reload re-reads from the start and keeps showing the note it had until
// the new one is complete, so waiting for the index after a write does not flicker. A
// refresh, for a memory that changed under the open page, does the same but reads no
// further than the person had the note read, and keeps the note shown if it fails.

import { useCallback, useEffect, useRef, useState } from 'react';

import type { ApiError } from '../api/client';
import type { Lines, ReadArgs, ReadResult } from '../api/generated';
import { useApi } from '../app/session-context';
import { quietFailure } from '../live/changes';

/**
 * The note to read. `read` takes no `as_of` for a note: the inspector reads it whole
 * and shows the lines valid on a past date itself (spec 8.1, valid time).
 */
export interface NoteTarget {
  note: string;
  vault: string | undefined;
}

export interface NoteQuery {
  /** The spans read so far, in order; while a reload runs, the spans of the last full read. */
  reads: ReadResult[];
  error: ApiError | undefined;
  /** No span has arrived yet for this note. */
  loading: boolean;
  /** More spans are being read. */
  continuing: boolean;
  /** A read is in flight (the first span, a next span, or a reload), a refresh aside. */
  busy: boolean;
  /** The note has more lines than were read, and the person stopped reading. */
  paused: { next: [number, number] } | undefined;
  /** Reads the rest of a paused note. */
  resume: () => void;
  /** Stops reading further spans. */
  stop: () => void;
  /** Re-reads the note from the start. */
  reload: () => void;
  /**
   * Re-reads the note in the background, when it is shown and no other read is in
   * flight: whole, or as far as the person had it read before stopping. The note shown
   * stays until the new one has arrived, and stays if the read fails.
   */
  refresh: () => void;
  /** A refresh is reading behind the note shown. */
  refreshing: boolean;
  /** Calls that refresh off: the note shown stays, and a later refresh starts afresh. */
  cancelRefresh: () => void;
  /** How many refreshes have landed: the note shown is as the server had it then. */
  refreshes: number;
  /** Why the last refresh failed, if it did: the page shows it only where the person asked. */
  refreshError: ApiError | undefined;
}

const NO_READS: ReadResult[] = [];

/** Past the end of any file: the server ends a span at the end of the note. */
const TO_THE_END = 2 ** 31 - 1;

/**
 * A read of plain text that the server shortened to its size limit, as the lines it holds
 * whole, with the rest of its span as what comes next: long paragraphs, one a line, pass
 * the limit well before a span ends. One line longer than the limit keeps what came of
 * it. An answer with observations, or shortened some other way, stays as it is: what it
 * lacks cannot be told from its text.
 */
export function wholeLines(read: ReadResult): ReadResult {
  if (!read.cut || !('note' in read.loc)) return read;
  if ((read.lines?.length ?? 0) > 0 || (read.drift?.length ?? 0) > 0) return read;
  const [first, last] = read.loc.lines ?? [1, undefined];
  const held = read.text.split('\n').length - 1;
  // One line and no more, of a span that says where it ends or of the whole note.
  if (held === 0 && (last === undefined || last <= first)) return read;
  const { cut, ...rest } = read;
  const taken = Math.max(held, 1);
  const lines: Lines = [first, first + taken - 1];
  const next: Lines = [first + taken, read.next?.[1] ?? last ?? TO_THE_END];
  return {
    ...rest,
    ...(held === 0 ? { cut } : {}),
    loc: { ...read.loc, lines },
    text: held === 0 ? read.text : read.text.slice(0, read.text.lastIndexOf('\n') + 1),
    truncated: true,
    next,
  };
}

function argsFor(target: NoteTarget, lines?: [number, number]): ReadArgs {
  return {
    note: target.note,
    ...(target.vault ? { vault: target.vault } : {}),
    ...(lines ? { lines } : {}),
    verbosity: 'detailed',
  };
}

export function useNote(target: NoteTarget): NoteQuery {
  const api = useApi();
  const key = JSON.stringify([target.note, target.vault ?? null]);
  // Each reload or refresh is a new run. A refresh reads at most `spans` spans (as many
  // as a stopped note had; no limit for a whole one), and shows neither itself nor a
  // failure.
  const [asked, setAsked] = useState<{ generation: number; spans: number | undefined }>({
    generation: 0,
    spans: undefined,
  });
  const { generation } = asked;
  // What is shown: the last complete (or stopped) read of this key.
  const [shown, setShown] = useState<{ key: string; reads: ReadResult[] } | null>(null);
  // The read in progress.
  const [run, setRun] = useState<{
    key: string;
    generation: number;
    reads: ReadResult[];
    error: ApiError | undefined;
    done: boolean;
    /** A refresh: the most spans to read. */
    quiet: number | undefined;
  } | null>(null);

  const current = run?.key === key && run.generation === generation ? run : null;
  const last = current?.reads[current.reads.length - 1];
  const wantsMore =
    current !== null &&
    !current.done &&
    current.error === undefined &&
    (last === undefined || (last.truncated && last.next !== undefined));
  const nextLines = last?.truncated ? last.next : undefined;
  const spans = current?.reads.length ?? 0;
  const quietRun = current?.quiet !== undefined;

  // Start a run for a new key or a reload.
  if (current === null && (run?.key !== key || run.generation !== generation)) {
    // A refresh belongs to the note it was asked on: another note reads whole.
    const quiet = run?.key === key ? asked.spans : undefined;
    setRun({ key, generation, reads: [], error: undefined, done: false, quiet });
  }

  // The read on its way, to end it at once when it is called off.
  const reading = useRef<AbortController | null>(null);
  useEffect(() => {
    if (!wantsMore) return;
    const controller = new AbortController();
    reading.current = controller;
    const parsed = JSON.parse(key) as [string, string | null];
    const request = argsFor(
      { note: parsed[0], vault: parsed[1] ?? undefined },
      spans === 0 ? undefined : nextLines,
    );
    api.call('read', request, { signal: controller.signal }).then(
      (answer) => {
        if (controller.signal.aborted) return;
        const read = wholeLines(answer);
        setRun((r) => {
          if (r?.key !== key || r.generation !== generation) return r;
          const reads = [...r.reads, read];
          const done =
            !(read.truncated && read.next) || (r.quiet !== undefined && reads.length >= r.quiet);
          return { ...r, reads, done };
        });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        if (quietRun) quietFailure(error);
        setRun((r) =>
          r?.key === key && r.generation === generation ? { ...r, error: error as ApiError } : r,
        );
      },
    );
    return () => {
      controller.abort();
    };
    // `nextLines`, `current` and `quietRun` follow from `spans`, `key` and `generation`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, key, generation, spans, wantsMore]);

  // A finished or stopped run becomes what is shown.
  const [refreshes, setRefreshes] = useState(0);
  const settled = current !== null && current.reads.length > 0 && current.done;
  if (settled && (shown?.key !== key || shown.reads !== current.reads)) {
    setShown({ key, reads: current.reads });
    if (current.quiet !== undefined) setRefreshes(refreshes + 1);
  }

  const shownReads = shown?.key === key ? shown.reads : NO_READS;
  // A refresh still reading behind the note shown, or one that failed.
  const behindNow =
    current !== null &&
    current.quiet !== undefined &&
    (!current.done || current.error !== undefined) &&
    shownReads.length > 0;
  // The rest is read as the person asked: to the end, and in view. A refresh still
  // reading behind the note shown, or one that failed, gives way: the rest is read on
  // from what is shown, and that refresh's failure was never the person's to see.
  const resume = useCallback(() => {
    // Its read on its way is ended now: an answer that came before the next render
    // would be added to the spans shown.
    if (behindNow) reading.current?.abort();
    setRun((r) => {
      if (!r) return r;
      const behind =
        r.quiet !== undefined && (!r.done || r.error !== undefined) && shownReads.length > 0;
      return behind
        ? { ...r, reads: shownReads, error: undefined, done: false, quiet: undefined }
        : { ...r, done: false, quiet: undefined };
    });
  }, [shownReads, behindNow]);
  const stop = useCallback(() => {
    setRun((r) => (r ? { ...r, done: true } : r));
  }, []);
  const reload = useCallback(() => {
    setAsked((a) => ({ generation: a.generation + 1, spans: undefined }));
  }, []);

  // Before the first full read, show the spans as they come.
  const reads = shownReads.length > 0 ? shownReads : (current?.reads ?? []);
  // A refresh still reading, or one that failed: the page is as the note shown has it.
  const background = behindNow;
  const lastShown = shownReads[shownReads.length - 1];
  const stoppedAt = background
    ? lastShown?.truncated
      ? lastShown.next
      : undefined
    : current !== null && current.error === undefined && current.done && last?.truncated
      ? last.next
      : undefined;
  // A refresh starts from a note that is shown and at rest, or from a refresh that
  // failed. A note read to its end is read whole again; a stopped one, as far as it was.
  const atRest =
    current !== null &&
    (background ? current.error !== undefined : current.done && current.error === undefined) &&
    reads.length > 0;
  const limit = stoppedAt ? reads.length : Number.POSITIVE_INFINITY;
  const refresh = useCallback(() => {
    if (atRest) setAsked((a) => ({ generation: a.generation + 1, spans: limit }));
  }, [atRest, limit]);
  const refreshing = background && current.error === undefined;
  const cancelRefresh = useCallback(() => {
    if (!refreshing) return;
    // Its read on its way is ended now, not at the next render: an answer in between
    // would be added to the spans shown. The run ends where the note shown ends.
    reading.current?.abort();
    setRun((r) =>
      r && r.quiet !== undefined && !r.done && r.error === undefined && shownReads.length > 0
        ? { ...r, reads: shownReads, done: true, quiet: undefined }
        : r,
    );
  }, [shownReads, refreshing]);
  const error = background ? undefined : current?.error;
  return {
    reads,
    error,
    loading: reads.length === 0 && error === undefined,
    continuing: wantsMore && spans > 0 && !background,
    busy: wantsMore && !background,
    paused: stoppedAt ? { next: stoppedAt } : undefined,
    resume,
    stop,
    reload,
    refresh,
    refreshing,
    cancelRefresh,
    refreshes,
    refreshError: background ? current.error : undefined,
  };
}
