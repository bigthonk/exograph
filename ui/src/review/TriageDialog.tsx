// The review inbox's write (design spec 8.4 and 8.5). Opening an action drafts the
// line through POST /api/review/draft, which keeps the checksum the person is shown.
// Confirming evidence posts accept, correct or dismiss. The server appends through
// note_append, as the signed-in person, #stated. When the client can open a write
// session, the draft and the write carry it as Exograph-Session; until those routes
// land, the call goes without one.

import { useEffect, useId, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import type { AppendResult, CorrectionDraft, ReviewItem } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { ErrorState, LoadingState } from '../components/states';
import { useWriteTransport } from '../compose/transport';
import { useOverlay } from '../keyboard/useOverlay';

export type TriageKind = 'endorse' | 'replace' | 'dismiss';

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

function startingText(kind: TriageKind, draft: CorrectionDraft): string {
  if (kind === 'replace') return draft.text;
  const pointer = `[[${draft.title}#^${draft.line_id}]]`;
  const verb = kind === 'dismiss' ? 'Dismissed' : 'Accepted';
  const anchors = draft.anchors.length > 0 ? ` ${draft.anchors.join(' ')}` : '';
  return `${verb} ${pointer}${anchors}`;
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

function canOpenSession(api: object): boolean {
  return typeof (api as { openSession?: unknown }).openSession === 'function';
}

export function TriageDialog({
  item,
  kind,
  label,
  onCancel,
  onDone,
}: {
  item: ReviewItem;
  kind: TriageKind;
  label: string;
  onCancel: () => void;
  onDone: (result: AppendResult, title: string) => void;
}) {
  const api = useApi();
  const signed = useReadySession();
  const transport = useWriteTransport();
  const id = useId();
  const [draft, setDraft] = useState<CorrectionDraft | null>(null);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [text, setText] = useState('');
  const [mode, setMode] = useState<'source' | 'unsourced' | 'anchor'>('unsourced');
  const [source, setSource] = useState('');
  const [unsourced, setUnsourced] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const [writeSession, setWriteSession] = useState<string | undefined>();
  const [sessionReady, setSessionReady] = useState(!canOpenSession(api));
  const finished = useRef(false);
  const sessionRef = useRef<string | undefined>(undefined);
  const epoch = useRef(0);
  useOverlay(true);

  // A write session, when the client can open one. StrictMode remounts close a late open.
  useEffect(() => {
    if (!canOpenSession(api)) return;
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

  useEffect(() => {
    if (!sessionReady || loadError) return;
    const controller = new AbortController();
    const options = writeSession
      ? { signal: controller.signal, session: writeSession }
      : { signal: controller.signal };
    api
      .post('review_draft', { vault: item.vault, note: item.note, line_id: item.line_id }, options)
      .then(
        (next) => {
          if (controller.signal.aborted) return;
          setDraft(next);
          setText(startingText(kind, next));
          if (next.anchors.length > 0) setMode('anchor');
        },
        (error: unknown) => {
          if (!controller.signal.aborted) setLoadError(error as ApiError);
        },
      );
    return () => {
      controller.abort();
    };
  }, [api, item.vault, item.note, item.line_id, kind, sessionReady, writeSession, loadError]);

  const ready =
    draft !== null &&
    sessionReady &&
    hasEvidence(text, source, unsourced, mode) &&
    text.trim() !== '';
  const reason = !sessionReady
    ? 'Opening a write session…'
    : !draft
      ? 'The draft is still loading.'
      : text.trim() === ''
        ? 'The line needs text.'
        : 'Confirm a source, a code:// anchor, or an unsourced marker.';

  const submit = () => {
    if (!draft || !ready || saving) return;
    setSaving(true);
    setSaveError(null);
    const body = {
      vault: item.vault,
      note: item.note,
      line_id: item.line_id,
      expected_checksum: draft.expected_checksum,
      text,
      ...(mode === 'source' ? { sources: [{ title: source.trim() }] } : {}),
      ...(mode === 'unsourced' ? { unsourced: unsourced.trim() } : {}),
    };
    const posted = writeSession
      ? api.post(ROUTE[kind], body, { session: writeSession })
      : api.post(ROUTE[kind], body);
    posted.then(
      (result) => {
        finished.current = true;
        setSaving(false);
        onDone(result, draft.title);
      },
      (error: unknown) => {
        setSaving(false);
        setSaveError(error as ApiError);
      },
    );
  };

  return (
    <Dialog title={titleOf(kind, item, label)} onClose={onCancel} width="max-w-[640px]">
      <div className="mb-4 text-md text-fg-muted">
        <p>
          Writing as <span className="font-mono text-mono text-fg">{signed.caller.actor}</span>
          <span className="ml-2 inline-flex h-6 items-center rounded-sm border border-line px-2 text-sm">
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
      {loadError ? <ErrorState error={loadError} /> : null}
      {!draft && !loadError ? <LoadingState label="Drafting the review" lines={4} /> : null}
      {draft ? (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            submit();
          }}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
              event.preventDefault();
              submit();
            }
          }}
        >
          {item.kind === 'drift' ? (
            <p className="text-sm text-fg-muted">
              This line has a drifted anchor. Confirm the current code:// anchors in the text before
              you append.
            </p>
          ) : null}
          <label className="flex flex-col gap-1 text-sm font-medium text-fg" htmlFor={`${id}-text`}>
            Text
            <textarea
              id={`${id}-text`}
              className="min-h-28 rounded-md border border-line-control bg-surface px-3 py-2 text-md font-normal text-fg"
              value={text}
              onChange={(event) => {
                setText(event.target.value);
              }}
            />
          </label>
          <fieldset className="flex flex-col gap-2">
            <legend className="text-sm font-medium text-fg">Evidence</legend>
            <p className="text-sm text-fg-muted">
              Sources from the original line are offered unchecked. Confirm the evidence you mean.
            </p>
            {draft.offered_sources.length > 0 ? (
              <p className="text-sm text-fg-muted">
                Offered: {draft.offered_sources.map((entry) => entry.title).join(', ')}
              </p>
            ) : null}
            {(
              [
                ['unsourced', 'Unsourced'],
                ['source', 'Source'],
                ['anchor', 'Anchor in the text'],
              ] as const
            ).map(([value, name]) => (
              <label key={value} className="flex items-center gap-2 text-md text-fg">
                <input
                  type="radio"
                  name={`${id}-evidence`}
                  checked={mode === value}
                  onChange={() => {
                    setMode(value);
                  }}
                />
                {name}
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
                  className="h-9 rounded-md border border-line-control bg-surface px-3 text-md font-normal"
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
                  className="h-9 rounded-md border border-line-control bg-surface px-3 text-md font-normal"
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
            <ErrorState
              error={
                saveError.code === 'stale_checksum'
                  ? new ApiError(
                      saveError.status,
                      saveError.code,
                      'The note changed since this draft. Cancel, open the action again, and submit the new draft.',
                      saveError.body,
                      saveError.field,
                    )
                  : saveError
              }
            />
          ) : null}
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button type="button" onClick={onCancel}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              aria-disabled={!ready || saving || undefined}
              aria-busy={saving || undefined}
            >
              {saving ? 'Appending…' : 'Append'}
            </Button>
          </div>
          {!ready ? (
            <p className="text-sm text-fg-muted" id={`${id}-reason`}>
              {reason}
            </p>
          ) : null}
        </form>
      ) : (
        <div className="mt-4 flex justify-end">
          <Button type="button" onClick={onCancel}>
            Cancel
          </Button>
        </div>
      )}
    </Dialog>
  );
}
