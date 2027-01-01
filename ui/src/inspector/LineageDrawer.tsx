// The lineage of the selected line below 1100px: a 400px drawer over the page from the
// right, modal (design spec 4, 11). It takes the focus, keeps Tab inside, closes on
// Escape, its Close button or a click outside, and gives the focus back to its opener.
// It sits at the end of <body>, outside the app, and the whole app behind it (frame,
// heading and view) is inert while it is open: neither reached nor read.

import {
  useEffect,
  useId,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';
import { Link } from 'react-router';

import { useApi } from '../app/session-context';
import { Button } from '../components/Button';
import { useOverlay } from '../keyboard/useOverlay';
import { holdsOn, inspectLineHref, LINK, lineBody, textParts } from '../provenance';
import {
  choices,
  compare,
  correction,
  identity,
  visibleCorrections,
  type Comparison,
  type Observation,
} from './lineage';

const FOCUSABLE =
  'a[href], summary, button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function LineageDrawer({
  suspended,
  panel,
  onClose,
  returnFocus,
  fallbackFocus,
  children,
}: {
  /** Keep the comparison mounted while the composer owns the focus. */
  suspended: boolean;
  panel: RefObject<HTMLDivElement | null>;
  onClose: () => void;
  /** What gets the focus back on close: the line list, or the button that opened it. */
  returnFocus: RefObject<HTMLElement | null>;
  fallbackFocus: () => void;
  children: ReactNode;
}) {
  // The frame's keys (g chords, /, ?) go quiet behind it, as the view's own do.
  useOverlay(!suspended);
  const [host] = useState(() => document.createElement('div'));

  // First in, last out: the app turns inert before the panel takes the focus, and comes
  // back before the focus goes back to it.
  useEffect(() => {
    if (suspended) return;
    document.body.append(host);
    const behind = [...document.body.children].filter(
      (el) => el !== host && !el.hasAttribute('inert'),
    );
    for (const el of behind) el.setAttribute('inert', '');
    return () => {
      for (const el of behind) el.removeAttribute('inert');
      host.remove();
    };
  }, [host, suspended]);

  useEffect(() => {
    if (suspended) return;
    const back = returnFocus.current;
    panel.current?.focus();
    return () => {
      // Without scrolling: the opener is where it was when the drawer opened, and a list
      // higher than the window would be moved by taking the focus (issue 1518).
      if (back?.isConnected && !back.matches(':disabled')) back.focus({ preventScroll: true });
      if (!back || document.activeElement !== back) {
        fallbackFocus();
      }
    };
  }, [panel, returnFocus, fallbackFocus, suspended]);

  // A link or Retry verification can disappear on any render. Keep Escape and Tab
  // working when the focused control is removed and the page behind is inert.
  useEffect(() => {
    if (suspended) return;
    if (document.activeElement === document.body) panel.current?.focus({ preventScroll: true });
  });

  const keyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
      return;
    }
    if (event.key !== 'Tab' || !panel.current) return;
    const stops = [...panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
    const first = stops[0];
    const last = stops[stops.length - 1];
    if (!first || !last) {
      event.preventDefault();
    } else if (
      event.shiftKey &&
      (document.activeElement === first || document.activeElement === panel.current)
    ) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };

  return createPortal(
    <div className="fixed inset-0 z-20">
      <div
        className="absolute inset-0 bg-overlay motion-safe:animate-fade-in"
        onClick={onClose}
        aria-hidden="true"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-label="Why this line"
        tabIndex={-1}
        onKeyDown={keyDown}
        className="absolute inset-y-0 right-0 flex w-[400px] max-w-full flex-col overflow-y-auto border-l border-line bg-surface p-4 shadow-lg"
      >
        <div className="mb-2 flex justify-end">
          <Button variant="ghost" className="min-h-8" onClick={onClose}>
            Close
          </Button>
        </div>
        {children}
      </div>
    </div>,
    host,
  );
}

interface Selection {
  selected: Observation;
  visible: Observation[];
  asOf: string | undefined;
  ready: boolean;
}

// Keep the ordinary Why panel mounted. No reads until the person asks.
export function CorrectionComparison({
  stale,
  unavailable,
  ...selection
}: Selection & { stale?: boolean; unavailable?: boolean }) {
  const { selected } = selection;
  const key = identity(selected);
  const id = useId();
  const toggle = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState<string>();
  if (open && open !== key) setOpen(undefined);
  const expanded = open === key;
  useEffect(() => {
    // The picker may have held the focus when access was lost.
    if (expanded && unavailable && document.activeElement === document.body)
      toggle.current?.focus();
  }, [expanded, unavailable]);
  if (!correction(selected) && !selected.line.superseded_by?.length) return null;
  return (
    <div>
      <Button
        ref={toggle}
        aria-controls={id}
        aria-expanded={expanded}
        onClick={() => setOpen(expanded ? undefined : key)}
      >
        Compare corrections
      </Button>
      <div id={id}>
        {expanded && stale && !unavailable ? (
          <p role="status" className="text-sm text-fg-muted">
            The note could not refresh. The last complete reading may be out of date.
          </p>
        ) : null}
        {expanded && unavailable ? (
          <p role="status">Comparison unavailable. The note could not be read.</p>
        ) : expanded ? (
          <Picker
            key={selection.asOf}
            {...selection}
            follow={() => {
              toggle.current?.focus();
              setOpen(undefined);
            }}
          />
        ) : null}
      </div>
    </div>
  );
}

// A readable correction can itself quote an unresolved pointer. Show its
// wording without reproducing wiki links or deriving labels from targets.
function label({ line, raw }: Observation) {
  const words =
    raw &&
    textParts(lineBody(raw))
      .map((part) => (part.kind === 'link' ? '' : part.text))
      .join('')
      .trim();
  const number = line.loc.lines?.[0];
  const place = number ? `${line.loc.note} · line ${number}` : line.loc.note;
  return words ? `${words} — ${place}` : place;
}

function Picker({ selected, visible, asOf, ready, follow }: Selection & { follow: () => void }) {
  const api = useApi();
  // Keep the picked identities across a refresh, never the old records.
  const [options, setOptions] = useState<{
    visible: Observation[];
    result: Awaited<ReturnType<typeof choices>>;
  }>();
  const [a, setA] = useState(correction(selected) ? identity(selected) : '');
  const [b, setB] = useState('');
  useEffect(() => {
    if (!ready) return;
    const controller = new AbortController();
    void choices(api, selected, visible, asOf, controller.signal).then((result) => {
      if (!controller.signal.aborted) setOptions({ visible, result });
    });
    return () => controller.abort();
  }, [api, selected, visible, asOf, ready]);
  if (!ready)
    return <p role="status">The note is incomplete. Finish reading it to compare corrections.</p>;
  if (!options) return <p role="status">Reading corrections…</p>;
  const current = options.visible === visible ? options.result : undefined;
  // The current note can supply labels immediately. Wait for the new
  // discovery before showing other notes or tracing the pair.
  const found = current?.found ?? visibleCorrections(visible);
  const first = current?.found.get(a);
  const second = current?.found.get(b);
  function picker(title: string, value: string, change: (key: string) => void) {
    return (
      <label className="flex flex-col gap-1">
        {title}
        <select
          value={found.has(value) ? value : ''}
          onChange={(event) => change(event.target.value)}
          className="min-w-0 rounded-md border border-line-control bg-surface px-2 py-1 text-md text-fg"
        >
          <option value="">{current ? 'Choose a correction' : 'Reading corrections…'}</option>
          {[...found].map(([key, row]) => (
            <option key={key} value={key}>
              {label(row)}
            </option>
          ))}
        </select>
      </label>
    );
  }
  return (
    <div className="mt-3 flex flex-col gap-3 text-sm text-fg">
      {current?.stopped ? (
        <p role="status">
          Some choices may be missing.{' '}
          {current.stopped === 'limit'
            ? 'The search reached its limit.'
            : 'A replacement could not be read.'}
        </p>
      ) : null}
      {current && found.size < 2 ? (
        <p>Choose a note or a day with two visible corrections.</p>
      ) : (
        <>
          {picker('First correction', a, setA)}
          {picker('Second correction', b, setB)}
          {first && second ? (
            first === second ? (
              <p role="status">Choose two different lines.</p>
            ) : (
              <Result
                key={JSON.stringify([a, b])}
                first={first}
                second={second}
                asOf={asOf}
                follow={follow}
              />
            )
          ) : null}
        </>
      )}
    </div>
  );
}

function Result({
  first,
  second,
  asOf,
  follow,
}: {
  first: Observation;
  second: Observation;
  asOf: string | undefined;
  follow: () => void;
}) {
  const api = useApi();
  const [result, setResult] = useState<Comparison>();
  useEffect(() => {
    const controller = new AbortController();
    void compare(api, first, second, controller.signal).then((answer) => {
      if (!controller.signal.aborted) setResult(answer);
    });
    return () => controller.abort();
  }, [api, first, second]);

  function link(row: Observation) {
    const outside = asOf && !holdsOn(row.line, asOf);
    return (
      <Link
        key={identity(row)}
        className={LINK}
        to={inspectLineHref(row.line.loc, outside ? undefined : asOf)}
        onClick={(event) => {
          if (!event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) follow();
        }}
      >
        {label(row)}
        {outside ? ' (open at Now)' : ''}
      </Link>
    );
  }

  function links(rows: Observation[], title: string) {
    return (
      <ul aria-label={title} className="flex flex-col gap-2">
        {rows.map((row) => (
          <li key={identity(row)}>{link(row)}</li>
        ))}
      </ul>
    );
  }

  return (
    <section
      aria-label="Correction comparison"
      className="flex flex-col gap-2 rounded-md border border-line bg-surface-2 p-3 break-words"
    >
      <div role="status" className="flex flex-col gap-1">
        {!result ? (
          'Tracing corrections…'
        ) : 'stopped' in result ? (
          result.stopped === 'cycle' ? (
            'The replacement chain loops. There is no reliable last observation.'
          ) : result.stopped === 'limit' ? (
            'Comparison incomplete. The trace reached its limit.'
          ) : (
            'Comparison incomplete. Part of the lineage is unavailable.'
          )
        ) : (
          <>
            <strong>
              {result.sameChain
                ? 'One line replaces the other in the same chain.'
                : result.shared.length === 0
                  ? 'No shared observation in these chains.'
                  : result.shared.length === 1
                    ? 'Last shared observation'
                    : 'Several shared observations. No single last one.'}
            </strong>
            {!result.sameChain && result.shared.length > 0
              ? links(result.shared, 'Shared observations')
              : null}
            {result.roots > 1 ? <p>These chains have multiple roots.</p> : null}
          </>
        )}
      </div>
      <strong>First correction</strong>
      {link(first)}
      {result && 'left' in result && result.left.length > 0 ? (
        <>
          <p>Earlier on this branch</p>
          {links(result.left, 'Earlier on the first branch')}
        </>
      ) : null}
      <strong>Second correction</strong>
      {link(second)}
      {result && 'right' in result && result.right.length > 0 ? (
        <>
          <p>Earlier on this branch</p>
          {links(result.right, 'Earlier on the second branch')}
        </>
      ) : null}
    </section>
  );
}
