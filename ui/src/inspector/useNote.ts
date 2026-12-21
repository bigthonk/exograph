// One note for the inspector: `read` at `detailed`, and, when the answer is truncated,
// the next span from `next`, until the note is complete or the person stops (design
// spec 8.3). A reload re-reads from the start and keeps showing the note it had until
// the new one is complete, so waiting for the index after a write does not flicker.

import { useCallback, useEffect, useState } from 'react';

import type { ApiError } from '../api/client';
import type { ReadArgs, ReadResult } from '../api/generated';
import { useApi } from '../app/session-context';

/** Spans read one after another before the inspector asks whether to go on. */
export const AUTO_SPANS = 8;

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
  /** The note has more lines than were read, and reading stopped. */
  paused: { next: [number, number] } | undefined;
  /** Reads the rest of a paused note. */
  resume: () => void;
  /** Stops reading further spans. */
  stop: () => void;
  /** Re-reads the note from the start. */
  reload: () => void;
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
  const [generation, setGeneration] = useState(0);
  const [allowance, setAllowance] = useState(AUTO_SPANS);
  // What is shown: the last complete (or stopped) read of this key.
  const [shown, setShown] = useState<{ key: string; reads: ReadResult[] } | null>(null);
  // The read in progress.
  const [run, setRun] = useState<{
    key: string;
    generation: number;
    reads: ReadResult[];
    error: ApiError | undefined;
    done: boolean;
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
  const mayContinue = spans < allowance;

  // Start a run for a new key or a reload.
  if (current === null && (run?.key !== key || run.generation !== generation)) {
    setRun({ key, generation, reads: [], error: undefined, done: false });
  }

  useEffect(() => {
    if (!wantsMore || !mayContinue) return;
    const controller = new AbortController();
    const parsed = JSON.parse(key) as [string, string | null];
    const request = argsFor(
      { note: parsed[0], vault: parsed[1] ?? undefined },
      spans === 0 ? undefined : nextLines,
    );
    api.call('read', request, { signal: controller.signal }).then(
      (read) => {
        if (controller.signal.aborted) return;
        setRun((r) => {
          if (r?.key !== key || r.generation !== generation) return r;
          const reads = [...r.reads, read];
          const done = !(read.truncated && read.next);
          return { ...r, reads, done };
        });
      },
      (error: unknown) => {
        if (controller.signal.aborted) return;
        setRun((r) =>
          r?.key === key && r.generation === generation ? { ...r, error: error as ApiError } : r,
        );
      },
    );
    return () => {
      controller.abort();
    };
    // `nextLines` and `current` follow from `spans`, `key` and `generation`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, key, generation, spans, wantsMore, mayContinue]);

  // A finished or stopped run becomes what is shown.
  const settled = current !== null && current.reads.length > 0 && (current.done || !mayContinue);
  if (settled && (shown?.key !== key || shown.reads !== current.reads)) {
    setShown({ key, reads: current.reads });
  }

  const resume = useCallback(() => {
    setAllowance((a) => a + AUTO_SPANS);
  }, []);
  const stop = useCallback(() => {
    setRun((r) => (r ? { ...r, done: true } : r));
  }, []);
  const reload = useCallback(() => {
    setAllowance(AUTO_SPANS);
    setGeneration((g) => g + 1);
  }, []);

  const shownReads = shown?.key === key ? shown.reads : [];
  // Before the first full read, show the spans as they come.
  const reads = shownReads.length > 0 ? shownReads : (current?.reads ?? []);
  const stoppedEarly =
    current !== null && current.error === undefined && last?.truncated === true && last.next;
  return {
    reads,
    error: current?.error,
    loading: reads.length === 0 && current?.error === undefined,
    continuing: wantsMore && mayContinue && spans > 0,
    paused:
      stoppedEarly && (current.done || !mayContinue) && last.next ? { next: last.next } : undefined,
    resume: () => {
      if (current?.done) {
        setRun((r) => (r ? { ...r, done: false } : r));
      }
      resume();
    },
    stop,
    reload,
  };
}
