// The review inbox's write (design spec 8.4 and 8.5). Opening an action opens a write
// session, drafts the line through POST /api/review/draft in that session, and keeps
// the checksum the person is shown. Confirming evidence posts accept, correct or
// dismiss in the same session. The server appends through note_append, as the
// signed-in person, #stated. Cancel ends the session. A session the server may have
// ended (five minutes idle, or a write whose answer was lost) is opened again and the
// line drafted again in it before the write, as the composer does.

import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import type { AppendResult, CorrectionDraft } from '../api/generated';
import { useApi, useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { ErrorState, LoadingState } from '../components/states';
import { destinationVisible, draftOwner } from '../compose/access';
import type { TriageDraft } from '../compose/capture-request';
import { useWriteTransport } from '../compose/transport';
import { SESSION_REFRESH_MS } from '../compose/useComposer';
import { useOverlay } from '../keyboard/useOverlay';
import { pointerText } from '../provenance';

export type TriageKind = TriageDraft['action'];
type ReviewItem = TriageDraft['item'];

const ROUTE = {
  endorse: 'review_accept',
  replace: 'review_correct',
  dismiss: 'review_dismiss',
} as const;

function titleOf(kind: TriageKind, item: ReviewItem, label: string): string {
  if (kind === 'endorse') return `Endorse line ${item.line_id}`;
  if (kind === 'dismiss') return `Dismiss line ${item.line_id}`;
  return `${label} line ${item.line_id}`;
}

function startingText(kind: TriageKind, item: ReviewItem, draft: CorrectionDraft): string {
  if (kind === 'replace') return draft.text;
  const pointer = `[[${draft.title}#^${draft.line_id}]]`;
  const verb = kind === 'dismiss' ? 'Dismissed' : 'Accepted';
  // A drifted anchor is the old commit. Prefilling it would enable Append and then
  // the server would refuse the write. The person confirms the current anchor.
  const anchors =
    item.kind !== 'drift' && draft.anchors.length > 0 ? ` ${draft.anchors.join(' ')}` : '';
  return `${verb} ${pointer}${anchors}`;
}

const MAX_TEXT = 2000;

const EVIDENCE = {
  unsourced: 'Unsourced',
  source: 'Source',
  anchor: 'Anchor in the text',
} as const;

const STALE = 'The note changed since this draft. Your text is kept; submit again.';

function asApiError(error: unknown): ApiError {
  return error instanceof ApiError ? error : new ApiError(0, 'internal', String(error));
}

function hasEvidence(
  text: string,
  source: string,
  unsourced: string,
  mode: 'source' | 'unsourced' | 'anchor',
): boolean {
  if (mode === 'anchor') return /code:\/\//.test(text);
  if (mode === 'source') return source.trim() !== '';
  return unsourced.trim() !== '';
}

interface TriageProps {
  restored?: TriageDraft;
  item: ReviewItem;
  kind: TriageKind;
  label: string;
  onCancel: () => void;
  onDone: (result: AppendResult, title: string) => void;
}

export function TriageDialog(props: TriageProps) {
  const [attempt, setAttempt] = useState(0);
  return <TriageForm key={attempt} {...props} retry={() => setAttempt((n) => n + 1)} />;
}

function TriageForm({
  item,
  kind,
  label,
  onCancel,
  onDone,
  restored,
  retry,
}: TriageProps & { retry: () => void }) {
  const api = useApi();
  const signed = useReadySession();
  const { activeCaptureRef } = useSession();
  const recoveryRoot = destinationVisible(signed, item.vault) && signed.rootId;
  const transport = useWriteTransport();
  const id = useId();
  const [draft, setDraft] = useState<CorrectionDraft | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [text, setText] = useState('');
  const [mode, setMode] = useState<TriageDraft['mode']>(restored?.mode ?? 'unsourced');
  const [source, setSource] = useState(restored?.source ?? '');
  const [picked, setPicked] = useState<string[]>([]);
  const [unsourced, setUnsourced] = useState(restored?.unsourced ?? '');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const [focusSaveError, setFocusSaveError] = useState(0);
  const [writeSession, setWriteSession] = useState<string | undefined>();
  const [sessionReady, setSessionReady] = useState(false);
  const finished = useRef(false);
  const sessionRef = useRef<string | undefined>(undefined);
  const textRef = useRef<HTMLTextAreaElement>(null);
  const didFocusDraft = useRef(false);
  const saveErrorRef = useRef<HTMLDivElement>(null);
  // When the last call in the write session ended: the server counts idleness from it.
  const usedAt = useRef(0);
  const epoch = useRef(0);
  useOverlay(true);

  // Keep the previous inputs even during a second interruption while redrafting.
  useLayoutEffect(() => {
    if (!activeCaptureRef) return;
    let kept: TriageDraft | 'unavailable' | undefined = restored;
    if (draft) {
      const initialMode = item.kind === 'drift' || draft.anchors.length ? 'anchor' : 'unsourced';
      if (
        !restored &&
        !saving &&
        !saveError &&
        !source &&
        !unsourced &&
        !picked.length &&
        mode === initialMode &&
        text === startingText(kind, item, draft)
      )
        return;
      const { vault, note, line_id, provenance } = item;
      kept = recoveryRoot
        ? {
            kind: 'triage',
            action: kind,
            owner: draftOwner(signed),
            rootId: recoveryRoot,
            vault,
            item: { kind: item.kind, vault, note, line_id, provenance },
            noteTitle: draft.title,
            text,
            mode,
            source,
            unsourced,
            picked: [...new Set([...(restored?.picked ?? []), ...picked])],
          }
        : 'unavailable';
    }
    if (!kept) return;
    activeCaptureRef.current = kept;
    return () => {
      if (activeCaptureRef.current === kept) activeCaptureRef.current = null;
    };
  }, [
    activeCaptureRef,
    recoveryRoot,
    signed,
    item,
    kind,
    draft,
    restored,
    saving,
    saveError,
    text,
    mode,
    source,
    unsourced,
    picked,
  ]);

  const showSaveError = (error: ApiError) => {
    setSaveError(
      error.code === 'network'
        ? new ApiError(
            0,
            'network',
            activeCaptureRef && recoveryRoot
              ? 'Your draft is kept in this tab. Check the note before appending again.'
              : 'Copy your text now. Signing in again will discard this draft. Check the note before appending again.',
          )
        : error,
    );
    setFocusSaveError((n) => n + 1);
  };

  useEffect(() => {
    if (!draft || didFocusDraft.current) return;
    didFocusDraft.current = true;
    textRef.current?.focus();
  }, [draft]);

  useEffect(() => {
    if (focusSaveError === 0) return;
    saveErrorRef.current?.focus();
    saveErrorRef.current?.scrollIntoView({ block: 'nearest' });
  }, [focusSaveError]);

  // A write session of this review. StrictMode remounts close a late open.
  useEffect(() => {
    const mine = ++epoch.current;
    let live = true;
    transport.open().then(
      (opened) => {
        if (!live || epoch.current !== mine) {
          void transport.close(opened);
          return;
        }
        sessionRef.current = opened;
        setWriteSession(opened);
        setSessionReady(true);
      },
      (error: unknown) => {
        if (!live || epoch.current !== mine) return;
        setLoadError(
          error instanceof ApiError ? error : new ApiError(0, 'internal', String(error)),
        );
        setSessionReady(true);
      },
    );
    return () => {
      live = false;
      epoch.current += 1;
      const opened = sessionRef.current;
      sessionRef.current = undefined;
      if (opened && !finished.current) void transport.close(opened);
    };
  }, [api, transport]);

  // The first draft, once the session is open. A session opened again by submit keeps
  // the person's text, so this runs once.
  useEffect(() => {
    if (!sessionReady || loadError) return;
    const controller = new AbortController();
    const session = sessionRef.current;
    const options = session
      ? { signal: controller.signal, session }
      : { signal: controller.signal };
    api
      .post('review_draft', { vault: item.vault, note: item.note, line_id: item.line_id }, options)
      .then(
        (next) => {
          if (controller.signal.aborted) return;
          usedAt.current = Date.now();
          setDraft(next);
          if (restored) {
            const pointer = pointerText(restored.noteTitle, item.line_id);
            setText(restored.text.replaceAll(pointer, () => pointerText(next.title, item.line_id)));
          } else {
            setText(startingText(kind, item, next));
            if (item.kind === 'drift' || next.anchors.length > 0) setMode('anchor');
          }
        },
        (error: unknown) => {
          if (!controller.signal.aborted) setLoadError(error as ApiError);
        },
      );
    return () => {
      controller.abort();
    };
  }, [api, item, kind, sessionReady, loadError, restored]);

  const sourceReady = mode !== 'source' || picked.length > 0 || source.trim() !== '';
  const ready =
    draft !== null &&
    sessionReady &&
    writeSession !== undefined &&
    text.trim() !== '' &&
    text.length <= MAX_TEXT &&
    (mode === 'source' ? sourceReady : hasEvidence(text, source, unsourced, mode));
  const reason = !sessionReady
    ? 'Opening a write session…'
    : !draft
      ? 'The draft is still loading.'
      : text.trim() === ''
        ? 'The line needs text.'
        : text.length > MAX_TEXT
          ? 'The line is longer than 2,000 characters.'
          : 'Confirm a source, a code:// anchor, or an unsourced marker.';

  const redraft = (session: string) =>
    api.post(
      'review_draft',
      { vault: item.vault, note: item.note, line_id: item.line_id },
      { session },
    );

  // Ends the session this dialog holds and opens another. Undefined when the dialog
  // closed meanwhile; the late session is then ended too.
  const reopen = async (): Promise<string | undefined> => {
    const mine = epoch.current;
    const old = sessionRef.current;
    sessionRef.current = undefined;
    if (old) void transport.close(old);
    const opened = await transport.open();
    if (epoch.current !== mine) {
      void transport.close(opened);
      return undefined;
    }
    sessionRef.current = opened;
    setWriteSession(opened);
    return opened;
  };

  // A new draft that keeps the person's text, with why they must submit again.
  const kept = (next: CorrectionDraft, problem: ApiError, message: string) => {
    setDraft(next);
    setSaving(false);
    showSaveError(new ApiError(problem.status, problem.code, message, problem.body, problem.field));
  };

  const submit = async () => {
    if (!draft || !ready || saving) return;
    // Escape can close the dialog during any wait, including the write itself.
    // Only the dialog that submitted may recover the session or report success.
    const mine = epoch.current;
    const closed = () => epoch.current !== mine;
    if (saveErrorRef.current?.contains(document.activeElement)) {
      textRef.current?.focus();
    }
    setSaving(true);
    setSaveError(null);
    let current = draft;
    let session = sessionRef.current;
    try {
      if (session === undefined || Date.now() - usedAt.current > SESSION_REFRESH_MS) {
        session = await reopen();
        if (session === undefined || closed()) return;
        const next = await redraft(session);
        if (closed()) return;
        usedAt.current = Date.now();
        if (next.expected_checksum !== current.expected_checksum) {
          kept(next, new ApiError(409, 'stale_checksum', ''), STALE);
          return;
        }
        current = next;
      }
    } catch (error) {
      if (closed()) return;
      setSaving(false);
      showSaveError(asApiError(error));
      return;
    }
    const body = {
      vault: item.vault,
      note: item.note,
      line_id: item.line_id,
      expected_checksum: current.expected_checksum,
      text,
      ...(mode === 'source'
        ? {
            sources: [
              ...picked.map((title) => ({ title })),
              ...(source.trim() !== '' && !picked.includes(source.trim())
                ? [{ title: source.trim() }]
                : []),
            ],
          }
        : {}),
      ...(mode === 'unsourced' ? { unsourced: unsourced.trim() } : {}),
    };
    let result: AppendResult;
    try {
      result = await api.post(ROUTE[kind], body, { session });
    } catch (error) {
      if (closed()) return;
      const problem = asApiError(error);
      // A write whose answer was lost may have landed, and ends its session: the next
      // submit opens another and drafts again, which shows a changed note as stale.
      usedAt.current = problem.code === 'network' ? 0 : Date.now();
      if (problem.code !== 'stale_checksum' && problem.code !== 'not_found') {
        setSaving(false);
        showSaveError(problem);
        return;
      }
      // Spec 8.4: reload the draft, keep the person's text, and ask them to submit again.
      // not_found after a draft is a session the server ended: open another first.
      try {
        if (problem.code === 'not_found') {
          session = await reopen();
          if (session === undefined || closed()) return;
        }
        const next = await redraft(session);
        if (closed()) return;
        usedAt.current = Date.now();
        kept(
          next,
          problem,
          problem.code === 'stale_checksum'
            ? STALE
            : 'The write session had ended. Your text is kept; submit again.',
        );
      } catch (reload) {
        if (closed()) return;
        setSaving(false);
        showSaveError(asApiError(reload));
      }
      return;
    }
    if (closed()) return;
    finished.current = true;
    setSaving(false);
    onDone(result, current.title);
  };

  const identity = (
    <div className="text-md text-fg-muted">
      <p>
        Writing as <span className="font-mono text-mono text-fg">{signed.caller.actor}</span>
        <span className="ml-2 inline-flex min-h-6 items-center rounded-sm border border-line px-2 text-sm">
          trust {signed.caller.identity_trust}
        </span>
      </p>
      {signed.caller.identity_trust === 'local' ? (
        <p className="mt-1 text-sm">
          This server applies that identity to what you write; it does not prove it.
        </p>
      ) : null}
      <p className="mt-2 text-sm">
        The line is appended as #stated. The original line stays in the note.
      </p>
    </div>
  );

  return (
    <Dialog title={titleOf(kind, item, label)} onClose={onCancel} width="max-w-[640px]">
      {draft ? (
        <form
          className="flex min-h-0 flex-1 flex-col [@media(max-height:360px)]:flex-none"
          onSubmit={(event) => {
            event.preventDefault();
            void submit();
          }}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              // A key held down must not answer a refreshed draft nobody has read yet.
              if (!event.repeat) void submit();
            }
          }}
        >
          <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-2 pb-4 [@media(max-height:360px)]:flex-none [@media(max-height:360px)]:overflow-visible">
            {identity}
            {restored ? (
              <p role="status" className="text-md break-words text-fg">
                Draft restored. Check the line and evidence again. If you tried to append, check
                whether the line was written before appending again.
                {restored.picked.length
                  ? ` Confirm original sources again: ${restored.picked.join(', ')}.`
                  : ''}
              </p>
            ) : null}
            {item.kind === 'drift' ? (
              <p className="text-sm text-fg-muted">
                This line has a drifted anchor. Confirm the current code:// anchors in the text
                before you append.
              </p>
            ) : null}
            <label
              className="flex flex-col gap-1 text-sm font-medium text-fg"
              htmlFor={`${id}-text`}
            >
              Text
              <textarea
                ref={textRef}
                id={`${id}-text`}
                className="min-h-28 rounded-md border border-line-control bg-surface px-3 py-2 text-md font-normal text-fg"
                value={text}
                aria-invalid={text.length > MAX_TEXT || undefined}
                readOnly={saving}
                onChange={(event) => {
                  setText(event.target.value);
                }}
              />
            </label>
            <fieldset className="flex min-w-0 flex-col gap-2">
              <legend className="text-sm font-medium text-fg">Evidence</legend>
              <p className="text-sm text-fg-muted">
                Sources from the original line are offered unchecked. Confirm the evidence you mean.
              </p>
              {draft.offered_sources.map((entry) => (
                <label key={entry.title} className="flex items-center gap-2 text-md text-fg">
                  <input
                    type="checkbox"
                    checked={picked.includes(entry.title)}
                    onChange={() => {
                      setMode('source');
                      setPicked((prev) =>
                        prev.includes(entry.title)
                          ? prev.filter((title) => title !== entry.title)
                          : [...prev, entry.title],
                      );
                    }}
                  />
                  {entry.title}
                </label>
              ))}
              {(['unsourced', 'source', 'anchor'] as const).map((value) => (
                <label key={value} className="flex items-center gap-2 text-md text-fg">
                  <input
                    type="radio"
                    name={`${id}-evidence`}
                    checked={mode === value}
                    onChange={() => {
                      setMode(value);
                    }}
                  />
                  {EVIDENCE[value]}
                </label>
              ))}
              {mode === 'unsourced' ? (
                <label
                  className="flex flex-col gap-1 text-sm font-medium text-fg"
                  htmlFor={`${id}-where`}
                >
                  Where the owner stated it
                  <input
                    id={`${id}-where`}
                    className="min-h-9 rounded-md border border-line-control bg-surface px-3 py-1 text-md font-normal"
                    value={unsourced}
                    onChange={(event) => {
                      setUnsourced(event.target.value);
                    }}
                  />
                </label>
              ) : null}
              {mode === 'source' ? (
                <label
                  className="flex flex-col gap-1 text-sm font-medium text-fg"
                  htmlFor={`${id}-source`}
                >
                  Source title
                  <input
                    id={`${id}-source`}
                    className="min-h-9 rounded-md border border-line-control bg-surface px-3 py-1 text-md font-normal"
                    value={source}
                    onChange={(event) => {
                      setSource(event.target.value);
                    }}
                    placeholder={draft.offered_sources[0]?.title ?? ''}
                  />
                </label>
              ) : null}
            </fieldset>
            {saveError ? (
              <div ref={saveErrorRef} tabIndex={-1}>
                <ErrorState error={saveError} />
              </div>
            ) : null}
          </div>
          <div className="flex shrink-0 flex-wrap items-center justify-end gap-x-3 gap-y-2 border-t border-line px-6 py-4">
            {!ready ? (
              <p className="mr-auto text-sm text-fg-muted" id={`${id}-reason`}>
                {reason}
              </p>
            ) : null}
            <div className="flex items-center gap-2">
              <Button type="button" onClick={onCancel}>
                Cancel
              </Button>
              <Button
                type="submit"
                variant="primary"
                aria-disabled={!ready || saving || undefined}
                aria-busy={saving || undefined}
                aria-describedby={!ready ? `${id}-reason` : undefined}
                onClick={(event) => {
                  // The second click of a double click must not confirm a refreshed stale draft.
                  if (event.detail > 1) event.preventDefault();
                }}
              >
                {saving ? 'Appending…' : 'Append'}
              </Button>
            </div>
          </div>
        </form>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col [@media(max-height:360px)]:flex-none">
          <div
            role="region"
            aria-label="Review draft"
            tabIndex={0}
            className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-2 pb-4 [@media(max-height:360px)]:flex-none [@media(max-height:360px)]:overflow-visible"
          >
            {identity}
            {loadError && restored ? (
              <>
                <ErrorState error={loadError} onRetry={retry} />
                <section aria-label="Recovered draft" className="break-words whitespace-pre-wrap">
                  <p>Your unsaved draft</p>
                  <p>{restored.text}</p>
                  <p>Evidence: {EVIDENCE[restored.mode]}</p>
                  {restored.unsourced ? <p>Where stated: {restored.unsourced}</p> : null}
                  {restored.source ? <p>Source title: {restored.source}</p> : null}
                  {restored.picked.length ? (
                    <p>Original sources: {restored.picked.join(', ')}</p>
                  ) : null}
                </section>
              </>
            ) : loadError ? (
              <ErrorState error={loadError} />
            ) : (
              <LoadingState label="Drafting the review" lines={4} />
            )}
          </div>
          <div className="flex shrink-0 justify-end border-t border-line px-6 py-4">
            <Button type="button" onClick={onCancel}>
              Cancel
            </Button>
          </div>
        </div>
      )}
    </Dialog>
  );
}
