// The composer (design spec 8.4, wireframes 13.5, 13.14 and 13.17): the one form the UI
// writes with. It appends a single `#stated` observation as the signed-in person, in a
// write session of its own, and never offers another provenance, a raw editor, or a
// stamp. Correct and Supersede are the same write, a `[supersedes]` line in the original
// line's note; Endorse is an `[endorsed]` line there; New observation picks its vault,
// note and category. The host (the inspector, the review inbox) decides when a composer
// is offered and gets the `note_append` answer back through `onDone`.

import {
  useEffect,
  useId,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from 'react';

import { useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { Kbd } from '../components/Kbd';
import { modKeyLabel } from '../components/keys';
import { REASON_NOT_A_PERSON, writeGate } from '../inspector/gate';
import { useOverlay } from '../keyboard/useOverlay';
import type { ComposeRequest, ComposerProps } from '../provenance';
import {
  AuthorChip,
  CategoryTag,
  LineText,
  ProvenanceChip,
  composeDraft,
  composeTitle,
  parseLine,
  pointerText,
} from '../provenance';
import { DecisionCheck } from './DecisionCheck';
import type { ComposerDraft } from './capture-request';
import {
  hasSourceEdits,
  restoreSources,
  serializeSources,
  unconfirmedOriginalSources,
} from './saved-sources';
import {
  MAX_TEXT,
  anchorsIn,
  blankSource,
  checkDraft,
  missingEvidence,
  previewLine,
  targetOf,
  textLength,
  type Draft,
  type DraftField,
  type DraftProblem,
  type DraftSource,
  type EvidenceMode,
} from './draft';
import { SaveCheck } from './SaveCheck';
import { StaleComparison } from './StaleComparison';
import { readingText, useComposer, type NoteState, type ServerProblem } from './useComposer';
import { destinationVisible, draftOwner } from './access';
import { useVaultSources } from './useVaultSources';

/** Categories offered for a new observation; any lowercase word is accepted. */
const CATEGORIES = ['fact', 'decision', 'rule', 'status', 'risk', 'question', 'idea', 'note'];

const INPUT =
  'min-h-9 w-full min-w-0 rounded-md border border-line-control bg-surface-2 px-3 py-1 text-md text-fg placeholder:text-fg-subtle disabled:text-fg-subtle aria-invalid:border-danger';
const LABEL = 'pt-2 text-sm font-medium text-fg-muted';

function FieldError({ id, problems }: { id: string; problems: readonly DraftProblem[] }) {
  if (problems.length === 0) return null;
  return (
    <ul id={id} className="mt-1 flex flex-col gap-1 text-sm text-danger">
      {problems.map((p, i) => (
        <li key={i}>{p.message}</li>
      ))}
    </ul>
  );
}

/** One labelled row of the form: the label on the left, the control and its notes on the right. */
function Row({
  label,
  htmlFor,
  children,
}: {
  label: ReactNode;
  htmlFor?: string;
  children: ReactNode;
}) {
  return (
    <>
      {htmlFor ? (
        <label htmlFor={htmlFor} className={LABEL}>
          {label}
        </label>
      ) : (
        <span className={LABEL}>{label}</span>
      )}
      <div className="min-w-0">{children}</div>
    </>
  );
}

function noteStatus(note: NoteState, draft: Draft): ReactNode {
  if (draft.kind !== 'new') return null;
  // The path changed since the last answer: that answer is about another note.
  if (draft.noteMode === 'unknown' && draft.note.trim() !== '' && note.state !== 'idle') {
    return 'Checking whether this note exists…';
  }
  switch (note.state) {
    case 'checking':
      return note.of === undefined ? 'Checking whether this note exists…' : readingText(note);
    case 'existing':
      return (
        <>
          Appends to <span className="font-medium text-fg">{note.title}</span>.
        </>
      );
    case 'create':
      return 'No note at this path yet: appending creates it. Give it a title.';
    case 'failed':
      return (
        <span className="text-danger">
          The note could not be read whole: {note.problem.message}
        </span>
      );
    default:
      return 'Enter the note’s path in the vault.';
  }
}

function startWithComposer(request: ComposeRequest, restored?: ComposerDraft) {
  if (!restored) return (draft: Draft) => draft;
  return (draft: Draft): Draft => {
    let text = restored.text;
    const lineId = request.kind === 'new' ? undefined : request.line?.loc.line_id;
    if (lineId && restored.noteTitle && restored.noteTitle !== request.title) {
      const oldPointer = pointerText(restored.noteTitle, lineId);
      const newPointer = pointerText(request.title, lineId);
      text = text.replaceAll(oldPointer, () => newPointer);
    }
    return {
      ...draft,
      vault: request.kind === 'new' ? restored.vault : draft.vault,
      note: request.kind === 'new' ? restored.note : draft.note,
      title: request.kind === 'new' ? restored.title : draft.title,
      type: request.kind === 'new' ? restored.type : draft.type,
      category: request.kind === 'new' ? restored.category : draft.category,
      text,
      evidence: restored.evidence,
      sources: restoreSources(draft.sources, restored.sources),
      unsourced: restored.unsourced,
      date: restored.date,
      effectiveFrom: restored.effectiveFrom,
      effectiveTo: restored.effectiveTo,
    };
  };
}

export function Composer(
  props: ComposerProps & {
    initialDraft?: ComposerDraft | undefined;
    asOf?: string | undefined;
  },
) {
  const owner = draftOwner(useReadySession());
  const { suppressUrlComposer } = useSession();
  const [openedAs] = useState(owner);
  const { onCancel } = props;
  useEffect(() => {
    if (openedAs !== owner) onCancel();
  }, [openedAs, owner, onCancel]);
  if (!props.initialDraft && suppressUrlComposer) return null;
  return openedAs === owner ? <DraftForm {...props} /> : null;
}

function DraftForm({
  request,
  initialDraft: restored,
  asOf,
  onDone,
  onCancel,
}: ComposerProps & {
  initialDraft?: ComposerDraft | undefined;
  asOf?: string | undefined;
}) {
  // The frame's keys stay quiet while the composer is open; a `g` chord would drop the draft.
  useOverlay(true);
  const session = useReadySession();
  const { activeCaptureRef, activeUrlComposerRef } = useSession();
  const [recovered] = useState(!!restored);
  const priorSources = restored?.sources;
  const priorOriginals = unconfirmedOriginalSources(priorSources);
  const composer = useComposer(request, startWithComposer(request, restored));
  const { draft, setDraft, phase, note, openProblem, writeProblem } = composer;
  const sources = useVaultSources(draft.vault);
  const base = useId();
  const id = (field: string) => `${base}-${field}`;
  const textRef = useRef<HTMLTextAreaElement>(null);
  const noteRef = useRef<HTMLInputElement>(null);
  const summaryRef = useRef<HTMLDivElement>(null);
  const [attempted, setAttempted] = useState(false);
  const [focusSummary, setFocusSummary] = useState(0);
  // Chosen once: the dialog moves focus again whenever this changes.
  const [firstField] = useState(() =>
    request.kind === 'new' && request.note === '' ? noteRef : textRef,
  );

  const line = request.kind === 'new' ? undefined : request.line;
  const original = request.raw === undefined ? undefined : parseLine(request.raw);
  // A pointer names its line by the note's title, as the note has it now.
  const [noteName, setNoteName] = useState(request.title);
  const target = useMemo(() => targetOf({ ...request, title: noteName }), [request, noteName]);
  const lineId = line?.loc.line_id;
  const baseText = useMemo(
    () => composeDraft({ ...request, title: noteName }),
    [request, noteName],
  );
  const baseEvidence: EvidenceMode =
    request.kind !== 'new' && (line?.sources.length ?? 0) > 0
      ? 'sources'
      : anchorsIn(baseText).length > 0
        ? 'anchors'
        : 'sources';
  useLayoutEffect(() => {
    if (!activeUrlComposerRef || recovered) return;
    activeUrlComposerRef.current = true;
    return () => {
      activeUrlComposerRef.current = false;
    };
  }, [activeUrlComposerRef, recovered]);
  useLayoutEffect(() => {
    if (
      !activeCaptureRef ||
      !session.rootId ||
      phase === 'done' ||
      !destinationVisible(session, draft.vault)
    )
      return;
    if (request.kind !== 'new' && !lineId) return;
    const dirty =
      recovered ||
      attempted ||
      draft.text !== baseText ||
      draft.evidence !== baseEvidence ||
      draft.unsourced !== '' ||
      hasSourceEdits(draft.sources) ||
      draft.date !== '' ||
      draft.effectiveFrom !== '' ||
      draft.effectiveTo !== '' ||
      (request.kind === 'new' &&
        (draft.vault !== request.vault ||
          draft.note !== request.note ||
          draft.title !== '' ||
          draft.type !== '' ||
          draft.category !== ''));
    if (!dirty) return;
    activeCaptureRef.current = {
      kind: 'composer',
      compose: request.kind,
      rootId: session.rootId,
      owner: draftOwner(session),
      vault: draft.vault,
      note: draft.note,
      ...(lineId ? { line: { vault: request.vault, note: request.note, line_id: lineId } } : {}),
      ...(request.kind !== 'new' ? { noteTitle: noteName } : {}),
      title: draft.title,
      type: draft.type,
      category: draft.category,
      text: draft.text,
      evidence: draft.evidence,
      sources: serializeSources(draft.sources, priorSources),
      unsourced: draft.unsourced,
      date: draft.date,
      effectiveFrom: draft.effectiveFrom,
      effectiveTo: draft.effectiveTo,
    };
    return () => {
      activeCaptureRef.current = null;
    };
  }, [
    activeCaptureRef,
    session,
    phase,
    draft,
    request,
    lineId,
    noteName,
    baseText,
    baseEvidence,
    priorSources,
    recovered,
    attempted,
  ]);
  const problems = useMemo(() => checkDraft(draft, target), [draft, target]);
  const shown = attempted ? problems : [];
  const missing = missingEvidence(draft);
  const anchors = anchorsIn(draft.text);
  const writable = session.vaults.write;

  useEffect(() => {
    if (focusSummary > 0) summaryRef.current?.focus();
  }, [focusSummary]);

  if (request.kind !== 'new' && note.state === 'existing' && note.title !== noteName) {
    setNoteName(note.title);
  }
  const pointed = useRef(target);
  useEffect(() => {
    const before = pointed.current;
    if (!before || !target || phase === 'appending') return;
    pointed.current = target;
    const [old, now] = [before, target].map((t) => pointerText(t.title, t.lineId));
    if (old === undefined || now === undefined || old === now) return;
    setDraft((d) => ({ ...d, text: d.text.replaceAll(old, () => now) }));
  }, [target, phase, setDraft]);

  // A new observation looks its note up again once the person stops typing the path.
  const looked = useRef({ vault: draft.vault, note: draft.note });
  const { checkNote } = composer;
  useEffect(() => {
    if (draft.kind !== 'new') return;
    if (looked.current.vault === draft.vault && looked.current.note === draft.note) return;
    looked.current = { vault: draft.vault, note: draft.note };
    const timer = window.setTimeout(checkNote, 400);
    return () => {
      window.clearTimeout(timer);
    };
  }, [draft.kind, draft.vault, draft.note, checkNote]);

  const of = (field: DraftField) => shown.filter((p) => p.field === field);
  const serverField = writeProblem?.field;
  const invalid = (field: DraftField) => of(field).length > 0 || serverField === field;
  const describedBy = (field: DraftField, ...more: string[]) =>
    [invalid(field) ? id(`${field}-error`) : '', ...more].filter(Boolean).join(' ') || undefined;
  const serverNote = (field: DraftField) =>
    serverField === field && writeProblem ? (
      <p className="mt-1 text-sm text-danger">{writeProblem.message}</p>
    ) : null;

  // Nothing is appended while the write gate is closed (e.g. a past as_of date), or
  // before the target note was read to its end: until then Append is off.
  const gate =
    draft.kind === 'new' && draft.vault === '' && !asOf
      ? ({ open: true } as const)
      : writeGate(session, draft.vault, asOf);
  const closed = gate.open ? undefined : gate.hidden ? REASON_NOT_A_PERSON : gate.reason;
  const mayWrite = useRef(gate.open);
  useLayoutEffect(() => {
    mayWrite.current = gate.open;
  }, [gate.open]);
  const reading = readingText(note);
  const gone = note.state === 'existing' && note.gone;
  const unread = 'Nothing can be appended until the whole note was read.';
  const blocked =
    composer.decision.blocked ??
    closed ??
    reading ??
    (phase === 'opening'
      ? 'Opening a write session…'
      : openProblem
        ? `${unread} Try again above.`
        : note.state === 'failed'
          ? `${unread} Check it again above.`
          : gone
            ? 'The line is not in its note any more. Find it again.'
            : missing);

  const cancel = () => {
    if (composer.cancel()) onCancel();
  };

  // Set before the first await, so a double click or a second Cmd+Enter sends nothing.
  const sending = useRef(false);
  const submit = async () => {
    if (
      composer.decision.blocked ||
      closed !== undefined ||
      phase !== 'ready' ||
      sending.current ||
      reading !== undefined ||
      gone
    )
      return;
    setAttempted(true);
    if (openProblem || problems.length > 0) {
      setFocusSummary((n) => n + 1);
      return;
    }
    sending.current = true;
    try {
      const result = await composer.submit(() => mayWrite.current);
      if (result) onDone(result);
      else setFocusSummary((n) => n + 1);
    } finally {
      sending.current = false;
    }
  };

  const keyDown = (event: KeyboardEvent<HTMLFormElement>) => {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      // A key held down must not answer a comparison nobody has read yet.
      if (!event.repeat) void submit();
    }
  };

  const setField = <K extends keyof Draft>(key: K, value: Draft[K]) => {
    setDraft((d) => ({ ...d, [key]: value }));
  };
  const setSource = (key: string, change: Partial<DraftSource>) => {
    setDraft((d) => ({
      ...d,
      sources: d.sources.map((s) => (s.key === key ? { ...s, ...change } : s)),
    }));
  };

  const summary: { headline: string; items: { field: DraftField; message: string }[] } | null =
    openProblem
      ? { headline: writeProblem?.summary ?? openProblem.summary, items: [] }
      : writeProblem
        ? {
            headline: writeProblem.summary,
            items: [
              ...(writeProblem.field
                ? [{ field: writeProblem.field, message: writeProblem.message }]
                : []),
              ...shown,
            ],
          }
        : shown.length > 0
          ? {
              headline:
                shown.length === 1
                  ? 'Fix one thing before appending:'
                  : `Fix ${String(shown.length)} things before appending:`,
              items: shown,
            }
          : null;
  const problem: ServerProblem | undefined = openProblem ?? writeProblem;

  return (
    <Dialog
      title={composeTitle(request)}
      onClose={cancel}
      width="max-w-[640px]"
      initialFocus={firstField}
    >
      <form
        inert={composer.decision.comparing}
        noValidate
        aria-label={composeTitle(request)}
        className="flex min-h-0 flex-1 flex-col"
        onKeyDown={keyDown}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-2 pb-4">
          <div className="text-md text-fg-muted">
            <p>
              Writing as <span className="font-mono text-mono text-fg">{session.caller.actor}</span>
              <span className="ml-2 inline-flex min-h-6 items-center rounded-sm border border-line px-2 text-sm">
                trust {session.caller.identity_trust}
              </span>
            </p>
            {session.caller.identity_trust === 'local' ? (
              <p className="mt-1 text-sm">
                This server applies that identity to what you write; it does not prove it.
              </p>
            ) : null}
          </div>

          {recovered ? (
            <p role="status" className="text-md text-fg">
              Draft restored. Check the destination and evidence again.
              {priorOriginals
                ? ` Confirm previously checked original sources again: ${priorOriginals}.`
                : ''}{' '}
              If you tried to save, check whether the memory was written before saving again.
            </p>
          ) : null}

          {summary ? (
            <div
              ref={summaryRef}
              role="alert"
              tabIndex={-1}
              className="rounded-lg border border-danger bg-danger-soft p-4 text-md"
            >
              <p className="font-medium text-fg">{summary.headline}</p>
              {openProblem && openProblem.summary !== summary.headline ? (
                <p className="mt-2 text-fg">{openProblem.summary}</p>
              ) : null}
              {summary.items.length > 0 ? (
                <ul className="mt-2 flex list-disc flex-col gap-1 ps-5 text-fg">
                  {summary.items.map((item, i) => (
                    <li key={i}>
                      <a
                        href={`#${id(item.field)}`}
                        className="text-danger underline underline-offset-2"
                        onClick={(event) => {
                          event.preventDefault();
                          document.getElementById(id(item.field))?.focus();
                        }}
                      >
                        {item.message}
                      </a>
                    </li>
                  ))}
                </ul>
              ) : null}
              {problem && !problem.field ? (
                <p className="mt-2 break-words text-fg-muted">
                  {problem.message}
                  {problem.code ? (
                    <code className="ml-2 rounded-sm bg-surface px-1 text-mono text-fg-muted">
                      {problem.code}
                    </code>
                  ) : null}
                </p>
              ) : null}
              {openProblem ? (
                <Button
                  className="mt-3"
                  onClick={() => {
                    // The button goes while the note is read: focus waits in the field.
                    textRef.current?.focus();
                    composer.retry();
                  }}
                >
                  Try again
                </Button>
              ) : null}
            </div>
          ) : null}

          {composer.lostSave ? <SaveCheck save={composer.lostSave} /> : null}
          {composer.change ? (
            <StaleComparison
              confirm={
                composer.decision.confirm
                  ? () => {
                      textRef.current?.focus();
                      composer.decision.confirm?.();
                    }
                  : undefined
              }
              change={composer.change}
              category={draft.category}
              text={draft.text}
              lineId={request.kind === 'replace' ? line?.loc.line_id : undefined}
            />
          ) : null}

          {line && original ? (
            <section
              aria-label={
                request.kind === 'endorse' ? 'The line you endorse' : 'The line you replace'
              }
              className="flex flex-col gap-2 rounded-lg border border-line bg-surface-2 p-3"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm font-medium text-fg-muted">
                  {request.kind === 'endorse' ? 'Endorses' : 'Replaces'}
                </span>
                <CategoryTag category={line.category} />
                <ProvenanceChip provenance={line.provenance} />
                <AuthorChip author={line.author} />
              </div>
              <LineText text={original.body} />
            </section>
          ) : null}

          <div className="grid grid-cols-1 gap-x-4 gap-y-3 sm:grid-cols-[7rem_minmax(0,1fr)]">
            {request.kind === 'new' ? (
              <>
                <Row label="Vault" htmlFor={id('vault')}>
                  <select
                    id={id('vault')}
                    className={INPUT}
                    value={draft.vault}
                    aria-invalid={invalid('vault') || undefined}
                    aria-describedby={describedBy('vault')}
                    onChange={(e) => {
                      setField('vault', e.target.value);
                    }}
                  >
                    {writable.includes(draft.vault) ? null : (
                      <option value="" disabled>
                        Choose a vault
                      </option>
                    )}
                    {writable.map((v) => (
                      <option key={v} value={v}>
                        {v}
                      </option>
                    ))}
                  </select>
                  <FieldError id={id('vault-error')} problems={of('vault')} />
                  {serverNote('vault')}
                </Row>
                <Row label="Note" htmlFor={id('note')}>
                  <input
                    ref={noteRef}
                    id={id('note')}
                    className={`${INPUT} font-mono text-mono`}
                    value={draft.note}
                    placeholder="notes/refunds.md"
                    autoComplete="off"
                    spellCheck={false}
                    aria-invalid={invalid('note') || undefined}
                    aria-describedby={describedBy('note', id('note-status'))}
                    onChange={(e) => {
                      setField('note', e.target.value);
                    }}
                  />
                  <p
                    id={id('note-status')}
                    className="mt-1 text-sm text-fg-muted"
                    aria-live="polite"
                  >
                    {noteStatus(note, draft)}
                  </p>
                  {note.state === 'failed' &&
                  draft.noteMode === 'failed' &&
                  phase === 'ready' &&
                  !openProblem ? (
                    <button
                      type="button"
                      onClick={() => {
                        // The button goes while the lookup runs: focus waits in the field.
                        noteRef.current?.focus();
                        checkNote();
                      }}
                      className="mt-1 inline-flex min-h-8 items-center rounded-md px-2 text-sm font-medium text-accent underline underline-offset-2 hover:bg-surface-2"
                    >
                      Check again
                    </button>
                  ) : null}
                  <FieldError
                    id={id('note-error')}
                    problems={of('note').filter((p) => !p.message.startsWith('Checking'))}
                  />
                  {serverNote('note')}
                </Row>
                <Row label="Title" htmlFor={id('title')}>
                  <input
                    id={id('title')}
                    className={INPUT}
                    value={
                      draft.noteMode === 'existing' && note.state === 'existing'
                        ? note.title
                        : draft.title
                    }
                    disabled={draft.noteMode !== 'create'}
                    placeholder={draft.noteMode === 'create' ? 'Refund window' : ''}
                    aria-invalid={invalid('title') || undefined}
                    aria-describedby={describedBy('title')}
                    onChange={(e) => {
                      setField('title', e.target.value);
                    }}
                  />
                  <FieldError id={id('title-error')} problems={of('title')} />
                  {serverNote('title')}
                </Row>
                <Row label="Type" htmlFor={id('type')}>
                  <input
                    id={id('type')}
                    className={INPUT}
                    value={draft.type}
                    disabled={draft.noteMode !== 'create'}
                    placeholder={draft.noteMode === 'create' ? 'note (the default)' : ''}
                    autoComplete="off"
                    aria-invalid={invalid('type') || undefined}
                    aria-describedby={describedBy('type')}
                    onChange={(e) => {
                      setField('type', e.target.value);
                    }}
                  />
                  <FieldError id={id('type-error')} problems={of('type')} />
                  {serverNote('type')}
                </Row>
                <Row label="Category" htmlFor={id('category')}>
                  <input
                    id={id('category')}
                    className={`${INPUT} font-mono text-mono`}
                    value={draft.category}
                    list={id('categories')}
                    placeholder="decision"
                    autoComplete="off"
                    spellCheck={false}
                    aria-invalid={invalid('category') || undefined}
                    aria-describedby={describedBy('category')}
                    onChange={(e) => {
                      setField('category', e.target.value);
                    }}
                  />
                  <datalist id={id('categories')}>
                    {CATEGORIES.map((c) => (
                      <option key={c} value={c} />
                    ))}
                  </datalist>
                  <FieldError id={id('category-error')} problems={of('category')} />
                  {serverNote('category')}
                </Row>
              </>
            ) : (
              <Row label="Category">
                <p className="flex flex-wrap items-center gap-2 pt-1">
                  <CategoryTag category={draft.category} />
                  <span className="text-sm text-fg-muted">
                    (fixed{line ? `; the original line is [${line.category}]` : ''})
                  </span>
                </p>
              </Row>
            )}

            <Row label="Text" htmlFor={id('text')}>
              <textarea
                ref={textRef}
                id={id('text')}
                rows={3}
                className={`${INPUT} h-auto max-h-60 min-h-20 py-2 font-mono text-mono field-sizing-content`}
                value={draft.text}
                spellCheck
                aria-invalid={invalid('text') || undefined}
                aria-describedby={describedBy('text', id('text-hint'))}
                onChange={(e) => {
                  setField('text', e.target.value);
                }}
              />
              <p
                id={id('text-hint')}
                className="mt-1 flex flex-wrap justify-between gap-2 text-sm text-fg-muted"
              >
                <span>
                  {target
                    ? `Keep ${pointerText(target.title, target.lineId)}: it names the line.`
                    : 'One line. code:// anchors and [[wiki links]] are kept.'}
                </span>
                <span className="tabular-nums">
                  {textLength(draft.text.trim())} / {MAX_TEXT}
                </span>
              </p>
              <FieldError id={id('text-error')} problems={of('text')} />
              {serverNote('text')}
            </Row>

            <Row label="Evidence">
              <fieldset
                id={id('evidence')}
                tabIndex={-1}
                aria-describedby={describedBy('evidence')}
                className="flex flex-col gap-3"
              >
                <legend className="sr-only">Evidence</legend>
                <div
                  role="radiogroup"
                  aria-label="Kind of evidence"
                  className="flex flex-wrap gap-2"
                >
                  {(
                    [
                      ['sources', 'Sources'],
                      ['anchors', 'Code anchors in the text'],
                      ['unsourced', 'Unsourced'],
                    ] as const
                  ).map(([mode, label]) => (
                    <label
                      key={mode}
                      className={`inline-flex min-h-8 cursor-pointer items-center gap-2 rounded-md border px-3 text-sm has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus ${
                        draft.evidence === mode
                          ? 'border-accent bg-accent-soft font-medium text-accent-soft-fg'
                          : 'border-line-control bg-surface text-fg'
                      }`}
                    >
                      <input
                        type="radio"
                        name={id('evidence-mode')}
                        value={mode}
                        checked={draft.evidence === mode}
                        className="sr-only"
                        onChange={() => {
                          setField('evidence', mode satisfies EvidenceMode);
                        }}
                      />
                      {label}
                    </label>
                  ))}
                </div>

                {draft.evidence === 'sources' ? (
                  <SourceList
                    draft={draft}
                    ids={{ base: id('sources'), list: id('source-titles') }}
                    known={sources}
                    invalid={invalid('sources')}
                    problems={of('sources')}
                    onChange={setSource}
                    onAdd={() => {
                      setDraft((d) => ({ ...d, sources: [...d.sources, blankSource()] }));
                    }}
                    onRemove={(key) => {
                      setDraft((d) => ({ ...d, sources: d.sources.filter((s) => s.key !== key) }));
                    }}
                  />
                ) : null}
                {draft.evidence === 'anchors' ? (
                  <p className="text-sm text-fg-muted">
                    {anchors.length === 0
                      ? 'Write a code:// anchor, pinned to a full commit, into the text.'
                      : anchors.length === 1
                        ? '1 code:// anchor in the text.'
                        : `${String(anchors.length)} code:// anchors in the text.`}
                  </p>
                ) : null}
                {draft.evidence === 'unsourced' ? (
                  <div>
                    <label htmlFor={id('unsourced')} className="text-sm font-medium text-fg-muted">
                      Where the owner stated it
                    </label>
                    <input
                      id={id('unsourced')}
                      className={`${INPUT} mt-1`}
                      value={draft.unsourced}
                      placeholder="review 2026-12-02"
                      aria-invalid={invalid('unsourced') || undefined}
                      aria-describedby={describedBy('unsourced', id('unsourced-hint'))}
                      onChange={(e) => {
                        setField('unsourced', e.target.value);
                      }}
                    />
                    <p id={id('unsourced-hint')} className="mt-1 text-sm text-fg-muted">
                      For a rule or decision you state yourself, with no source to cite.
                    </p>
                    <FieldError id={id('unsourced-error')} problems={of('unsourced')} />
                    {serverNote('unsourced')}
                  </div>
                ) : null}
                <FieldError id={id('evidence-error')} problems={of('evidence')} />
                {serverNote('evidence')}
                {serverNote('sources')}
              </fieldset>
            </Row>

            <Row label="Dates">
              <details
                className="group"
                open={Boolean(draft.date || draft.effectiveFrom || draft.effectiveTo) || undefined}
              >
                <summary className="-ms-2 inline-flex min-h-8 cursor-pointer items-center rounded-md px-2 text-sm text-fg-muted hover:bg-surface-2 hover:text-fg">
                  Observed today; no effective range
                  <span className="sr-only"> (optional dates)</span>
                </summary>
                <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-3">
                  {(
                    [
                      ['date', 'Observed'],
                      ['effectiveFrom', 'Effective from'],
                      ['effectiveTo', 'Effective to'],
                    ] as const
                  ).map(([field, label]) => (
                    <div key={field}>
                      <label htmlFor={id(field)} className="text-sm font-medium text-fg-muted">
                        {label}
                      </label>
                      <input
                        id={id(field)}
                        className={`${INPUT} mt-1 tabular-nums`}
                        value={draft[field]}
                        placeholder="YYYY-MM-DD"
                        inputMode="numeric"
                        autoComplete="off"
                        aria-invalid={invalid(field) || undefined}
                        aria-describedby={describedBy(field)}
                        onChange={(e) => {
                          setField(field, e.target.value);
                        }}
                      />
                      <FieldError id={id(`${field}-error`)} problems={of(field)} />
                      {serverNote(field)}
                    </div>
                  ))}
                </div>
              </details>
            </Row>

            <Row label="Provenance">
              <p className="flex items-center gap-2 pt-1 text-sm text-fg-muted">
                <ProvenanceChip provenance="stated" /> (fixed)
              </p>
            </Row>
            <Row label="Stamp">
              <p className="pt-2 text-md text-fg">you, today</p>
            </Row>
          </div>

          <DecisionCheck
            decision={composer.decision}
            field={textRef}
            busy={phase !== 'ready' || reading !== undefined}
            draft={draft}
          />
          <section aria-labelledby={id('preview-title')} className="flex flex-col gap-2">
            <h3 id={id('preview-title')} className="text-sm font-medium text-fg-muted">
              Preview
            </h3>
            <p className="rounded-md border border-line bg-surface-2 p-3 font-mono text-mono break-words whitespace-pre-wrap text-fg">
              {previewLine(draft)}
            </p>
            <p className="text-sm text-fg-muted">
              The server writes the stamp with your name and today’s date.
            </p>
          </section>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-6 py-4">
          <p className="flex items-center gap-1 text-sm text-fg-muted">
            <Kbd>{modKeyLabel()}</Kbd>
            <Kbd>Enter</Kbd>
            <span className="ml-1">to append</span>
          </p>
          <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
            <p
              id={id('append-reason')}
              aria-live="polite"
              className="max-w-72 text-end text-sm text-fg-muted"
            >
              {phase === 'appending' ? reading : blocked}
            </p>
            <Button variant="secondary" onClick={cancel} disabled={composer.sent}>
              Cancel
            </Button>
            <Button
              type="submit"
              variant="primary"
              disabled={phase === 'appending'}
              aria-disabled={(blocked !== undefined && phase !== 'appending') || undefined}
              aria-describedby={blocked && phase !== 'appending' ? id('append-reason') : undefined}
              aria-keyshortcuts="Meta+Enter Control+Enter"
              onClick={(event) => {
                // The second click of a double click may land on a comparison just shown.
                if (event.detail > 1) event.preventDefault();
              }}
              className="aria-disabled:cursor-not-allowed aria-disabled:border-line-control aria-disabled:bg-surface-2 aria-disabled:text-fg-subtle aria-disabled:hover:bg-surface-2"
            >
              {phase === 'appending' ? 'Appending' : 'Append'}
            </Button>
          </div>
        </div>
      </form>
    </Dialog>
  );
}

function SourceList({
  draft,
  ids,
  known,
  invalid,
  problems,
  onChange,
  onAdd,
  onRemove,
}: {
  draft: Draft;
  ids: { base: string; list: string };
  known: readonly { path: string; title: string }[];
  invalid: boolean;
  problems: readonly DraftProblem[];
  onChange: (key: string, change: Partial<DraftSource>) => void;
  onAdd: () => void;
  onRemove: (key: string) => void;
}) {
  const originals = draft.sources.some((s) => s.original);
  return (
    <div id={ids.base} tabIndex={-1} className="flex flex-col gap-2">
      {originals ? (
        <p className="text-sm text-fg-muted">
          The original line’s sources are offered unchecked: check each one you confirm.
        </p>
      ) : null}
      <ul className="flex flex-col gap-2" aria-label="Sources">
        {draft.sources.map((s, i) => {
          const name = `${ids.base}-${s.key}`;
          const bad = problems.filter((p) => p.source === s.key);
          return (
            <li key={s.key} className="flex flex-wrap items-start gap-2">
              {s.original ? (
                <label className="flex min-h-9 min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-md border border-line bg-surface px-3">
                  <input
                    type="checkbox"
                    checked={s.checked}
                    className="size-4 accent-(--accent)"
                    onChange={(e) => {
                      onChange(s.key, { checked: e.target.checked });
                    }}
                  />
                  <span className="min-w-0 truncate font-mono text-mono text-fg">
                    src:[[{s.title}]]
                  </span>
                  {s.at ? <span className="font-mono text-mono text-fg-muted">{s.at}</span> : null}
                </label>
              ) : (
                <>
                  <div className="min-w-0 flex-1">
                    <label htmlFor={`${name}-title`} className="sr-only">
                      Source {i + 1} title
                    </label>
                    <input
                      id={`${name}-title`}
                      className={INPUT}
                      value={s.title}
                      list={ids.list}
                      placeholder={
                        known.length > 0 ? 'Pick or type a source' : 'Source title or path'
                      }
                      autoComplete="off"
                      aria-invalid={(invalid && bad.length > 0) || undefined}
                      onChange={(e) => {
                        onChange(s.key, { title: e.target.value });
                      }}
                    />
                  </div>
                  <div className="w-28">
                    <label htmlFor={`${name}-at`} className="sr-only">
                      Source {i + 1} place
                    </label>
                    <input
                      id={`${name}-at`}
                      className={`${INPUT} font-mono text-mono`}
                      value={s.at}
                      placeholder="m4, p.41"
                      autoComplete="off"
                      aria-invalid={(invalid && bad.length > 0) || undefined}
                      onChange={(e) => {
                        onChange(s.key, { at: e.target.value });
                      }}
                    />
                  </div>
                  <Button
                    variant="ghost"
                    aria-label={`Remove source ${String(i + 1)}`}
                    onClick={() => {
                      onRemove(s.key);
                    }}
                  >
                    Remove
                  </Button>
                </>
              )}
              {bad.length > 0 ? (
                <ul className="w-full text-sm text-danger">
                  {bad.map((p, j) => (
                    <li key={j}>{p.message}</li>
                  ))}
                </ul>
              ) : null}
            </li>
          );
        })}
      </ul>
      <datalist id={ids.list}>
        {known.map((k) => (
          <option key={k.path} value={k.title}>
            {k.path}
          </option>
        ))}
      </datalist>
      <div>
        <Button variant="ghost" onClick={onAdd} disabled={draft.sources.length >= 20}>
          Add a source
        </Button>
      </div>
      {problems
        .filter((p) => p.source === undefined)
        .map((p, i) => (
          <p key={i} className="text-sm text-danger">
            {p.message}
          </p>
        ))}
    </div>
  );
}
