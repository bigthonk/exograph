// The reading of one linked line and the lines that replace it, kept as one answer: a
// later reading always takes the place of an earlier one, a failed one too. So a line
// that can no longer be read is not left on the page from the last time it could, and
// "nothing replaces it" does not outlast a reading that failed.

import { useCallback, useEffect, useRef, useState } from 'react';

import type { NoteLoc } from '../../api/generated';
import { useApi } from '../../app/session-context';
import { quietFailure } from '../../live/changes';
import { failuresOf, lineRead, readRow, type RowReading } from './standing';

export interface RowQuery {
  /** The latest reading; undefined while the first, or one that was asked for, is on its way. */
  reading: RowReading | undefined;
  /** Reads again, and shows nothing of the last reading meanwhile: the person asked. */
  reload: () => void;
  /**
   * Reads again while the last reading stays, until the new one takes its place. For a
   * memory that changed under the page. It asks nothing while no reading has landed, while
   * one is on its way, and while the line's own failure is shown: trying again is `reload`.
   */
  refresh: () => void;
}

/** The place as the reading needs it; the checksum of the note changes with every write. */
function placeKey(loc: NoteLoc): string {
  const place: NoteLoc = {
    vault: loc.vault,
    note: loc.note,
    checksum: '',
    ...(loc.lines ? { lines: loc.lines } : {}),
    ...(loc.line_id === undefined ? {} : { line_id: loc.line_id }),
  };
  return JSON.stringify(place);
}

/**
 * Reads the line at `loc` and the lines that replace it (`readRow`), when `wanted` and the
 * place can be asked for, and again when the place changes.
 */
export function useRowReading(loc: NoteLoc, wanted: boolean): RowQuery {
  const api = useApi();
  const key = wanted && lineRead(loc) !== null ? placeKey(loc) : null;
  // Each reading has a number. `loud` is the last one the person asked for, or a new place
  // made: nothing older than it is shown.
  const [turn, setTurn] = useState({ key, n: 0, loud: 0 });
  if (turn.key !== key) setTurn({ key, n: turn.n + 1, loud: turn.n + 1 });
  const [settled, setSettled] = useState<{ key: string; n: number; reading: RowReading } | null>(
    null,
  );
  // A quiet reading on its way: another is not started over it.
  const busy = useRef(false);

  useEffect(() => {
    if (key === null || turn.key !== key) return;
    const controller = new AbortController();
    const quiet = turn.n > turn.loud;
    busy.current = quiet;
    void readRow(api, JSON.parse(key) as NoteLoc, controller.signal).then((reading) => {
      if (controller.signal.aborted) return;
      busy.current = false;
      // Nothing on the page held the wait a server asked for with a quiet failure.
      if (quiet) failuresOf(reading).forEach(quietFailure);
      setSettled({ key, n: turn.n, reading });
    });
    return () => {
      controller.abort();
      busy.current = false;
    };
  }, [api, key, turn]);

  const shown =
    settled !== null && settled.key === key && settled.n >= turn.loud ? settled.reading : undefined;
  const reload = useCallback(() => {
    setTurn((t) => ({ key: t.key, n: t.n + 1, loud: t.n + 1 }));
  }, []);
  const steady = shown !== undefined && shown.line.error === undefined;
  const refresh = useCallback(() => {
    if (!steady || busy.current) return;
    busy.current = true;
    setTurn((t) => ({ ...t, n: t.n + 1 }));
  }, [steady]);
  return { reading: shown, reload, refresh };
}
