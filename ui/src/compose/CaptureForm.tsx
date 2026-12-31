// The one form quick capture writes with: a new memory (words, kind, topic, who can see
// it, how it is known) or a correction (the words it should have). It is `useComposer`
// with plainer controls, so the draft, its checks, the write session, the checksum and
// the single `note_append` are the composer's own. Nothing is written before Save.

import {
  useEffect,
  useId,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
  type RefObject,
} from 'react';

import type { AppendResult } from '../api/generated';
import { useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { Kbd } from '../components/Kbd';
import { modKeyLabel } from '../components/keys';
import { REASON_NOT_A_PERSON, writeGate } from '../inspector/gate';
import {
  AuthorChip,
  ProvenanceChip,
  identityName,
  parseLine,
  replacementWords,
  type ComposeRequest,
} from '../provenance';
import { destinationVisible, draftOwner } from './access';
import type { AddCaptureDraft, CorrectCaptureDraft } from './capture-request';
import {
  hasSourceEdits,
  restoreSources,
  serializeSources,
  unconfirmedOriginalSources,
} from './saved-sources';
import { Choice } from './Choice';
import { DecisionCheck } from './DecisionCheck';
import {
  MAX_TEXT,
  anchorsIn,
  blankSource,
  checkDraft,
  chosenSources,
  previewLine,
  targetOf,
  textLength,
  type Draft,
  type DraftField,
  type EvidenceMode,
} from './draft';
import {
  KINDS,
  basisOf,
  draftText,
  kindName,
  placeText,
  plainProblem,
  plainText,
  scopeOf,
  topicProblem,
  topicTitle,
} from './plain';
import type { LinePlace } from './request';
import { SaveCheck } from './SaveCheck';
import { StaleComparison } from './StaleComparison';
import { readingText, useComposer } from './useComposer';
import { sameTitle, useTopic } from './useTopic';
import { useVaultListing } from './useVaultSources';

const INPUT =
  'mt-1 h-9 w-full min-w-0 rounded-md border border-line-control bg-surface-2 px-3 text-md text-fg placeholder:text-fg-subtle aria-invalid:border-danger';
const LABEL = 'text-sm font-medium text-fg-muted';

/** The controls a problem is shown at. */
type Control = 'text' | 'topic' | 'scope' | 'basis';

const CONTROL: Record<DraftField, Control> = {
  vault: 'scope',
  note: 'topic',
  title: 'topic',
  type: 'topic',
  category: 'text',
  text: 'text',
  evidence: 'basis',
  sources: 'basis',
  unsourced: 'basis',
  date: 'text',
  effectiveFrom: 'text',
  effectiveTo: 'text',
};

interface Problem {
  control: Control;
  message: string;
  /** For a source: the key of the one it is about. */
  source?: string | undefined;
}

/** What the dialog around a form may ask of it, answered at once, not after a render. */
export interface FormHandle {
  /** Ends the write session with nothing written; false once the line was sent. */
  cancel: () => boolean;
  /** A save is running, sent or not. */
  saving: () => boolean;
}

/** The composer's draft, as quick capture opens it: the person's words, plainly known. */
function startWith(
  request: ComposeRequest,
  words: string,
  restored?: AddCaptureDraft | CorrectCaptureDraft,
) {
  return (draft: Draft): Draft => ({
    ...draft,
    vault: restored?.kind === 'add' ? restored.vault : draft.vault,
    category:
      request.kind === 'new'
        ? restored?.kind === 'add'
          ? restored.category
          : 'decision'
        : draft.category,
    sources:
      restored?.kind === 'correct'
        ? restoreSources(draft.sources, restored.sources)
        : draft.sources,
    unsourced: restored?.unsourced ?? draft.unsourced,
    text: draftText(words, targetOf(request)),
    // An original line's sources are offered first; without any, the person's own word.
    evidence:
      restored?.evidence ??
      (draft.evidence === 'sources' && !draft.sources.some((s) => s.original)
        ? 'unsourced'
        : draft.evidence),
  });
}

export function CaptureForm({
  request,
  initialDraft: restored,
  recovered: wasRecovered,
  words: carried,
  onWords,
  active = true,
  first,
  handle,
  asOf,
  onSaved,
  onCorrectCurrent,
  onFind,
  onCancel,
}: {
  request: ComposeRequest;
  initialDraft?: AddCaptureDraft | CorrectCaptureDraft | undefined;
  /** True only when reopened from an interrupted sign-out (not an in-session handoff). */
  recovered?: boolean | undefined;
  /** Words typed in an earlier step; else a correction starts from the line's own. */
  words: string;
  onWords: (words: string) => void;
  /** An Add draft can be kept behind the correction search. */
  active?: boolean;
  first: RefObject<HTMLElement | null>;
  handle: RefObject<FormHandle | null>;
  /** The date the page shows: nothing is written while it is a past one. */
  asOf: string | undefined;
  onSaved: (result: AppendResult, from: ComposeRequest, title: string) => void;
  /** Corrects the line that holds now instead of this one, which was replaced. */
  onCorrectCurrent?: (line: LinePlace, draft?: CorrectCaptureDraft) => void;
  /** Looks for the memory again: the line to correct is not in its note any more. */
  onFind?: (draft?: CorrectCaptureDraft) => void;
  /** Closes the dialog, unless `handle` says it must stay. */
  onCancel: () => void;
}) {
  const session = useReadySession();
  const { activeCaptureRef } = useSession();
  const base = useId();
  const id = (part: string) => `${base}-${part}`;
  const isNew = request.kind === 'new';
  // A correction points at its line by the note's title, as the note has it now.
  const [noteName, setNoteName] = useState(request.title);
  const target = useMemo(() => targetOf({ ...request, title: noteName }), [request, noteName]);
  const original = request.raw === undefined ? '' : plainText(request.raw);
  const parsed = request.raw === undefined ? undefined : parseLine(request.raw);
  const effective = parsed?.effective;
  const [words, setWords] = useState(() => {
    if (restored?.kind === 'add') return restored.words;
    if (restored?.kind === 'correct' && restored.words !== undefined) return restored.words;
    if (carried.trim() !== '') return carried;
    return parsed ? replacementWords(parsed) : '';
  });
  const composer = useComposer(request, startWith(request, words, restored));
  const { draft, setDraft, phase, note, openProblem, writeProblem, change, sent, checkNote } =
    composer;
  const [topic, setTopic] = useState(restored?.kind === 'add' ? restored.topic : '');
  const [recovered] = useState(() => wasRecovered ?? !!restored);
  const found = useTopic(draft.vault, topic, isNew);
  const [picked, setPicked] = useState<{ topic: string; vault: string; note: string } | null>(null);
  const listing = useVaultListing(draft.vault);
  const [attempted, setAttempted] = useState(false);
  const [focusSummary, setFocusSummary] = useState(0);
  const summaryRef = useRef<HTMLDivElement>(null);
  const defaultWords = parsed ? replacementWords(parsed) : '';
  const defaultEvidence: EvidenceMode =
    (request.line?.sources.length ?? 0) > 0
      ? 'sources'
      : anchorsIn(draftText(defaultWords, target)).length > 0
        ? 'anchors'
        : 'unsourced';
  const lineId = request.line?.loc.line_id;
  const wordsChanged =
    words !== defaultWords ||
    (restored?.kind === 'correct' && restored.words !== undefined && words === restored.words);
  const correctionChanged =
    recovered ||
    attempted ||
    wordsChanged ||
    draft.unsourced !== '' ||
    draft.evidence !== defaultEvidence ||
    hasSourceEdits(draft.sources);
  const priorOriginals =
    restored?.kind === 'correct' ? unconfirmedOriginalSources(restored.sources) : '';
  useLayoutEffect(() => {
    if (
      !activeCaptureRef ||
      !session.rootId ||
      phase === 'done' ||
      !destinationVisible(session, draft.vault)
    )
      return;
    if (isNew) {
      const { vault, category, evidence, unsourced } = draft;
      if (!words && !topic && !unsourced) return;
      activeCaptureRef.current = {
        kind: 'add',
        rootId: session.rootId,
        owner: draftOwner(session),
        words,
        topic,
        vault,
        category,
        evidence,
        unsourced,
      };
    } else {
      if (!lineId || !correctionChanged) return;
      const { vault, evidence, unsourced, sources } = draft;
      activeCaptureRef.current = {
        kind: 'correct',
        rootId: session.rootId,
        owner: draftOwner(session),
        vault,
        line: { vault: request.vault, note: request.note, line_id: lineId },
        ...(wordsChanged ? { words } : {}),
        evidence,
        unsourced,
        sources: serializeSources(sources),
      };
    }
    return () => {
      activeCaptureRef.current = null;
    };
  }, [
    activeCaptureRef,
    isNew,
    phase,
    session,
    draft,
    words,
    wordsChanged,
    topic,
    lineId,
    correctionChanged,
    request.vault,
    request.note,
  ]);

  useEffect(() => {
    first.current?.focus();
  }, [first]);
  useEffect(() => {
    if (focusSummary > 0) summaryRef.current?.focus();
  }, [focusSummary]);
  // Set before the first await, so a double click or a second Cmd+Enter sends nothing,
  // and nothing on the form changes under a save.
  const sending = useRef(false);
  const { cancel } = composer;
  useImperativeHandle(handle, () => ({ cancel, saving: () => sending.current }), [cancel]);

  // The note the topic names goes into the draft, and the composer reads it in its
  // write session. While the topic is looked up the draft names no note, so nothing can
  // be written to the note of an earlier topic.
  const named = topic.trim();
  const path =
    found.state === 'found'
      ? found.note
      : found.state === 'several' &&
          picked?.topic === named &&
          picked.vault === draft.vault &&
          found.notes.includes(picked.note)
        ? picked.note
        : '';
  useEffect(() => {
    if (!isNew) return;
    setDraft((d) =>
      d.note === path && d.title === topicTitle(named)
        ? d
        : { ...d, note: path, title: topicTitle(named) },
    );
  }, [isNew, path, named, setDraft]);
  if (!isNew && note.state === 'existing' && note.title !== noteName) {
    setNoteName(note.title);
  }
  useEffect(() => {
    if (!target) return;
    setDraft((d) => {
      const text = draftText(words, target);
      return d.text === text ? d : { ...d, text };
    });
    // `phase`: a title read during a save is taken in once that save is over.
  }, [target, words, phase, setDraft]);

  // The note was this topic's when it was looked up. Somebody may have renamed it, or put
  // another there, since: the read inside the write session decides. A path is a path.
  const other =
    found.state === 'found' &&
    found.titled &&
    note.state === 'existing' &&
    draft.noteMode === 'existing' &&
    !sameTitle(note.title, named)
      ? `Another topic, “${note.title}”, has this one's place now.`
      : undefined;
  const looked = useRef(JSON.stringify([draft.vault, draft.note]));
  useEffect(() => {
    const now = JSON.stringify([draft.vault, draft.note]);
    if (!isNew || looked.current === now) return;
    looked.current = now;
    checkNote();
  }, [isNew, draft.vault, draft.note, checkNote]);

  const problems = useMemo<Problem[]>(() => {
    const list = checkDraft(draft, target).flatMap<Problem>((p) =>
      p.field === 'note' || p.field === 'title'
        ? []
        : [{ control: CONTROL[p.field], message: plainProblem(p, draft), source: p.source }],
    );
    if (isNew) {
      const at = checkDraft(draft, target).find((p) => p.field === 'note' || p.field === 'title');
      const message =
        topicProblem(named) ??
        other ??
        (found.state === 'several' && path === ''
          ? 'Several notes have this title: pick one.'
          : found.state === 'failed' || draft.noteMode === 'failed'
            ? 'The topic could not be looked up: try again.'
            : path === '' || draft.noteMode === 'unknown'
              ? 'The topic is still being looked up: try again in a moment.'
              : path.startsWith('sources/')
                ? 'This is a source document, which cannot be changed. Choose another topic.'
                : at?.message);
      if (message !== undefined) list.splice(1, 0, { control: 'topic', message });
    }
    return list;
  }, [draft, target, isNew, named, found.state, path, other]);

  // Said beside Save while it is held back: what is still needed, once there are words.
  const gate = writeGate(session, draft.vault, asOf);
  const closed = gate.open ? undefined : gate.hidden ? REASON_NOT_A_PERSON : gate.reason;
  const mayWrite = useRef(gate.open);
  useLayoutEffect(() => {
    mayWrite.current = gate.open;
  }, [gate.open]);
  // What a correction points at must be there.
  const gone = !isNew && note.state === 'existing' && note.gone;
  // Nothing is saved to a note that was not read to its end: until then Save is off.
  const looking = isNew && (found.state === 'looking' || draft.note !== path);
  const reading = readingText(note) ?? (looking ? 'Looking the topic up…' : undefined);
  const unread = 'Nothing can be saved until the whole note was read.';
  const waiting =
    composer.decision.blocked ??
    closed ??
    reading ??
    (phase === 'opening'
      ? 'Getting ready…'
      : openProblem
        ? `${unread} Try again above.`
        : note.state === 'failed' || found.state === 'failed'
          ? `${unread} Look it up again above.`
          : gone
            ? 'This memory is not in its note any more. Find it again.'
            : problems.find((p) => p.control === 'basis')?.message);
  const shown = attempted ? problems : [];
  const serverControl = writeProblem?.field ? CONTROL[writeProblem.field] : undefined;
  const of = (control: Control) => [
    ...shown.filter((p) => p.control === control).map((p) => p.message),
    ...(serverControl === control && writeProblem ? [writeProblem.message] : []),
  ];
  const described = (control: Control, ...more: string[]) =>
    [of(control).length > 0 ? id(`${control}-error`) : '', ...more].filter(Boolean).join(' ') ||
    undefined;
  const errors = (control: Control) =>
    of(control).length > 0 ? (
      <ul id={id(`${control}-error`)} className="mt-1 text-sm text-danger">
        {of(control).map((message, i) => (
          <li key={i}>{message}</li>
        ))}
      </ul>
    ) : null;

  /** The control a problem is fixed at: for how it is known, the field now shown. */
  const fieldId = ({ control, source }: Omit<Problem, 'message'>): string | undefined => {
    // A correction stays in its line's note and vault: it has no control for either.
    if (control === 'topic' || control === 'scope') {
      return isNew && (control === 'topic' || session.vaults.write.length > 1)
        ? id(control)
        : undefined;
    }
    if (control === 'text') return id('text');
    if (draft.evidence === 'unsourced') return id('where');
    const about = draft.sources.find((s) => s.key === source);
    const originals = draft.sources.filter((s) => s.original);
    const cited = originals.findIndex((s) => (about ? s === about : s.checked));
    if (about && !about.original && listing.sources.length > 0) return id('source');
    if (draft.evidence === 'sources' && cited >= 0) return id(`source-${String(cited)}`);
    if (draft.evidence === 'sources' && listing.sources.length > 0) return id('source');
    return id('basis');
  };

  const currentCorrectionDraft = (): CorrectCaptureDraft | undefined => {
    if (isNew || !lineId || !session.rootId || !correctionChanged) return undefined;
    return {
      kind: 'correct',
      rootId: session.rootId,
      owner: draftOwner(session),
      vault: draft.vault,
      line: { vault: request.vault, note: request.note, line_id: lineId },
      ...(wordsChanged ? { words } : {}),
      evidence: draft.evidence,
      unsourced: draft.unsourced,
      sources: serializeSources(draft.sources),
    };
  };

  const type = (next: string) => {
    if (sending.current) return;
    setWords(next);
    onWords(next);
    setDraft((d) => ({ ...d, text: draftText(next, target) }));
  };
  const submit = async () => {
    if (
      composer.decision.blocked ||
      phase !== 'ready' ||
      sending.current ||
      closed !== undefined ||
      gone
    )
      return;
    if (reading !== undefined) return;
    setAttempted(true);
    if (openProblem || problems.length > 0) {
      setFocusSummary((n) => n + 1);
      return;
    }
    sending.current = true;
    try {
      const title = !isNew ? noteName : note.state === 'existing' ? note.title : draft.title;
      const result = await composer.submit(() => mayWrite.current);
      if (result) onSaved(result, request, title);
      else setFocusSummary((n) => n + 1);
    } finally {
      sending.current = false;
    }
  };

  const chosen = chosenSources(draft);
  const anchors = anchorsIn(draft.text).length;
  const replaced = request.line?.superseded_by?.some((l) => l.line_id !== undefined);
  const basis: Array<readonly [EvidenceMode, string]> = [
    ['unsourced', 'I am stating it myself'],
    ['sources', 'It is written in a source'],
    ...(anchors > 0 ? [['anchors', 'The code linked in the text shows it'] as const] : []),
  ];
  const summary = gone
    ? 'The note changed, and no longer holds this memory as you see it. Nothing more was sent. Your draft is kept.'
    : change
      ? {
          opened: isNew
            ? 'The note holds these words already, so nothing was sent yet. Your draft is kept: compare, then save again.'
            : 'This memory was replaced already. Compare before you save.',
          returned:
            'The destination changed while you compared decisions. Review the changes below.',
          stale:
            'The note changed since you opened it, so this was not saved. Your draft is kept: compare, then save again.',
          lost: 'Your earlier try got no answer, and the note has changed since. Nothing more was sent. Your draft is kept: compare before you save again.',
        }[change.when]
      : writeProblem
        ? writeProblem.summary
        : openProblem
          ? openProblem.summary
          : shown.length > 0
            ? 'Nothing was saved yet:'
            : undefined;
  // The source the server's reason names, in quotes as it writes them, when it names one.
  const refused = serverControl === 'basis' ? (writeProblem?.message ?? '') : '';
  const cited = chosen.filter((s) => refused.includes(JSON.stringify(s.title.trim())));
  const blamed = cited.length === 1 ? cited[0]?.key : undefined;
  const listed: Problem[] = openProblem
    ? []
    : [
        ...(serverControl && writeProblem && !change
          ? [{ control: serverControl, message: writeProblem.message, source: blamed }]
          : []),
        ...shown,
      ];
  // A message that names a field is linked to it above; any other is shown as it came.
  const technical = openProblem ?? (change || serverControl ? undefined : writeProblem);
  const busy = phase === 'appending';
  const scope = scopeOf(draft.vault);
  const kept = !isNew
    ? noteName
    : draft.noteMode === 'create'
      ? `New topic: ${draft.title}`
      : note.state === 'existing' && draft.noteMode === 'existing'
        ? `Added to: ${note.title}`
        : named === ''
          ? 'No topic yet'
          : '…';

  return (
    <form
      inert={composer.decision.comparing}
      noValidate
      aria-label={isNew ? 'Add a memory' : 'Correct a memory'}
      className="flex min-h-0 flex-1 flex-col"
      onKeyDown={(event: KeyboardEvent<HTMLFormElement>) => {
        if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
          event.preventDefault();
          // A key held down must not answer a comparison nobody has read yet.
          if (!event.repeat) void submit();
        }
      }}
      onSubmit={(event) => {
        // Enter alone in a field saves nothing: Save, or Cmd+Enter, does (spec 8.4).
        event.preventDefault();
      }}
    >
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-4 pb-4">
        {recovered ? (
          <p role="status" className="text-md text-fg">
            Draft restored. Check the destination and evidence again.
            {priorOriginals
              ? ` Confirm previously checked original sources again: ${priorOriginals}.`
              : ''}{' '}
            If you tried to save, check whether the memory was written before saving again.
          </p>
        ) : null}
        {summary !== undefined ? (
          <div
            ref={summaryRef}
            role="alert"
            tabIndex={-1}
            className="rounded-lg border border-danger bg-danger-soft p-4 text-md"
          >
            <p className="font-medium text-fg">{summary}</p>
            {openProblem && openProblem.summary !== summary ? (
              <p className="mt-2 text-fg">{openProblem.summary}</p>
            ) : null}
            {listed.length > 0 ? (
              <ul className="mt-2 flex list-disc flex-col gap-1 ps-5">
                {listed.map((p, i) => {
                  const field = fieldId(p);
                  return (
                    <li key={i}>
                      {field === undefined ? (
                        p.message
                      ) : (
                        <a
                          href={`#${field}`}
                          className="text-danger underline underline-offset-2"
                          onClick={(event) => {
                            event.preventDefault();
                            document.getElementById(field)?.focus();
                          }}
                        >
                          {p.message}
                        </a>
                      )}
                    </li>
                  );
                })}
              </ul>
            ) : null}
            {technical ? (
              <p className="mt-2 break-words text-fg-muted">
                {technical.message}
                {technical.code ? (
                  <code className="ml-2 rounded-sm bg-surface px-1 text-mono">
                    {technical.code}
                  </code>
                ) : null}
              </p>
            ) : null}
            {openProblem ? (
              <Button
                className="mt-3"
                onClick={() => {
                  // The button goes while the note is read: focus waits in the field.
                  first.current?.focus();
                  composer.retry();
                }}
              >
                Try again
              </Button>
            ) : null}
          </div>
        ) : null}
        {composer.lostSave ? <SaveCheck save={composer.lostSave} /> : null}
        {change ? (
          <StaleComparison
            confirm={
              composer.decision.confirm
                ? () => {
                    first.current?.focus();
                    composer.decision.confirm?.();
                  }
                : undefined
            }
            change={change}
            category={draft.category}
            text={draft.text}
            lineId={target?.lineId}
            plain
          />
        ) : null}

        {request.line ? (
          <section
            aria-label="Saved now"
            className="flex flex-col gap-2 rounded-lg border border-line bg-surface-2 p-3"
          >
            <p className="text-sm font-medium text-fg-muted">Saved now, and kept as history</p>
            <p className="text-md break-words text-fg">{original}</p>
            <p className="flex flex-wrap items-center gap-2">
              <AuthorChip author={request.line.author} />
              <ProvenanceChip provenance={request.line.provenance} />
              <span className="text-sm text-fg-muted">{kindName(request.line.category)}</span>
            </p>
            {effective ? (
              <p className="text-sm text-fg-muted">
                It applied from {effective.from}
                {effective.to ? ` until ${effective.to}` : ''}. The new version carries no such
                dates.
              </p>
            ) : null}
            {gone ? (
              <div className="flex flex-col items-start gap-2 border-t border-line pt-2">
                <p className="text-md text-fg">
                  It is not in its note any more: somebody changed or removed it.
                </p>
                <Button
                  onClick={() => {
                    if (composer.cancel()) {
                      if (!wordsChanged) onWords('');
                      onFind?.(currentCorrectionDraft());
                    }
                  }}
                >
                  Find it again
                </Button>
              </div>
            ) : null}
            {replaced && onCorrectCurrent ? (
              <div className="flex flex-col items-start gap-2 border-t border-line pt-2">
                <p className="text-md text-fg">This one was already replaced by a later line.</p>
                <Button
                  onClick={() => {
                    if (!composer.cancel()) return;
                    if (!wordsChanged) onWords('');
                    onCorrectCurrent(
                      {
                        vault: request.vault,
                        note: request.note,
                        line_id: request.line?.loc.line_id ?? '',
                      },
                      currentCorrectionDraft(),
                    );
                  }}
                >
                  Correct the current version
                </Button>
              </div>
            ) : null}
          </section>
        ) : null}

        <div>
          <label htmlFor={id('text')} className={LABEL}>
            {isNew ? 'What should be remembered?' : 'What should it say instead?'}
          </label>
          <textarea
            ref={first as RefObject<HTMLTextAreaElement | null>}
            id={id('text')}
            rows={2}
            spellCheck
            value={words}
            readOnly={busy}
            placeholder={isNew ? 'The launch is on Friday' : ''}
            className={`${INPUT} h-auto max-h-60 min-h-16 py-2 field-sizing-content`}
            aria-invalid={of('text').length > 0 || undefined}
            aria-describedby={described('text')}
            onChange={(e) => {
              type(e.target.value);
            }}
          />
          {textLength(draft.text) > MAX_TEXT * 0.8 ? (
            <p className="text-sm text-fg-muted tabular-nums">
              {textLength(draft.text)} / {MAX_TEXT} characters
            </p>
          ) : null}
          {errors('text')}
        </div>

        {isNew ? (
          <>
            <Choice
              label="Kind"
              name={id('kind')}
              options={KINDS}
              value={draft.category as (typeof KINDS)[number][0]}
              onChange={(category) => {
                setDraft((d) => ({ ...d, category }));
              }}
            />
            {active && gate.open ? (
              <DecisionCheck
                decision={composer.decision}
                field={first}
                busy={phase !== 'ready' || reading !== undefined}
                draft={draft}
                words={words}
                destination={[topic, picked?.note ?? '']}
              />
            ) : null}
            <div>
              <label htmlFor={id('topic')} className={LABEL}>
                Topic
              </label>
              <input
                id={id('topic')}
                className={INPUT}
                value={topic}
                readOnly={busy}
                list={id('topics')}
                placeholder="Launch date"
                autoComplete="off"
                aria-invalid={of('topic').length > 0 || undefined}
                aria-describedby={described('topic', id('topic-hint'))}
                onChange={(e) => {
                  if (!sending.current) setTopic(e.target.value);
                }}
              />
              <datalist id={id('topics')}>
                {[...new Set(listing.titles)].map((title) => (
                  <option key={title} value={title} />
                ))}
              </datalist>
              <p id={id('topic-hint')} className="mt-1 text-sm text-fg-muted">
                The note it is kept in. One that exists is added to.
              </p>
              {found.state === 'several' ? (
                <select
                  aria-label="Which note"
                  className={INPUT}
                  value={path}
                  onChange={(e) => {
                    if (sending.current) return;
                    setPicked({ topic: named, vault: draft.vault, note: e.target.value });
                  }}
                >
                  <option value="" disabled>
                    Several notes have this title: pick one
                  </option>
                  {found.notes.map((n) => (
                    <option key={n} value={n}>
                      {n}
                    </option>
                  ))}
                </select>
              ) : null}
              {(found.state === 'failed' || draft.noteMode === 'failed' || other) &&
              !openProblem ? (
                <p className="mt-1 text-sm text-danger">
                  {other
                    ? other
                    : found.state === 'failed'
                      ? found.message
                      : note.state === 'failed'
                        ? `The note could not be read whole: ${note.problem.message}`
                        : ''}{' '}
                  <button
                    type="button"
                    className="min-h-8 font-medium underline underline-offset-2"
                    onClick={() => {
                      // The button goes while the lookup runs: focus waits in the field.
                      document.getElementById(id('topic'))?.focus();
                      if (other || found.state === 'failed') found.retry();
                      else checkNote();
                    }}
                  >
                    Look it up again
                  </button>
                </p>
              ) : null}
              {errors('topic')}
            </div>
            {session.vaults.write.length > 1 ? (
              <div>
                <label htmlFor={id('scope')} className={LABEL}>
                  Who can see it
                </label>
                <select
                  id={id('scope')}
                  className={INPUT}
                  value={draft.vault}
                  aria-invalid={of('scope').length > 0 || undefined}
                  aria-describedby={described('scope')}
                  onChange={(e) => {
                    const vault = e.target.value;
                    // Sources belong to a vault: another vault's are not offered there.
                    setDraft((d) => ({ ...d, vault, note: '', sources: [blankSource()] }));
                  }}
                >
                  {session.vaults.write.map((v) => (
                    <option key={v} value={v}>
                      {scopeOf(v)}
                    </option>
                  ))}
                </select>
                {errors('scope')}
              </div>
            ) : (
              errors('scope')
            )}
          </>
        ) : null}

        <div
          id={id('basis')}
          tabIndex={-1}
          role="group"
          aria-labelledby={id('basis-label')}
          className="flex flex-col gap-2"
        >
          <p id={id('basis-label')} className={LABEL}>
            How do you know it?
          </p>
          <Choice
            label="How do you know it?"
            name={id('evidence')}
            options={basis}
            value={draft.evidence}
            onChange={(evidence) => {
              setDraft((d) => ({ ...d, evidence }));
            }}
          />
          {draft.evidence === 'unsourced' ? (
            <div>
              <label htmlFor={id('where')} className={LABEL}>
                Where or when was this said?
              </label>
              <input
                id={id('where')}
                className={INPUT}
                value={draft.unsourced}
                readOnly={busy}
                placeholder="planning call, 17 December"
                autoComplete="off"
                aria-invalid={of('basis').length > 0 || undefined}
                aria-describedby={described('basis')}
                onChange={(e) => {
                  const unsourced = e.target.value;
                  setDraft((d) => ({ ...d, unsourced }));
                }}
              />
            </div>
          ) : null}
          {draft.evidence === 'sources' ? (
            <Sources
              draft={draft}
              listing={listing}
              id={id('source')}
              invalid={of('basis').length > 0}
              wrong={listed.flatMap((p) => (p.source === undefined ? [] : [p.source]))}
              describedBy={described('basis')}
              onChange={setDraft}
            />
          ) : null}
          {errors('basis')}
        </div>

        <section
          aria-labelledby={id('preview')}
          className="flex flex-col gap-2 rounded-lg border border-line p-3"
        >
          <h3 id={id('preview')} className={LABEL}>
            Preview
          </h3>
          <p className="text-md break-words text-fg">
            {plainText(`- [${draft.category || 'note'}] ${draft.text.trim() || '…'}`)}
          </p>
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
            <Fact label="Written by">
              {identityName(session.caller.actor)}, today
              {session.caller.identity_trust === 'local'
                ? ' (the name this server was started with, not proven)'
                : ''}
            </Fact>
            <Fact label="Who can see it">{scope}</Fact>
            <Fact label="How it is known">{basisOf(draft, chosen, anchors)}</Fact>
            <Fact label="Kept in">{kept}</Fact>
          </dl>
          <details className="text-sm text-fg-muted">
            <summary className="inline-flex min-h-8 cursor-pointer items-center">
              The exact line
            </summary>
            <p className="font-mono text-mono break-words text-fg">{previewLine(draft)}</p>
          </details>
        </section>
      </div>

      {/* Always in sight, however long the form: who writes, and who will see it. */}
      <p className="border-t border-line px-6 pt-3 text-sm text-fg-muted">
        Saving as <span className="font-medium text-fg">{identityName(session.caller.actor)}</span>.{' '}
        <span className="font-medium text-fg">{scope}</span>.
      </p>
      <div className="flex flex-wrap items-center justify-between gap-3 px-6 pt-2 pb-4">
        <p className="flex items-center gap-1 text-sm text-fg-muted">
          <Kbd>{modKeyLabel()}</Kbd>
          <Kbd>Enter</Kbd>
          <span className="ml-1">to save</span>
        </p>
        <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
          <p
            id={id('waiting')}
            aria-live="polite"
            className="max-w-72 text-end text-sm text-fg-muted"
          >
            {busy ? (sent ? 'Sent: it can no longer be cancelled.' : reading) : waiting}
          </p>
          <Button onClick={onCancel} disabled={sent}>
            Cancel
          </Button>
          {/* Never `disabled`: it keeps the focus, and Escape, while the write runs. */}
          <Button
            variant="primary"
            onClick={(event) => {
              // The second click of a double click may land on a comparison just shown.
              if (event.detail < 2) void submit();
            }}
            aria-disabled={busy || waiting !== undefined || undefined}
            aria-describedby={busy || waiting !== undefined ? id('waiting') : undefined}
            aria-keyshortcuts="Meta+Enter Control+Enter"
            className="aria-disabled:cursor-not-allowed aria-disabled:border-line-control aria-disabled:bg-surface-2 aria-disabled:text-fg-subtle aria-disabled:hover:bg-surface-2"
          >
            {busy ? 'Saving' : 'Save'}
          </Button>
        </div>
      </div>
    </form>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-fg-muted">{label}</dt>
      <dd className="min-w-0 break-words text-fg">{children}</dd>
    </>
  );
}

/** The original line's sources to confirm one by one, and one of the vault's to pick. */
function Sources({
  draft,
  listing,
  id,
  invalid,
  wrong,
  describedBy,
  onChange,
}: {
  draft: Draft;
  listing: ReturnType<typeof useVaultListing>;
  id: string;
  invalid: boolean;
  /** The keys of the sources a problem names; none when it is about all of them. */
  wrong: readonly string[];
  describedBy: string | undefined;
  onChange: (update: (draft: Draft) => Draft) => void;
}) {
  const known = listing.sources;
  const originals = draft.sources.filter((s) => s.original);
  const extra = draft.sources.find((s) => !s.original);
  const isWrong = (key: string | undefined) =>
    invalid && (wrong.length === 0 || (key !== undefined && wrong.includes(key)));
  // A title two sources share would not say which: those are cited by their path.
  const shared = new Set(
    known.map((k) => k.title).filter((title, i, all) => all.indexOf(title) !== i),
  );
  const knownValues = new Set(known.map((k) => (shared.has(k.title) ? k.path : k.title)));
  const extraTitle = extra?.title ?? '';
  const hasUnlisted = extraTitle !== '' && !knownValues.has(extraTitle);
  return (
    <div className="flex flex-col gap-2">
      {originals.length > 0 ? (
        <ul aria-label="Sources of the earlier version" className="flex flex-col gap-1">
          {originals.map((s, i) => (
            <li key={s.key}>
              <label className="flex min-h-9 cursor-pointer items-center gap-2 text-md text-fg">
                <input
                  type="checkbox"
                  id={`${id}-${String(i)}`}
                  className="size-4 accent-(--accent)"
                  aria-invalid={(s.checked && isWrong(s.key)) || undefined}
                  aria-describedby={s.checked && isWrong(s.key) ? describedBy : undefined}
                  checked={s.checked}
                  onChange={(e) => {
                    const { checked } = e.target;
                    onChange((d) => ({
                      ...d,
                      sources: d.sources.map((o) => (o.key === s.key ? { ...o, checked } : o)),
                    }));
                  }}
                />
                <span className="min-w-0 break-words">
                  {s.title}
                  {s.at ? `, ${placeText(s.at)}` : ''} says this too
                </span>
              </label>
            </li>
          ))}
        </ul>
      ) : null}
      {known.length > 0 || hasUnlisted ? (
        <div>
          <label htmlFor={id} className={LABEL}>
            {originals.length > 0 ? 'Another source' : 'Source'}
          </label>
          <select
            id={id}
            className={INPUT}
            value={extraTitle}
            aria-invalid={isWrong(extra?.key) || undefined}
            aria-describedby={isWrong(extra?.key) ? describedBy : undefined}
            onChange={(e) => {
              const title = e.target.value;
              onChange((d) => ({
                ...d,
                sources: [
                  ...d.sources.filter((s) => s.original),
                  { ...(d.sources.find((s) => !s.original) ?? blankSource()), title },
                ],
              }));
            }}
          >
            <option value="">{originals.length > 0 ? 'None' : 'Choose a source'}</option>
            {hasUnlisted ? <option value={extraTitle}>{extraTitle}</option> : null}
            {known.map((k) => (
              <option key={k.path} value={shared.has(k.title) ? k.path : k.title}>
                {shared.has(k.title) ? `${k.title} (${k.path})` : k.title}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      {known.length === 0 && listing.state === 'failed' ? (
        <p className="text-sm text-danger">
          The source documents could not be listed.{' '}
          <button
            type="button"
            className="min-h-8 font-medium underline underline-offset-2"
            onClick={listing.retry}
          >
            List them again
          </button>
        </p>
      ) : known.length === 0 && !hasUnlisted && originals.length === 0 ? (
        <p className="text-sm text-fg-muted">
          {listing.state === 'loading'
            ? 'Listing the source documents…'
            : 'No source documents are listed for this vault.'}
        </p>
      ) : null}
    </div>
  );
}
