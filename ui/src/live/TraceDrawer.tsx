// The Live Trace Drawer (design spec 8.6, 11, 13.8): a 40px handle when collapsed, a
// 320px role=log list when open. Newest at the bottom. Pause stops following; replay
// redraws recorded events 400ms apart (800ms after a write).

import { useEffect, useEffectEvent, useId, useRef, useState } from 'react';

import { Button } from '../components/Button';
import { Kbd } from '../components/Kbd';
import { EmptyState, LoadingState } from '../components/states';
import {
  agentName,
  agentTones,
  eventSummary,
  eventTime,
  handleLine,
  type AgentTone,
} from './format';
import { RequestComparison } from './RequestComparison';
import { RequestEvidence } from './RequestEvidence';
import type { LiveEvent } from './types';
import type { LiveTrace, TraceSession } from './useLiveTrace';

/**
 * The chooser's option for each session: its agent and start, with the date when it
 * is not today, and the end of its id when another option would read the same.
 */
function sessionLabels(sessions: readonly TraceSession[]): Map<string, string> {
  const today = new Date().toISOString().slice(0, 10);
  const base = new Map(
    sessions.map((session) => {
      const day = session.started.slice(0, 10);
      const when = day === today ? '' : `${day} `;
      return [session.id, `${session.agent} · from ${when}${eventTime(session.started)}`];
    }),
  );
  const seen = new Map<string, number>();
  for (const label of base.values()) seen.set(label, (seen.get(label) ?? 0) + 1);
  return new Map(
    [...base].map(([id, label]) => [
      id,
      (seen.get(label) ?? 0) > 1 ? `${label} · …${id.slice(-4)}` : label,
    ]),
  );
}

function LostState({ message, onRetry }: { message: string; onRetry: () => void }) {
  const lost = message === 'Live connection lost';
  return (
    <div
      role="alert"
      className="flex items-start gap-3 rounded-lg border border-danger bg-danger-soft p-4 text-md"
    >
      <div className="min-w-0 flex-1">
        <p className="font-medium text-fg">{lost ? 'Live connection lost' : message}</p>
        <p className="mt-1 text-fg-muted">
          {lost
            ? 'The trace will retry. The rest of the inspector stays usable.'
            : 'The rest of the inspector stays usable.'}
        </p>
      </div>
      <Button variant="secondary" onClick={onRetry} className="shrink-0">
        Try again
      </Button>
    </div>
  );
}

const TONE: Record<AgentTone, string> = {
  ai: 'bg-author-ai',
  human: 'bg-author-human',
  accent: 'bg-accent',
};

function StepRow({
  event,
  tone,
  selected,
  onSelect,
  inspecting,
  onInspect,
  children,
}: {
  event: LiveEvent;
  tone: AgentTone;
  selected: boolean;
  onSelect: (event: LiveEvent) => void;
  inspecting: boolean;
  onInspect: () => void;
  children: React.ReactNode;
}) {
  const name = agentName(event);
  const toolId = useId();
  return (
    <li>
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => {
            onSelect(event);
          }}
          aria-current={selected ? 'true' : undefined}
          className={`flex min-h-8 min-w-0 flex-1 items-baseline gap-3 rounded-md px-3 py-2 text-left text-md transition-colors duration-(--duration-fast) ${
            selected ? 'bg-accent-soft text-accent-soft-fg' : 'text-fg hover:bg-surface-2'
          }`}
        >
          <span aria-hidden="true" className={`mt-1 size-2 shrink-0 rounded-full ${TONE[tone]}`} />
          <span className="min-w-0 flex-1 truncate">
            <span className="font-medium">{name}</span>
            <span className="text-fg-muted"> {eventSummary(event)}</span>
          </span>
          <time className="shrink-0 text-xs text-fg-subtle tabular-nums" dateTime={event.t}>
            {eventTime(event.t)}
          </time>
        </button>
        <button
          type="button"
          aria-expanded={inspecting}
          aria-label={`Inspect request #${String(event.seq)}`}
          aria-describedby={toolId}
          className="min-h-8 rounded-md px-2 text-sm font-medium text-fg hover:bg-surface-2 aria-expanded:bg-accent-soft aria-expanded:text-accent-soft-fg"
          onClick={onInspect}
        >
          Inspect
          <span className="sr-only" id={toolId}>
            {event.tool}
          </span>
        </button>
      </div>
      {children}
    </li>
  );
}

// Object identity survives session changes but never aliases a reused sequence
// after a reset. Weak membership cannot keep an evicted query alive.
interface Comparison {
  viewerKey: string;
  first: WeakSet<LiveEvent>;
  second?: WeakSet<LiveEvent>;
}

export function TraceDrawer({
  trace,
  open,
  onOpenChange,
  onSelect,
  focusRequest = 0,
  verifying = false,
  check,
}: {
  trace: LiveTrace;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSelect: (event: LiveEvent) => void;
  /** Counts the requests to move focus into the open drawer (the palette's "Open trace drawer"). */
  focusRequest?: number;
  verifying?: boolean;
  check?: () => void;
}) {
  const titleId = useId();
  const panelId = `${titleId}-panel`;
  const handleRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const wasOpen = useRef(false);
  const [selected, setSelected] = useState<string | null>(null);
  // Keep at most one disclosure, tied to the actual visible call. A reset can
  // reuse both the session and the sequence number.
  const [inspected, setInspected] = useState<LiveEvent | null>(null);
  if (inspected && (!open || !trace.visible.includes(inspected))) setInspected(null);

  const chooser = useRef<HTMLSelectElement>(null);
  const [comparison, setComparison] = useState<Comparison | 'expired' | null>(null);
  const picks = comparison === 'expired' ? null : comparison;
  const first = picks && trace.listed.find((call) => picks.first.has(call));
  const second = picks?.second && trace.listed.find((call) => picks.second?.has(call));
  if (comparison && (!open || trace.replaying || (picks && picks.viewerKey !== trace.viewerKey))) {
    setComparison(null);
  } else if (picks && (!first || (picks.second && !second))) {
    setComparison('expired');
  }
  useEffect(() => {
    if (comparison === 'expired' && document.activeElement === document.body)
      chooser.current?.focus();
  }, [comparison]);

  function compare(event: LiveEvent) {
    check?.();
    setInspected(null);
    if (picks) {
      setComparison({ ...picks, second: new WeakSet([event]) });
    } else {
      setComparison({ viewerKey: trace.viewerKey, first: new WeakSet([event]) });
      chooser.current?.focus();
    }
  }

  useEffect(() => {
    const main = document.getElementById('main');
    if (!main) return;
    const inset = open ? '320px' : '40px';
    main.style.paddingBottom = inset;
    main.style.scrollPaddingBottom = inset;
    return () => {
      main.style.paddingBottom = '';
      main.style.scrollPaddingBottom = '';
    };
  }, [open]);

  useEffect(() => {
    if (open) {
      const active = document.activeElement;
      if (
        !opener.current &&
        active instanceof HTMLElement &&
        active !== document.body &&
        active.isConnected
      ) {
        opener.current = active;
      }
      panelRef.current?.focus();
    } else if (wasOpen.current) {
      const active = document.activeElement;
      const inside =
        active === document.body ||
        active === panelRef.current ||
        (panelRef.current !== null && active instanceof Node && panelRef.current.contains(active));
      if (inside) {
        const target = opener.current?.isConnected === true ? opener.current : handleRef.current;
        target?.focus();
      }
      opener.current = null;
    }
    wasOpen.current = open;
  }, [open]);

  // After the open effect above (keep this order): a request that opened the drawer finds
  // focus already in it. On a drawer already open, the control the palette gave focus
  // back to becomes the one Escape returns to (spec 7).
  useEffect(() => {
    if (focusRequest === 0) return;
    const panel = panelRef.current;
    const active = document.activeElement;
    // Focus already in the drawer keeps its place.
    if (!panel || (active instanceof Node && panel.contains(active))) return;
    if (active instanceof HTMLElement && active !== document.body && active.isConnected) {
      opener.current = active;
    }
    panel.focus();
  }, [focusRequest]);

  const followEnd = useEffectEvent(() => {
    const scroller = scrollerRef.current;
    if (scroller && !inspected && !second) scroller.scrollTop = scroller.scrollHeight;
  });
  useEffect(() => {
    if (open && !trace.paused && trace.visible.length > 0) followEnd();
  }, [open, trace.paused, trace.visible.length, trace.latest?.seq, second, verifying]);

  // Use the current list when the check finishes. Never capture a replay of old steps.
  const replayRequested = useRef(false);
  useEffect(() => {
    if (!open) replayRequested.current = false;
    if (!replayRequested.current || verifying) return;
    replayRequested.current = false;
    trace.replay();
  }, [trace, verifying, open]);

  // The checking state temporarily removes the Inspect button. Return keyboard
  // focus to it unless the user moved elsewhere in the meantime.
  useEffect(() => {
    if (inspected && !verifying && document.activeElement === document.body) {
      scrollerRef.current
        ?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]')
        ?.focus();
    }
  }, [inspected, verifying]);

  const latest = verifying ? undefined : trace.latest;
  const labels = sessionLabels(trace.sessions);
  const chosen =
    !verifying && trace.sessionChosen
      ? trace.sessions.find((session) => session.id === trace.session)
      : undefined;
  const connecting = trace.status === 'connecting' || trace.status === 'idle';
  const lost = trace.status === 'lost' || trace.status === 'denied';
  const checking = !verifying && trace.status === 'live' && trace.polling;
  // Every call seen, oldest first: an agent keeps its colour whichever session is shown,
  // and once its steps are pruned (spec 8.6).
  const [knownTones, setKnownTones] = useState<ReadonlyMap<string, AgentTone>>(() => new Map());
  const tones = agentTones(knownTones, trace.events);
  if (tones !== knownTones) setKnownTones(tones);

  return (
    <div
      className="fixed inset-x-0 bottom-0 z-20 border-t border-line bg-surface shadow-md md:start-60"
      data-trace-drawer={open ? 'open' : 'collapsed'}
    >
      <div className="sr-only" aria-live="polite">
        {!verifying && trace.announcement}
      </div>
      <div className="sr-only" aria-live="assertive">
        {!verifying && trace.assertive}
      </div>
      {open ? (
        <div
          ref={panelRef}
          id={panelId}
          tabIndex={-1}
          data-trace-panel=""
          className="flex h-80 flex-col outline-none"
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.preventDefault();
              onOpenChange(false);
            }
          }}
        >
          <div className="flex h-10 shrink-0 items-center gap-2 overflow-x-auto border-b border-line px-3 whitespace-nowrap">
            <h2 id={titleId} className="text-xs font-medium tracking-wide text-fg-muted uppercase">
              Trace
            </h2>
            {trace.paused ? (
              <span className="text-xs text-fg-muted">
                Paused
                {!verifying && trace.waiting > 0 ? ` · ${String(trace.waiting)} waiting` : ''}
              </span>
            ) : null}
            {trace.replaying ? <span className="text-xs text-fg-muted">Replaying</span> : null}
            {!verifying && trace.gap ? (
              <span className="text-xs text-warning">Some earlier steps may be missing</span>
            ) : !verifying && trace.limited ? (
              <span className="text-xs text-fg-muted">History limit reached</span>
            ) : null}
            <div className="ml-auto flex items-center gap-2">
              {/* Always there, even with no session, so a reset does not take focus out of the drawer. */}
              <label className="flex items-center gap-2 text-xs text-fg-muted">
                Session
                <select
                  ref={chooser}
                  className="h-8 max-w-[60vw] min-w-0 rounded-md border border-line-control bg-surface-2 px-2 text-sm text-fg sm:max-w-80"
                  onFocus={({ currentTarget }) => {
                    // Focus alone can leave the chooser clipped in the scrolling toolbar.
                    if (typeof currentTarget.scrollIntoView === 'function') {
                      currentTarget.scrollIntoView({ block: 'nearest', inline: 'nearest' });
                    }
                  }}
                  value={!verifying && trace.sessionChosen && trace.session ? trace.session : ''}
                  onChange={(event) => {
                    if (second || comparison === 'expired') setComparison(null);
                    check?.();
                    trace.setSession(event.target.value || null);
                  }}
                >
                  <option value="">Follow the latest</option>
                  {!verifying &&
                    trace.sessions.map((session) => (
                      <option key={session.id} value={session.id}>
                        {labels.get(session.id)}
                      </option>
                    ))}
                </select>
              </label>

              <label className="flex min-h-6 items-center gap-2 text-xs text-fg-muted">
                <input
                  type="checkbox"
                  className="size-6"
                  checked={trace.showOwn}
                  onChange={(event) => {
                    setComparison(null);
                    check?.();
                    trace.setShowOwn(event.target.checked);
                  }}
                />
                Show my own calls
              </label>
              <Button
                variant="ghost"
                className="h-8"
                aria-pressed={trace.paused}
                aria-label={trace.paused ? 'Resume the live trace' : 'Pause the live trace'}
                onClick={() => {
                  trace.setPaused(!trace.paused);
                }}
              >
                {trace.paused ? 'Resume' : 'Pause'}
              </Button>
              <Button
                variant="ghost"
                className="h-8"
                aria-label={trace.replaying ? 'Stop replay' : 'Replay this session'}
                onClick={() => {
                  if (trace.replaying) trace.stopReplay();
                  else if (check) {
                    check();
                    replayRequested.current = true;
                  } else trace.replay();
                }}
              >
                {trace.replaying ? 'Stop' : 'Replay'}
              </Button>
              <Button
                variant="ghost"
                className="h-8"
                onClick={() => {
                  onOpenChange(false);
                }}
              >
                Close
              </Button>
            </div>
          </div>
          {checking ? (
            <p className="shrink-0 px-3 py-1 text-sm text-fg-muted">
              Checking for new calls every second. Older calls may be missing from the saved
              history.
            </p>
          ) : null}
          {!verifying && first ? (
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-line px-3 text-sm text-fg">
              <p role="status">
                {second ? (
                  'Comparing two sessions'
                ) : (
                  <>Selected #{first.seq}. Inspect a request in another session.</>
                )}
              </p>
              <Button
                variant="ghost"
                className="shrink-0"
                onClick={() => {
                  setComparison(null);
                  chooser.current?.focus();
                }}
              >
                Clear comparison
              </Button>
            </div>
          ) : !verifying && comparison === 'expired' ? (
            <p role="status" className="px-3 py-1 text-sm text-fg-muted">
              Comparison cleared. A selected request is no longer visible.
            </p>
          ) : null}
          <div ref={scrollerRef} className="min-h-0 flex-1 overflow-y-auto px-2 py-2">
            {verifying ? (
              <div role="log" aria-live="off" aria-label="Live trace" aria-busy="true">
                <LoadingState label="Checking trace access" />
              </div>
            ) : first && second ? (
              <RequestComparison
                a={first.seq < second.seq ? first : second}
                b={first.seq < second.seq ? second : first}
                trace={trace}
                labels={labels}
              />
            ) : connecting && trace.visible.length === 0 ? (
              <LoadingState label="Connecting to live activity" />
            ) : lost && trace.visible.length === 0 ? (
              <LostState
                message={trace.lostMessage}
                onRetry={() => {
                  check?.();
                  trace.retry();
                }}
              />
            ) : trace.visible.length === 0 ? (
              <EmptyState
                title={
                  trace.session
                    ? 'No steps in this session.'
                    : 'No calls yet. Live firing starts when an agent uses this memory.'
                }
              />
            ) : (
              <div role="log" aria-live="off" aria-label="Live trace">
                <ol className="flex flex-col">
                  {trace.visible.map((event) => {
                    const key = `${event.session}-${String(event.seq)}`;
                    return (
                      <StepRow
                        key={key}
                        event={event}
                        tone={tones.get(agentName(event)) ?? 'ai'}
                        selected={selected === key}
                        inspecting={inspected === event}
                        onInspect={() => {
                          if (inspected !== event) check?.();
                          setInspected(inspected === event ? null : event);
                        }}
                        onSelect={(next) => {
                          setSelected(`${next.session}-${String(next.seq)}`);
                          onSelect(next);
                        }}
                      >
                        {inspected === event ? (
                          <RequestEvidence event={event} trace={trace}>
                            {!trace.replaying && first?.session !== event.session ? (
                              <Button variant="secondary" onClick={() => compare(event)}>
                                {first
                                  ? `Compare with #${String(first.seq)}`
                                  : 'Compare across sessions'}
                              </Button>
                            ) : null}
                          </RequestEvidence>
                        ) : null}
                      </StepRow>
                    );
                  })}
                </ol>
              </div>
            )}
            {!verifying && lost && trace.visible.length > 0 ? (
              <div className="p-2">
                <LostState
                  message={trace.lostMessage}
                  onRetry={() => {
                    check?.();
                    trace.retry();
                  }}
                />
              </div>
            ) : null}
          </div>
        </div>
      ) : (
        <button
          ref={handleRef}
          type="button"
          className="flex h-10 w-full items-center gap-3 px-4 text-left text-md text-fg hover:bg-surface-2"
          aria-expanded={false}
          aria-controls={panelId}
          onClick={() => {
            opener.current = handleRef.current;
            onOpenChange(true);
          }}
        >
          <span className="text-xs font-medium tracking-wide text-fg-muted uppercase">Trace</span>
          {chosen ? (
            // The choice outlives the open drawer: say so, as it holds the atlas too.
            <span className="shrink-0 rounded-sm bg-accent-soft px-2 text-xs text-accent-soft-fg">
              {chosen.agent} session
            </span>
          ) : null}
          <span className="min-w-0 flex-1 truncate text-fg-muted">
            {checking ? 'Checking every second · ' : null}
            {verifying
              ? 'Checking trace access'
              : latest
                ? handleLine(latest)
                : connecting
                  ? 'Connecting to live activity'
                  : lost
                    ? trace.lostMessage
                    : 'No calls yet. Live firing starts when an agent uses this memory.'}
          </span>
          <span className="hidden items-center gap-1 sm:flex">
            <Kbd>t</Kbd>
          </span>
        </button>
      )}
    </div>
  );
}
