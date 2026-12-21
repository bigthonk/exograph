// The review inbox's write (design spec 8.4 and 8.5). Opening an action opens a write
// session, drafts the line through POST /api/review/draft in that session, and keeps
// the checksum the person is shown. Confirming evidence posts accept, correct or
// dismiss in the same session. The server appends through note_append, as the
// signed-in person, #stated. Cancel ends the session.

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
  const [picked, setPicked] = useState<string[]>([]);
  const [unsourced, setUnsourced] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<ApiError | null>(null);
  const [writeSession, setWriteSession] = useState<string | undefined>();
  const [sessionReady, setSessionReady] = useState(false);
  const finished = useRef(false);
  const sessionRef = useRef<string | undefined>(undefined);
  const epoch = useRef(0);
  useOverlay(true);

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
          setText(startingText(kind, item, next));
          if (item.kind === 'drift' || next.anchors.length > 0) setMode('anchor');
        },
        (error: unknown) => {
          if (!controller.signal.aborted) setLoadError(error as ApiError);
        },
      );
    return () => {
      controller.abort();
    };
  }, [api, item, kind, sessionReady, writeSession, loadError]);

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
    if (!writeSession) return;
    const posted = api.post(ROUTE[kind], body, { session: writeSession });
    posted.then(
      (result) => {
        finished.current = true;
        setSaving(false);
        onDone(result, draft.title);
      },
      (error: unknown) => {
        const problem =
          error instanceof ApiError ? error : new ApiError(0, 'internal', String(error));
        if (problem.code !== 'stale_checksum') {
          setSaving(false);
          setSaveError(problem);
          return;
        }
        // Spec 8.4: reload the draft, keep the person's text, and ask them to submit again.
        const options = writeSession ? { session: writeSession } : undefined;
        api
          .post(
            'review_draft',
            { vault: item.vault, note: item.note, line_id: item.line_id },
            options,
          )
          .then(
            (next) => {
              setDraft(next);
              setSaving(false);
              setSaveError(
                new ApiError(
                  problem.status,
                  problem.code,
                  'The note changed since this draft. Your text is kept; submit again.',
                  problem.body,
                  problem.field,
                ),
              );
            },
            (reload: unknown) => {
              setSaving(false);
              setSaveError(
                reload instanceof ApiError ? reload : new ApiError(0, 'internal', String(reload)),
              );
            },
          );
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
              aria-invalid={text.length > MAX_TEXT || undefined}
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
          {saveError ? <ErrorState error={saveError} /> : null}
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
