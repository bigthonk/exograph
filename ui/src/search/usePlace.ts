// Puts the Search view back where it was left, and keeps where it is (memory.ts). The
// frame's `main` is what scrolls.

import { useCallback, useEffect, useLayoutEffect, useRef, type RefObject } from 'react';

import { useApi } from '../app/session-context';
import { memoryOf, type Place } from './memory';

/** A history entry come to with something to put back. */
export interface Arrival {
  /** Where the search was left; null for an address that has the code reader open. */
  place: Place | null;
}

interface View {
  /** The history entry shown. */
  entry: string;
  arrival: Arrival | null;
  /** The results are there, with the selection of `arrival`. */
  landed: boolean;
  /** What of the view is to be kept; null while its results are not there. */
  shown: Pick<Place, 'pages' | 'selected' | 'fromField' | 'unfolded'> | null;
  /** The id of the selected result. */
  row: string;
  /** Whether the code reader is open, and its pane. */
  reading: boolean;
  pane: RefObject<HTMLElement | null>;
}

/** What the person does with the view: from then on it is not moved under them. */
const INPUT = ['wheel', 'touchmove', 'pointerdown', 'keydown'] as const;

/** Where `element` begins in what `main` scrolls. */
function startOf(element: HTMLElement, main: HTMLElement): number {
  return element.getBoundingClientRect().top - main.getBoundingClientRect().top + main.scrollTop;
}

export function usePlace(view: View): {
  /** The code reader shows all it will. */
  readerLoaded: () => void;
  /** The results are asked for again after a failure. */
  retried: () => void;
  /** The person went on from here: the view is not moved under them. */
  wentOn: () => void;
} {
  const api = useApi();
  const { entry, arrival, landed, shown, row, reading } = view;
  // What is still to be put back.
  const pending = useRef<Arrival | null>(null);

  const keep = () => {
    const main = document.getElementById('main');
    const pane = view.pane.current;
    // A reader without its pane is one being closed: the focus it gives back is no choice.
    if (!main || (reading && !pane)) return;
    // Not all there yet, or not at all: what was left is still what there is to go back to,
    // also when the page has written another entry over the one gone back to.
    if (!landed && arrival?.place) memoryOf(api).keep(entry, arrival.place);
    if (!shown || pending.current) return;
    const result = document.getElementById(row);
    const active = document.activeElement;
    const focus = pane?.contains(active)
      ? 'reader'
      : result?.closest('ul')?.contains(active)
        ? 'result'
        : null;
    const from = focus === 'reader' ? pane : result;
    memoryOf(api).keep(entry, {
      ...shown,
      focus,
      under:
        focus === 'result' && active !== result ? (active?.getAttribute('href') ?? null) : null,
      scroll: main.scrollTop,
      from: from ? startOf(from, main) : null,
    });
  };

  const putBack = () => {
    const main = document.getElementById('main');
    if (!main || !landed || !pending.current) return;
    const { place } = pending.current;
    const pane = view.pane.current;
    const result = document.getElementById(row);
    if (place) {
      // Measured from the same thing as when it was left: what is above it may have changed.
      const from = place.focus === 'reader' ? pane : result;
      const under = Array.from(result?.closest('li')?.querySelectorAll('a') ?? []).find(
        (link) => link !== result && link.getAttribute('href') === place.under,
      );
      if (place.focus) (under ?? from)?.focus({ preventScroll: true });
      const moved = from && place.from !== null ? startOf(from, main) - place.from : 0;
      main.scrollTop = place.scroll + moved;
    } else {
      pane?.focus({ preventScroll: true });
      pane?.scrollIntoView({ block: 'start' });
    }
    // The reader may still be too short to be scrolled as far as it was.
    if (pane?.getAttribute('aria-busy') !== 'true') pending.current = null;
  };

  const inResults = (element: Element) =>
    document.getElementById(row)?.closest('ul')?.contains(element) ?? false;

  const latest = useRef({ keep, putBack, inResults });
  useLayoutEffect(() => {
    latest.current = { keep, putBack, inResults };
  });
  const settle = useCallback(() => {
    latest.current.putBack();
    latest.current.keep();
  }, []);

  // The result that has the focus is the one selected. A refresh can put another in the
  // focused row, or move the selection with its own. What stands under a row in the grouped
  // view keeps the focus.
  useLayoutEffect(() => {
    const result = document.getElementById(row);
    const active = document.activeElement;
    const rows = row.slice(0, row.lastIndexOf('-') + 1);
    if (result && result !== active && active?.id.startsWith(rows)) {
      result.focus({ preventScroll: true });
    }
  }, [row, shown]);

  // What has the focus among the results. A refresh can take it away from the page: a link
  // under a row goes with its group to the better hit that now stands for it, and a row
  // goes with its hit. The focus would be on the page, where no key reaches the results. It
  // goes to the selected result, which is the hit it was.
  const held = useRef<Element | null>(null);
  useLayoutEffect(() => {
    const gone = held.current;
    if (!gone || gone.isConnected) return;
    held.current = null;
    if (document.activeElement === document.body) {
      document.getElementById(row)?.focus({ preventScroll: true });
    }
  });

  useLayoutEffect(() => {
    pending.current = arrival;
  }, [arrival]);
  useLayoutEffect(settle, [settle, entry, arrival, landed, shown, reading]);
  // Again after the page's own effect that puts the focus on the heading of a new view: with
  // nothing to search, only the reader's code is waited for.
  useEffect(settle, [settle, arrival]);

  // Not with the passive effects: these end before the page goes, and the focus with it.
  useLayoutEffect(() => {
    const main = document.getElementById('main');
    if (!main) return;
    const onChange = () => {
      latest.current.keep();
    };
    const onFocus = ({ target }: FocusEvent) => {
      held.current = target instanceof Element && latest.current.inResults(target) ? target : null;
      onChange();
    };
    // Focus the person takes away is not brought back. Chromium tells of an element that is
    // removed in the same way, while it is still there: which it was shows after the change.
    const onBlur = ({ target }: FocusEvent) => {
      queueMicrotask(() => {
        const left = held.current === target && held.current?.isConnected;
        if (left && document.activeElement !== target) held.current = null;
      });
    };
    main.addEventListener('scroll', onChange, { passive: true });
    main.addEventListener('focusin', onFocus);
    main.addEventListener('focusout', onBlur);
    return () => {
      main.removeEventListener('scroll', onChange);
      main.removeEventListener('focusin', onFocus);
      main.removeEventListener('focusout', onBlur);
    };
  }, []);

  const wentOn = useCallback(() => {
    pending.current = null;
  }, []);
  useEffect(() => {
    if (!arrival) return;
    for (const type of INPUT) {
      window.addEventListener(type, wentOn, { capture: true, passive: true });
    }
    return () => {
      for (const type of INPUT) window.removeEventListener(type, wentOn, { capture: true });
    };
  }, [arrival, wentOn]);

  const retried = () => {
    if (!landed) pending.current = arrival;
  };
  return { readerLoaded: settle, retried, wentOn };
}
