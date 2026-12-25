// The optional part of the briefing (issue 699): at most one older line a day, found as a
// connection to recent work or else as the daily memory, and behind a button what else a
// project may be worth coming back for. It draws nothing of a project it may not show, and
// writes only what this browser keeps.

import { useCallback, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router';

import type { ApiClient } from '../../api/client';
import type { Loc } from '../../api/generated';
import { requestCapture } from '../../compose/capture-request';
import { Button } from '../../components/Button';
import { inspectHref } from '../../provenance';
import type { Followup } from '../followups';
import type { Loaded } from '../load';
import { RediscoveryCard, useLocalDay, useRediscoveryState, type Exclusions } from '../rediscovery';
import { rulesOf } from '../rediscovery/exclusions';
import {
  SNOOZE_DAYS,
  choicesOf,
  dismiss,
  setExcluded,
  snooze,
  takeBack,
  type Change,
} from '../rediscovery/state';
import { scopeKey } from '../scope';
import { useChoices, type Checklist } from '../themes';
import { addDays, isDay } from '../time';
import type { Connection } from './connection';
import { ConnectionCard } from './ConnectionCard';
import { followupRef } from './followups';
import { forMemory, needsPlaces, withoutLines } from './leave-out';
import { More } from './More';
import { isRefused, useAccess } from './useAccess';
import { useConnection } from './useConnection';
import { usePlaces } from './usePlaces';
import { watched } from './watched';

export interface DiscoverPanelProps {
  api: ApiClient;
  /** The signed-in identity, `session.caller.actor`. */
  viewer: string;
  /** The vaults that identity reads now, `session.vaults.read`. */
  readable: readonly string[];
  /** What the briefing read of the project (`useProject`); undefined until it has. */
  loaded: Loaded | undefined;
  /** `useProject`'s `error`: why `loaded` is not the last reading that was asked for. */
  error?: unknown;
  /** The day of a view of an earlier day, `YYYY-MM-DD`. Left out, it is the reader's today. */
  cutoff?: string | undefined;
  /** What must never be offered or quoted, besides what the person left out. */
  exclusions?: Exclusions | undefined;
  /** Checklists for Themes and gaps. Keep the array between renders. */
  checklists?: readonly Checklist[] | undefined;
  /** The person asks to act on a connection. By default its recent line opens in the Inspector. */
  onReview?: ((connection: Connection) => void) | undefined;
}

export function DiscoverPanel(props: DiscoverPanelProps) {
  const { api, viewer, readable, loaded, error, cutoff } = props;
  const today = useLocalDay();
  const root = useRef<HTMLDivElement>(null);
  // What had the focus can go with its card: by a press, in another tab, or with the
  // access. The focus then goes to the panel and not to the top of the page.
  const focused = useRef<Element>(null);
  const keepFocus = useCallback(() => {
    if (focused.current?.isConnected !== false) return;
    focused.current = null;
    if (document.activeElement === document.body) root.current?.focus({ preventScroll: true });
  }, []);
  useLayoutEffect(keepFocus);

  const access = useAccess(api, viewer, loaded, error);
  const { doubt, onRefused, settled } = access;
  // While a refusal is looked into nothing is seen and nothing has the focus. It goes back
  // to where it was, or to the panel if that is gone by then.
  const before = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (doubt || !before.current) return;
    const back = before.current.isConnected ? before.current : root.current;
    before.current = null;
    if (document.activeElement === document.body) back?.focus({ preventScroll: true });
  }, [doubt]);
  const client = useMemo(() => watched(api, { onRefused, settled }), [api, onRefused, settled]);
  const open =
    access.open &&
    loaded !== undefined &&
    readable.includes(loaded.scope.vault) &&
    !isRefused(error) &&
    (cutoff === undefined || isDay(cutoff));
  // A later day than today has nothing more to show than today.
  const day = cutoff !== undefined && cutoff < today ? cutoff : today;
  return (
    <div
      ref={root}
      tabIndex={-1}
      data-discover-panel
      inert={open && doubt}
      style={open && doubt ? { visibility: 'hidden' } : undefined}
      {...(open ? { role: 'region', 'aria-label': 'Rediscover' } : {})}
      onFocus={(event) => {
        focused.current = event.target;
        before.current = event.target;
      }}
      onBlur={(event) => {
        focused.current = null;
        // Taken by `inert`, it is to come back. Moved by the person, it is not.
        if (!event.currentTarget.hasAttribute('inert')) before.current = null;
      }}
    >
      {open ? (
        // Another person, project or day starts afresh: no notice or open part is kept.
        <Panel
          key={JSON.stringify([viewer, scopeKey(loaded.scope), day])}
          {...props}
          api={client}
          loaded={loaded}
          day={day}
          today={today}
          keepFocus={keepFocus}
        />
      ) : null}
    </div>
  );
}

function Panel({
  api,
  viewer,
  readable,
  loaded,
  error,
  exclusions,
  checklists,
  onReview,
  day,
  today,
  keepFocus,
}: DiscoverPanelProps & {
  loaded: Loaded;
  day: string;
  today: string;
  keepFocus: () => void;
}) {
  const navigate = useNavigate();
  const { vault } = loaded.scope;
  const present = day === today;
  const memory = useRediscoveryState(viewer);
  const { state, update } = memory;
  const { choices } = useChoices(viewer, vault);

  // One object for as long as it says the same, whatever object the caller passes.
  const own = choicesOf(state, vault);
  const rules = rulesOf(exclusions ?? {}, { notes: own.notes, folders: own.folders });
  const topics = choices.excluded.map(([key]) => key);
  const asked = JSON.stringify([rules.key, topics]);
  const [kept, setKept] = useState({ asked, leftOut: { rules, topics } });
  if (kept.asked !== asked) setKept({ asked, leftOut: { rules, topics } });
  const { leftOut } = kept;

  const answer = useConnection({
    api,
    viewer,
    loaded,
    error,
    day,
    today,
    leftOut,
    memory,
  });
  const [more, setMore] = useState(false);
  const moreId = useId();
  const places = usePlaces(api, loaded, day, more || (present && !state.off));
  const known = useMemo(() => ({ ...leftOut, places }), [leftOut, places]);
  // The card stays while its reading does not: what it said, and the way back, are its own.
  const { status, disputed } = answer;
  const memoryMay = state.off || (status === 'none' && (places || !needsPlaces(leftOut)));
  const reading = useMemo(
    () => (memoryMay ? withoutLines(forMemory(loaded, known), disputed) : undefined),
    [memoryMay, loaded, known, disputed],
  );
  useLayoutEffect(keepFocus);

  const [notice, setNotice] = useState<{ text: string; undo?: () => boolean }>({ text: '' });
  /** Makes a change, with a way back for as long as it stands as it was made. */
  const decide = (text: string, change: Change) => {
    const written = update(change);
    setNotice({ text, undo: () => takeBack(viewer, written) });
  };

  const asOf = present ? {} : { asOf: day };
  const inspect = (loc: Loc) => {
    if (!('note' in loc)) return;
    void navigate(
      inspectHref({ vault: loc.vault, note: loc.note, line: loc.line_id, as_of: asOf.asOf }),
    );
  };
  const inspectLine = ({ original }: Followup) => {
    const { vault: of, note, line } = original;
    void navigate(inspectHref({ vault: of, note, line, as_of: asOf.asOf }));
  };

  return (
    <div className="flex flex-col gap-4">
      <div
        className={
          notice.text ? 'flex flex-wrap items-center gap-2 text-md text-fg-muted' : 'sr-only'
        }
      >
        <p role="status">{notice.text}</p>
        {notice.undo ? (
          <Button
            variant="ghost"
            onClick={() => {
              const undone = notice.undo?.();
              setNotice({
                text: undone ? 'Taken back.' : 'It was changed since then, and stays as it is.',
              });
            }}
          >
            Undo
          </Button>
        ) : null}
      </div>
      {answer.status === 'found' ? (
        <ConnectionCard
          key={answer.connection.suggestion.id}
          connection={answer.connection}
          readable={readable}
          {...asOf}
          onInspect={inspect}
          onReview={() => {
            if (onReview) onReview(answer.connection);
            else inspect(answer.connection.current.record.loc);
          }}
          onSnooze={() => {
            const until = addDays(today, SNOOZE_DAYS);
            decide(`Snoozed. The older line may come back from ${until}.`, (s) =>
              snooze(s, vault, answer.connection.older, until),
            );
          }}
          onDismiss={() => {
            decide('Dismissed. The older line is not offered again.', (s) =>
              dismiss(s, vault, answer.connection.older),
            );
          }}
          onLeaveOut={(what, path) => {
            decide(`Lines of ${path} are left out from now on.`, (s) =>
              setExcluded(s, vault, what, path, true),
            );
          }}
        />
      ) : present ? (
        <RediscoveryCard
          api={api}
          viewer={viewer}
          readable={readable}
          loaded={reading}
          error={error}
          exclusions={exclusions}
        />
      ) : null}
      <div>
        <Button
          aria-expanded={more}
          aria-controls={moreId}
          onClick={() => {
            setMore(!more);
          }}
        >
          Follow-ups, themes and gaps
        </Button>
        <div id={moreId} className={more ? 'mt-4 flex flex-col gap-4' : 'hidden'}>
          {more ? (
            <>
              {error === undefined ? null : (
                <p className="text-md text-fg-muted">
                  The project could not be read again. This is from the last reading.
                </p>
              )}
              {present ? null : (
                <p className="text-md text-fg-muted">
                  As of {day}, from the notes as they are now: lines written later are left out, and
                  lines edited or deleted since cannot be shown as they were.
                </p>
              )}
              <More
                loaded={loaded}
                viewer={viewer}
                readable={readable}
                day={day}
                leftOut={known}
                state={state}
                checklists={checklists}
                onReview={inspectLine}
                onResume={(item) => {
                  const { note, line } = item.original;
                  // The form that answers a question by a line that replaces it. The person
                  // writes and saves that line; opening it saves nothing.
                  const place = { vault, note, line_id: line };
                  // In a view of an earlier day it would open on the present.
                  if (!present || !requestCapture({ mode: 'correct', line: place })) {
                    inspectLine(item);
                  }
                }}
                onDismiss={(item) => {
                  decide('Dismissed until another line speaks to this question.', (s) =>
                    dismiss(s, vault, followupRef(item)),
                  );
                }}
              />
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
