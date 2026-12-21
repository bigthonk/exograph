// One note in the inspector (design spec 8.3, 8.4, wireframe 13.4): the note on the
// left, the lineage of the selected line on the right, the time-travel bar under both.

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { Link as RouterLink, useSearchParams } from 'react-router';

import type { AppendResult, Loc, NoteLoc } from '../api/generated';
import { useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Kbd } from '../components/Kbd';
import { EmptyState, ErrorState, LoadingState } from '../components/states';
import { InspectorIcon, LockIcon } from '../components/icons';
import { useCharacterKeys } from '../keyboard/useCharacterKeys';
import {
  LineagePanel,
  buildNote,
  holdsOn,
  inspectHref,
  isComposeKind,
  isDefect,
  replacementAction,
  shortChecksum,
  type ComposeKind,
  type ComposeRequest,
  type NoteRow,
} from '../provenance';
import { AsOfBar } from './AsOfBar';
import { ComposerHost } from './ComposerHost';
import { writeGate, type WriteGate } from './gate';
import { optionId, provisionalId, type ProvisionalRow } from './ids';
import { LineList } from './LineList';
import { noteTicks } from './ticks';
import { useNote } from './useNote';

/** How long the page waits for the index to list an appended line (spec 8.4). */
export const INDEX_WAIT_MS = 15_000;
/** How often it re-reads while waiting: never faster than once a second (spec 12). */
export const INDEX_POLL_MS = 1_000;

type Observation = Extract<NoteRow, { kind: 'observation' }>;

interface Pending {
  ids: string[];
  /** For a replacement: the line it supersedes. */
  replaced: string | undefined;
  text: string[] | undefined;
  timedOut: boolean;
}

function isNoteLoc(loc: Loc): loc is NoteLoc {
  return 'note' in loc;
}

// ---- the action bar ----

function ActionButton({
  gate,
  label,
  shortcut,
  onClick,
  reasonId,
  variant = 'secondary',
}: {
  gate: WriteGate;
  label: string;
  shortcut: string;
  onClick: () => void;
  reasonId: string;
  variant?: 'primary' | 'secondary';
}) {
  const disabled = !gate.open;
  return (
    <Button
      variant={variant}
      aria-disabled={disabled || undefined}
      aria-describedby={disabled ? reasonId : undefined}
      aria-keyshortcuts={shortcut}
      onClick={() => {
        if (!disabled) onClick();
      }}
      className={
        disabled
          ? 'cursor-not-allowed border-line-control bg-surface-2 text-fg-subtle hover:bg-surface-2'
          : ''
      }
    >
      {label}
      <Kbd>{shortcut}</Kbd>
    </Button>
  );
}

function GateReason({ gate, id }: { gate: WriteGate; id: string }) {
  if (gate.open || gate.hidden) return null;
  return (
    <p id={id} className="flex items-start gap-2 text-sm text-fg-muted">
      <LockIcon size={14} className="mt-1 shrink-0" />
      {gate.reason}
    </p>
  );
}

// ---- the page ----

export function NoteInspector({
  note: notePath,
  vault,
  asOf,
}: {
  note: string;
  vault: string | undefined;
  asOf: string | undefined;
}) {
  const session = useReadySession();
  const [params, setParams] = useSearchParams();
  const lineParam = params.get('line') ?? undefined;
  const composeParam = params.get('compose');
  const compose: ComposeKind | undefined = isComposeKind(composeParam) ? composeParam : undefined;

  const query = useNote({ note: notePath, vault });
  const note = useMemo(() => buildNote(query.reads), [query.reads]);
  const allRows = useMemo(() => note?.rows ?? [], [note]);
  // At a past date, the lines valid on it; relations are current (spec 8.1).
  const rows = useMemo(
    () => (asOf ? allRows.filter((r) => r.kind === 'relation' || holdsOn(r.line, asOf)) : allRows),
    [allRows, asOf],
  );
  const observations = useMemo(
    () => rows.filter((r): r is Observation => r.kind === 'observation'),
    [rows],
  );

  // The bar's ticks are the dates of every line of the note, whatever date is shown.
  const ticks = useMemo(
    () => noteTicks(allRows.flatMap((r) => (r.kind === 'observation' ? [r.line] : []))),
    [allRows],
  );
  // When a line of this note starts to hold, so a row viewed as of a day is marked
  // replaced only once its replacement had started.
  const startOf = useMemo(() => {
    const starts = new Map<string, string>();
    for (const r of allRows) {
      if (r.kind === 'observation' && r.line.loc.line_id && r.line.valid) {
        starts.set(
          `${r.line.loc.vault}\n${r.line.loc.note}\n${r.line.loc.line_id}`,
          r.line.valid.from,
        );
      }
    }
    return (loc: NoteLoc) => starts.get(`${loc.vault}\n${loc.note}\n${loc.line_id ?? ''}`);
  }, [allRows]);

  // The address always names the note's vault once it is known, and its path (spec 2).
  const knownVault = note?.vault;
  const knownPath = note?.path;
  useEffect(() => {
    if (!knownVault || !knownPath || (vault === knownVault && notePath === knownPath)) return;
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.set('vault', knownVault);
        next.set('note', knownPath);
        return next;
      },
      { replace: true },
    );
  }, [knownVault, knownPath, vault, notePath, setParams]);

  // ---- selection ----
  const [selectedNumber, setSelectedNumber] = useState<number | undefined>(undefined);
  const [pending, setPending] = useState<Pending | undefined>(undefined);
  const [activeProvisional, setActiveProvisional] = useState<string | undefined>(undefined);
  const selected: Observation | undefined =
    observations.find((o) => o.number === selectedNumber && o.line.loc.line_id === lineParam) ??
    observations.find((o) => o.line.loc.line_id === lineParam);
  const listRef = useRef<HTMLUListElement>(null);

  const update = useCallback(
    (change: (next: URLSearchParams) => void, replace = false) => {
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          change(next);
          return next;
        },
        { replace },
      );
    },
    [setParams],
  );

  const select = useCallback(
    (number: number) => {
      const row = observations.find((o) => o.number === number);
      if (!row) return;
      setSelectedNumber(number);
      setActiveProvisional(undefined);
      update((next) => {
        if (row.line.loc.line_id) next.set('line', row.line.loc.line_id);
        else next.delete('line');
      }, true);
      document.getElementById(optionId(number))?.scrollIntoView({ block: 'nearest' });
    },
    [observations, update],
  );

  const step = (delta: 1 | -1) => {
    if (observations.length === 0) return;
    const at = selected ? observations.indexOf(selected) : -1;
    const next =
      at < 0
        ? delta > 0
          ? observations[0]
          : observations[observations.length - 1]
        : observations[Math.min(Math.max(at + delta, 0), observations.length - 1)];
    if (next) select(next.number);
    listRef.current?.focus({ preventScroll: true });
  };

  // ---- writes ----
  const gate = writeGate(session, note?.vault ?? vault, asOf);
  const reasonId = useId();
  const [announcement, setAnnouncement] = useState('');

  const openComposer = (kind: ComposeKind) => {
    if (!gate.open || !note) return;
    if (kind !== 'new' && !selected) return;
    update((next) => {
      next.set('compose', kind);
    });
  };

  const request: ComposeRequest | undefined =
    compose && note && gate.open && (compose === 'new' || selected)
      ? {
          kind: compose,
          vault: note.vault ?? vault ?? '',
          note: note.path,
          title: note.title,
          checksum: note.checksum,
          ...(compose !== 'new' && selected ? { line: selected.line, raw: selected.raw } : {}),
        }
      : undefined;

  const closeComposer = useCallback(() => {
    update((next) => {
      next.delete('compose');
    }, true);
  }, [update]);

  const appended = (result: AppendResult) => {
    const ids = result.written.map((w) => w.line_id);
    setPending({
      ids,
      replaced: compose === 'replace' ? selected?.line.loc.line_id : undefined,
      text: result.text,
      timedOut: false,
    });
    setActiveProvisional(ids[0]);
    setAnnouncement(
      `Appended ${ids.length === 1 ? '1 line' : `${String(ids.length)} lines`} to ${note?.title ?? result.note}.`,
    );
    closeComposer();
    query.reload();
  };

  // Caught up: every appended line is listed, and a replaced line names its replacement.
  const listedIds = new Set(observations.map((o) => o.line.loc.line_id));
  const caughtUp =
    pending !== undefined &&
    pending.ids.every((id) => listedIds.has(id)) &&
    (pending.replaced === undefined ||
      observations.some(
        (o) =>
          o.line.loc.line_id === pending.replaced &&
          (o.line.superseded_by ?? []).some((s) => s.line_id && pending.ids.includes(s.line_id)),
      ));
  if (pending && caughtUp) {
    setPending(undefined);
    const first = observations.find((o) => o.line.loc.line_id === pending.ids[0]);
    if (first) {
      setSelectedNumber(first.number);
      setActiveProvisional(undefined);
      update((next) => {
        if (first.line.loc.line_id) next.set('line', first.line.loc.line_id);
      }, true);
    }
  }

  const waiting = pending !== undefined && !pending.timedOut;
  const { reload } = query;
  useEffect(() => {
    if (!waiting) return;
    const poll = window.setInterval(reload, INDEX_POLL_MS);
    const stop = window.setTimeout(() => {
      setPending((p) => (p ? { ...p, timedOut: true } : p));
    }, INDEX_WAIT_MS);
    return () => {
      window.clearInterval(poll);
      window.clearTimeout(stop);
    };
  }, [waiting, reload]);

  // After an append, the provisional row takes the focus (spec 7).
  useEffect(() => {
    if (activeProvisional === undefined) return;
    listRef.current?.focus();
    document.getElementById(provisionalId(activeProvisional))?.scrollIntoView({ block: 'nearest' });
  }, [activeProvisional]);

  const provisional: ProvisionalRow[] = pending
    ? pending.ids
        .map((id, i) => ({ line_id: id, text: pending.text?.[i] }))
        .filter((p) => !listedIds.has(p.line_id))
    : [];
  const supersedingFor = new Set(pending?.replaced ? [pending.replaced] : []);

  // ---- keys (spec 6) ----
  useCharacterKeys(
    compose
      ? {}
      : {
          j: () => {
            step(1);
          },
          k: () => {
            step(-1);
          },
          c: () => {
            openComposer('replace');
          },
          s: () => {
            openComposer('replace');
          },
          e: () => {
            openComposer('endorse');
          },
          n: () => {
            openComposer('new');
          },
        },
  );

  // The scrubber never covers a focused control (spec 7).
  useEffect(() => {
    const main = document.getElementById('main');
    if (!main) return;
    const before = main.style.scrollPaddingBottom;
    main.style.scrollPaddingBottom = '64px';
    return () => {
      main.style.scrollPaddingBottom = before;
    };
  }, []);

  const setAsOf = (next: string | undefined) => {
    update((params) => {
      if (next) params.set('as_of', next);
      else params.delete('as_of');
      params.delete('compose');
    });
  };

  // ---- render ----
  const live = (
    <div aria-live="polite" className="sr-only">
      {announcement}
    </div>
  );

  if (query.error && query.reads.length === 0) {
    return (
      <>
        <NoteError
          error={query.error}
          asOf={asOf}
          onRetry={query.reload}
          onNow={() => setAsOf(undefined)}
        />
        {live}
      </>
    );
  }
  if (!note) {
    return (
      <div className="rounded-lg border border-line bg-surface p-6">
        <LoadingState label="Loading the note" lines={6} />
      </div>
    );
  }

  const counts = {
    lines: observations.length,
    relations: rows.length - observations.length,
    stated: observations.filter((o) => o.line.provenance === 'stated').length,
    inferred: observations.filter((o) => o.line.provenance === 'inferred').length,
    hunch: observations.filter((o) => o.line.provenance === 'hunch').length,
    defects: observations.filter((o) => isDefect(o.line)).length,
  };

  return (
    <div className="flex flex-col">
      {asOf ? (
        <div
          role="status"
          className="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-warning bg-warning-soft px-4 py-3 text-md text-fg"
        >
          <span>
            Viewing lines valid on <span className="font-medium tabular-nums">{asOf}</span>. Writes
            are off.
          </span>
          <Button variant="secondary" className="h-8" onClick={() => setAsOf(undefined)}>
            Return to Now
          </Button>
        </div>
      ) : null}
      {query.error ? (
        <div className="mb-4">
          <ErrorState error={query.error} onRetry={query.reload} />
        </div>
      ) : null}

      <div className="grid min-w-0 items-start gap-6 min-[1100px]:grid-cols-[minmax(0,1fr)_minmax(360px,440px)]">
        {/* The note */}
        <section
          aria-labelledby="inspector-note-title"
          className="min-w-0 rounded-lg border border-line bg-surface shadow-sm"
        >
          <header className="flex flex-wrap items-start justify-between gap-4 border-b border-line p-4">
            <div className="min-w-0">
              <h2 id="inspector-note-title" className="text-lg break-words text-fg">
                {note.title}
              </h2>
              <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
                {note.vault ? <span className="font-medium text-fg">{note.vault}</span> : null}
                <span className="font-mono text-mono break-all">{note.path}</span>
                <span className="font-mono text-mono" title={note.checksum}>
                  {shortChecksum(note.checksum)}
                </span>
              </p>
              <p className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-sm text-fg-muted tabular-nums">
                <span>{counts.lines === 1 ? '1 line' : `${String(counts.lines)} lines`}</span>
                {counts.relations > 0 ? (
                  <span>
                    {counts.relations === 1
                      ? '1 relation'
                      : `${String(counts.relations)} relations`}
                  </span>
                ) : null}
                {counts.stated > 0 ? (
                  <span className="text-prov-stated">{counts.stated} stated</span>
                ) : null}
                {counts.inferred > 0 ? (
                  <span className="text-prov-inferred">{counts.inferred} inferred</span>
                ) : null}
                {counts.hunch > 0 ? (
                  <span className="text-prov-hunch">{counts.hunch} hunch</span>
                ) : null}
                {counts.defects > 0 ? (
                  <span className="text-warning">
                    {counts.defects === 1 ? '1 defect' : `${String(counts.defects)} defects`}
                  </span>
                ) : null}
              </p>
            </div>
            {gate.open || !gate.hidden ? (
              <div className="flex flex-col items-end gap-2">
                <ActionButton
                  gate={gate}
                  label="New observation"
                  shortcut="n"
                  reasonId={`${reasonId}-note`}
                  onClick={() => {
                    openComposer('new');
                  }}
                />
                <GateReason gate={gate} id={`${reasonId}-note`} />
              </div>
            ) : null}
          </header>

          <div className="p-3">
            {rows.length === 0 && provisional.length === 0 ? (
              <EmptyState icon={<InspectorIcon size={22} />} title="No lines here">
                {asOf
                  ? `No line of this note is valid on ${asOf}.`
                  : 'This note has no observation or relation lines yet.'}
              </EmptyState>
            ) : (
              <LineList
                onClear={() => {
                  setSelectedNumber(undefined);
                  update((next) => {
                    next.delete('line');
                  }, true);
                }}
                listRef={listRef}
                title={note.title}
                rows={rows}
                selected={selected?.number}
                onSelect={select}
                provisional={provisional}
                activeProvisional={activeProvisional}
                supersedingFor={supersedingFor}
                asOf={asOf}
                startOf={startOf}
              />
            )}
            {pending?.timedOut ? (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface-2 px-4 py-3 text-md text-fg-muted">
                <span>
                  The index has not listed the new line yet. It is written; it will appear once
                  indexed.
                </span>
                <Button
                  variant="secondary"
                  onClick={() => {
                    setPending((p) => (p ? { ...p, timedOut: false } : p));
                    query.reload();
                  }}
                >
                  Retry
                </Button>
              </div>
            ) : null}
            {query.continuing ? (
              <div className="mt-3 flex items-center justify-between gap-3 text-md text-fg-muted">
                <LoadingState label="Loading more of the note" lines={1} />
                <Button variant="ghost" onClick={query.stop}>
                  Stop
                </Button>
              </div>
            ) : null}
            {query.paused ? (
              <div className="mt-3 flex flex-wrap items-center justify-between gap-3 rounded-md border border-line bg-surface-2 px-4 py-3 text-md text-fg-muted">
                <span className="tabular-nums">
                  The note goes on from line {query.paused.next[0]}.
                </span>
                <Button variant="secondary" onClick={query.resume}>
                  Load the rest
                </Button>
              </div>
            ) : null}
          </div>
        </section>

        {/* The lineage of the selected line */}
        <aside
          aria-label="Lineage"
          className="min-w-0 rounded-lg border border-line bg-surface p-4 shadow-sm min-[1100px]:sticky min-[1100px]:top-6 min-[1100px]:max-h-[calc(100dvh-160px)] min-[1100px]:overflow-y-auto"
        >
          {selected ? (
            <div className="flex flex-col gap-6">
              <header className="flex flex-col gap-3">
                <h2 className="text-lg text-fg">
                  Line{' '}
                  <span className="font-mono">
                    {selected.line.loc.line_id ?? `at ${String(selected.number)}`}
                  </span>
                </h2>
                {gate.open || !gate.hidden ? (
                  <div className="flex flex-col gap-2">
                    <div className="flex flex-wrap gap-2">
                      <ActionButton
                        gate={gate}
                        variant="primary"
                        label={replacementAction(selected.line.provenance)}
                        shortcut="c"
                        reasonId={`${reasonId}-line`}
                        onClick={() => {
                          openComposer('replace');
                        }}
                      />
                      <ActionButton
                        gate={gate}
                        label="Endorse"
                        shortcut="e"
                        reasonId={`${reasonId}-line`}
                        onClick={() => {
                          openComposer('endorse');
                        }}
                      />
                    </div>
                    <GateReason gate={gate} id={`${reasonId}-line`} />
                  </div>
                ) : null}
              </header>
              <LineagePanel line={selected.line} raw={selected.raw} asOf={asOf} />
            </div>
          ) : activeProvisional ? (
            <p className="text-md text-fg-muted">
              This line is written and waits for the index. Its lineage appears once it is listed.
            </p>
          ) : lineParam ? (
            <div className="flex flex-col gap-2">
              <p className="text-md text-fg">
                Line <span className="font-mono">{lineParam}</span> is not in this note
                {asOf ? ` on ${asOf}` : ''}.
              </p>
              <p className="text-md text-fg-muted">
                Select a line to see who wrote it, on what evidence, and what replaced it.
              </p>
            </div>
          ) : (
            <p className="text-md text-fg-muted">
              Select a line to see who wrote it, on what evidence, and what replaced it.
            </p>
          )}
        </aside>
      </div>

      <AsOfBar ticks={ticks} asOf={asOf} onChange={setAsOf} />

      {request ? (
        <ComposerHost request={request} onDone={appended} onCancel={closeComposer} />
      ) : null}
      {live}
    </div>
  );
}

// ---- errors (spec 9) ----

function NoteError({
  error,
  asOf,
  onRetry,
  onNow,
}: {
  error: NonNullable<ReturnType<typeof useNote>['error']>;
  asOf: string | undefined;
  onRetry: () => void;
  onNow: () => void;
}) {
  if (error.code === 'not_found') {
    return (
      <div className="rounded-lg border border-line bg-surface">
        <EmptyState
          icon={<InspectorIcon size={22} />}
          title="That note is not in a vault you can read."
          action={
            <RouterLink
              to="/search"
              className="inline-flex h-9 items-center rounded-md border border-line-control bg-surface px-3 text-md font-medium text-fg hover:bg-surface-2"
            >
              Open Search
            </RouterLink>
          }
        >
          It may have moved, or it may be in a vault your identity does not reach.
        </EmptyState>
      </div>
    );
  }
  if (error.code === 'ambiguous') {
    const candidates = (error.body?.error.candidates ?? []).filter(isNoteLoc);
    return (
      <section
        aria-labelledby="inspector-ambiguous"
        className="rounded-lg border border-line bg-surface p-6"
      >
        <h2 id="inspector-ambiguous" className="text-lg text-fg">
          More than one note has this name
        </h2>
        <p className="mt-1 text-md text-fg-muted">{error.message} Pick one:</p>
        <ul className="mt-4 flex flex-col gap-2">
          {candidates.map((c) => (
            <li key={`${c.vault}/${c.note}`}>
              <RouterLink
                to={inspectHref({ vault: c.vault, note: c.note, as_of: asOf })}
                className="flex flex-wrap items-baseline gap-3 rounded-md border border-line px-4 py-3 hover:bg-surface-2"
              >
                <span className="font-medium text-accent">{c.vault}</span>{' '}
                <span className="font-mono text-mono text-fg">{c.note}</span>
              </RouterLink>
            </li>
          ))}
        </ul>
      </section>
    );
  }
  if (error.code === 'invalid_argument' && asOf) {
    return (
      <div className="flex flex-col gap-3">
        <ErrorState error={error} />
        <div>
          <Button variant="secondary" onClick={onNow}>
            Return to Now
          </Button>
        </div>
      </div>
    );
  }
  const retry =
    error.code === 'not_indexed' ||
    error.code === 'network' ||
    error.status >= 500 ||
    error.status === 429;
  return <ErrorState error={error} {...(retry ? { onRetry } : {})} />;
}
