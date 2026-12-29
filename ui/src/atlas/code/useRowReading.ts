// The reading of one linked line and the lines that replace it, kept as one answer: a
// later reading always takes the place of an earlier one, a failed one too. So a line
// that can no longer be read is not left on the page from the last time it could, and
// "nothing replaces it" does not outlast a reading that failed.

import { useCallback, useEffect, useRef, useState } from 'react';

import type { NoteLoc } from '../../api/generated';
import { useApi } from '../../app/session-context';
import { publishMemoryChange, quietFailure } from '../../live/changes';
import { lineRead, readRow, type RowReading } from './standing';

export interface RowQuery {
  /** The latest reading; undefined while the first, or one that was asked for, is on its way. */
  reading: RowReading | undefined;
  /** Reads again, and shows nothing of the last reading meanwhile: the person asked. */
  reload: () => void;
  /**
   * Reads again while the last reading stays, until the new one takes its place. For a
   * memory that changed under the page, at the times the views' schedule gives
   * (`subscribeMemoryReadings`). A reading on its way is left to finish, and the one the
   * change asked for is made later (`landed`). It asks nothing while the line's own failure
   * is shown: trying again is `reload`.
   */
  refresh: () => void;
}

// Every reading a row starts by itself starts when the schedule all views share says so:
// that schedule keeps the gap between readings, the rest a server asked for, and a hidden
// page (ui/src/live/changes.ts). So a reading that a change asked for while one was on its
// way is not made here: the schedule is asked for it, once no row is reading. Not sooner,
// since a row still reading would be left out of that one too, and ask again.
const flights = { n: 0, owed: false };

function landed() {
  flights.n -= 1;
  if (flights.n > 0 || !flights.owed) return;
  flights.owed = false;
  publishMemoryChange('look');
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
  // What `refresh` goes by: whether a reading is on its way, and the last one that landed.
  // Set where they change and not at a render: the schedule may call between an answer and
  // the render that shows it. Only the effect below sets them.
  const now = useRef<{ flying: boolean; landed: { key: string; ok: boolean } | null }>({
    flying: false,
    landed: null,
  });

  useEffect(() => {
    if (key === null || turn.key !== key) return;
    const controller = new AbortController();
    const quiet = turn.n > turn.loud;
    let over = false;
    const end = () => {
      if (over) return;
      over = true;
      now.current.flying = false;
      landed();
    };
    now.current.flying = true;
    flights.n += 1;
    void readRow(api, JSON.parse(key) as NoteLoc, controller.signal, (error, of) => {
      if (controller.signal.aborted) return;
      // The wait a server asks for with a failure is held by the button of a failure that
      // is shown, and by nothing on the page otherwise: by none for a quiet reading, and by
      // none for a line that replaces this one, which a memory change reads again whatever
      // the row shows of it. Those go to the rest all views keep, at once: the other reads
      // of the row may take long.
      if (quiet || of === 'replacement') quietFailure(error);
    }).then((reading) => {
      if (controller.signal.aborted) return;
      setSettled({ key, n: turn.n, reading });
      now.current.landed = { key, ok: reading.line.error === undefined };
      end();
    });
    return () => {
      controller.abort();
      end();
    };
  }, [api, key, turn]);

  const shown =
    settled !== null && settled.key === key && settled.n >= turn.loud ? settled.reading : undefined;
  const reload = useCallback(() => {
    setTurn((t) => ({ key: t.key, n: t.n + 1, loud: t.n + 1 }));
  }, []);
  const refresh = useCallback(() => {
    const { flying, landed: last } = now.current;
    if (flying) {
      flights.owed = true;
      return;
    }
    // Nothing to read again: no reading has landed, or the line's own failure is shown.
    if (!last?.ok) return;
    // Of the place that reading was of: the row may have gone elsewhere, or out of use.
    setTurn((t) => (t.key === last.key ? { ...t, n: t.n + 1 } : t));
  }, []);
  return { reading: shown, reload, refresh };
}
