import { useEffect, useRef, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';

import type { SearchResult } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { AuthorChip, ProvenanceChip, anchorSpans, currentDay, parseLine } from '../provenance';
import { currentText } from '../provenance/plain';
import { hitReplaced, hitReplacements } from '../search/filters';
import { draftOwner } from './access';
import { DISPLAY_LIMIT as SHOW } from './decision-revision';
import { MAX_TEXT, textLength, type Draft } from './draft';
import type { Composer } from './useComposer';

const LIMIT = 20;
const TIMEOUT_MS = 4000;

// Evidence can differ even for the same decision. Keep the original for
// display, and fall back to it for a draft consisting only of anchors.
function wording(text: string) {
  let body = text;
  for (const [start, end] of anchorSpans(text).reverse()) {
    body = body.slice(0, start) + ' ' + body.slice(end);
  }
  return /[\p{L}\p{N}]/u.test(body) ? body.replace(/\s+/g, ' ').trim() : '';
}

function terms(text: string) {
  const tokens = text.match(/[\p{L}\p{M}\p{N}]+/gu) ?? [];
  return new Set(tokens.filter((token) => /^\p{L}/u.test(token)));
}

// Words search requires every term when any line holds them all. Keep
// the original spelling for the server's case folding and leave out
// amounts such as USD500 whenever there are other words to search.
function searchWords(draft: string) {
  const tokens = [...terms(draft)];
  const letters = tokens.filter((word) => !/\p{N}/u.test(word));
  return (
    (letters.length ? letters : tokens)
      .sort((a, b) => b.length - a.length)
      .slice(0, 2)
      .join(' ') || draft
  );
}

// Keep the unit when comparing values such as USD500 and USD750.
function comparisonTerms(text: string) {
  return new Set([...terms(text)].map((word) => word.toLowerCase().replace(/\p{N}+/gu, '#')));
}

function overlap(words: Set<string>, body: string) {
  const other = comparisonTerms(body);
  const shared = [...words].filter((word) => other.has(word)).length;
  return shared / Math.max(1, words.size, other.size);
}

function compare(answer: SearchResult, text: string, vaults: string[]) {
  const draft = wording(text);
  const words = comparisonTerms(draft);
  let incomplete = Boolean(
    !answer.hits ||
    answer.more ||
    answer.cut ||
    answer.unindexed ||
    answer.partial?.length ||
    answer.skipped?.length ||
    (answer.vaults && vaults.some((v) => !answer.vaults?.includes(v))),
  );
  const candidates = (answer.hits ?? []).slice(0, LIMIT).flatMap((hit) => {
    const line = hit.line;
    const loc = line?.loc;
    const raw = hit.text?.[0];
    if (
      hit.scope !== 'notes' ||
      !line ||
      !loc?.line_id ||
      !loc.note ||
      !loc.checksum ||
      !raw ||
      hit.cut ||
      line.cut ||
      loc.cut ||
      hit.loc.cut ||
      !('note' in hit.loc) ||
      hit.loc.vault !== loc.vault ||
      hit.loc.note !== loc.note ||
      hit.loc.line_id !== loc.line_id ||
      hit.loc.checksum !== loc.checksum ||
      !vaults.includes(loc.vault) ||
      (answer.vaults && !answer.vaults.includes(loc.vault))
    ) {
      incomplete = true;
      return [];
    }
    if (line.category !== 'decision') return [];
    const { category, body } = parseLine(raw);
    if (category !== 'decision' || !body) {
      incomplete = true;
      return [];
    }
    const candidate = wording(body);
    const exact = draft ? candidate === draft : body === text;
    const score = exact ? 2 : overlap(words, candidate);
    if (score < 2 / 3) return [];
    const { superseded, later } = hitReplaced(hit, currentDay([line.written]));
    // Corrections are filed as supersedes. Keep the decision as history
    // and cite the replacement without treating its old text as current.
    const by = hitReplacements(hit);
    // Only the citations on screen are capped. Retain every ID for the save check.
    const replacements = by.filter(
      (r) => !r.cut && r.vault === loc.vault && r.note && r.line_id && r.checksum,
    );
    const reviewable = replacements.length === by.length;
    if (!reviewable || replacements.length > SHOW) incomplete = true;
    return [{ exact, score, body, raw, loc, line, superseded, later, replacements, reviewable }];
  });
  candidates.sort((a, b) => Number(a.superseded) - Number(b.superseded) || b.score - a.score);
  return {
    candidates: candidates.slice(0, SHOW),
    incomplete: incomplete || candidates.length > SHOW,
  };
}

interface ReviewProps {
  decision: Composer['decision'];
  field: RefObject<HTMLElement | null>;
  busy: boolean;
}

export function DecisionCheck({
  decision,
  field,
  busy,
  draft,
  words = draft.text,
  destination = [draft.note, draft.title, draft.type],
}: ReviewProps & {
  draft: Draft;
  words?: string;
  destination?: string[];
}) {
  const session = useReadySession();
  const { caller, vaults, cut } = session;
  const { update } = decision;
  const comparison = useRef<HTMLElement>(null);
  useEffect(() => {
    if (update) comparison.current?.focus();
  }, [update]);
  if (update) {
    const { previous, current, corrections } = update;
    return (
      <section
        aria-label="Updated comparison"
        ref={comparison}
        tabIndex={-1}
        className="flex flex-col gap-2 rounded-md border border-line p-3 break-words text-md"
      >
        <h3 role="alert" className="font-medium">
          {current
            ? 'The compared decision changed.'
            : 'The compared decision is no longer in this note.'}
        </h3>
        <p className="text-sm text-fg-muted">
          {previous.loc.vault} · {previous.loc.note} · {previous.loc.line_id}
        </p>
        <p>Previously reviewed</p>
        <p>{previous.raw}</p>
        {current ? (
          <>
            {current.raw !== previous.raw ? <p>{current.raw}</p> : null}
            {update.removed.map((by) => (
              <p key={JSON.stringify(by)}>
                Replacement no longer listed · {by.note} · {by.line_id}
              </p>
            ))}
            {corrections.length === 0 ? <p>No replacement is listed now.</p> : null}
            {current.replacements.slice(0, SHOW).map((by, i) => (
              <div key={JSON.stringify(by)}>
                <p className="text-sm text-fg-muted">
                  Replacement · {by.note} · {by.line_id}
                </p>
                <p>{corrections[i]}</p>
              </div>
            ))}
            {current.replacements.length > SHOW ? (
              <p>Only the first three replacements are shown.</p>
            ) : null}
          </>
        ) : null}
        <p>Your draft, still unsaved</p>
        <p>{draft.text}</p>
        <Button
          disabled={busy}
          onClick={() => {
            decision.accept();
            field.current?.focus();
          }}
        >
          {current ? 'Use updated comparison' : 'Continue without this comparison'}
        </Button>
      </section>
    );
  }
  if (
    draft.kind !== 'new' ||
    draft.category.trim() !== 'decision' ||
    !draft.text.trim() ||
    textLength(draft.text) > MAX_TEXT
  )
    return decision.selected ? (
      <p className="text-sm text-fg-muted">
        The decision you opened will still be checked before saving.
      </p>
    ) : null;

  if (cut || caller.cut || vaults.cut || !vaults.read.length) {
    return (
      <p className="text-sm text-fg-muted">
        No readable vault list available to check related decisions.
      </p>
    );
  }

  // Discard the entire previous check on edits, even when the person changes
  // back before its answer arrives. Topic resolution itself is not an edit.
  const key = JSON.stringify([
    draftOwner(session),
    vaults,
    draft.vault,
    words,
    destination,
    draft.evidence,
    draft.sources,
    draft.unsourced,
    draft.date,
    draft.effectiveFrom,
    draft.effectiveTo,
  ]);
  return (
    <Lookup
      decision={decision}
      field={field}
      busy={busy}
      key={key}
      text={draft.text.trim().replace(/\s+/g, ' ')}
    />
  );
}

function Lookup({ text, decision, field, busy }: ReviewProps & { text: string }) {
  const [index, setIndex] = useState<number>();
  // An edit or permission change can remove this lookup while the form
  // stays mounted. Return just as if the person had closed the dialog.
  const onUnmount = useRef<(() => void) | undefined>(undefined);
  useEffect(() => () => onUnmount.current?.(), []);
  const api = useApi();
  const { vaults } = useReadySession();
  const [request, setRequest] = useState<{ api: typeof api; read: string[]; text: string }>();
  const [result, setResult] = useState<ReturnType<typeof compare> | string>();
  const pending = request !== undefined && !result;

  useEffect(() => {
    if (!request) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      controller.abort();
      setResult('The check timed out.');
    }, TIMEOUT_MS);
    const draft = wording(request.text);
    const query = searchWords(draft) || request.text;
    void request.api
      .call(
        'search',
        {
          query,
          ...(!draft ? { mode: 'literal' as const } : {}),
          scope: ['notes'],
          vault: request.read,
          kind: ['decision'],
          limit: LIMIT,
          verbosity: 'detailed',
        },
        { signal: controller.signal },
      )
      .then((answer) => {
        if (!controller.signal.aborted) setResult(compare(answer, request.text, request.read));
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult('Related decisions could not be checked.');
      })
      .finally(() => {
        window.clearTimeout(timer);
      });
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [request]);

  const back = () => {
    onUnmount.current = undefined;
    setIndex(undefined);
    setResult(undefined);
    setRequest(undefined);
    decision.back();
  };

  const matches = typeof result === 'object' ? result.candidates : [];
  const selected = index === undefined ? undefined : matches[index];
  const status = pending
    ? 'Checking readable decisions…'
    : typeof result === 'string'
      ? result
      : result?.incomplete
        ? 'The check was incomplete. Other decisions may exist.'
        : matches.length
          ? 'Compare the wording before you continue.'
          : result
            ? 'No close matches in the decisions checked.'
            : '';

  return (
    <div className="flex flex-col items-start gap-2 text-sm text-fg-muted">
      <Button
        aria-disabled={pending || undefined}
        onClick={() => {
          if (pending) return;
          setResult(undefined);
          setRequest({ api, read: vaults.read, text });
        }}
      >
        Check related decisions
      </Button>
      <p role="status" className="empty:sr-only">
        {status}
      </p>
      {matches.length > 0 ? (
        <ul aria-label="Related decisions" className="flex w-full flex-col gap-2">
          {matches.map(
            ({ exact, body, raw, loc, line, later, superseded, replacements, reviewable }, i) => (
              <li
                key={JSON.stringify(loc)}
                className="rounded-md border border-line p-3 break-words"
              >
                <p className="font-medium">{exact ? 'Same wording' : 'Possible overlap'}</p>
                {exact && body !== text ? <p>Code anchors differ.</p> : null}
                {superseded ? <p className="font-medium">Replaced decision</p> : null}
                <p className="text-md text-fg">{body}</p>
                {line.valid ? (
                  <p>
                    Recorded dates ·{' '}
                    {currentText({ ...line, superseded_by: replacements }, { raw })}
                  </p>
                ) : null}
                {later ? <p>Will be replaced from {later}</p> : null}
                <p>
                  {loc.vault} · {loc.note} · {loc.line_id}
                </p>
                {replacements.slice(0, SHOW).map((by) => (
                  <p key={JSON.stringify(by)}>
                    Replacement · {by.vault} · {by.note} · {by.line_id}
                  </p>
                ))}
                {reviewable ? (
                  <Button
                    disabled={busy}
                    onClick={() => {
                      onUnmount.current = decision.back;
                      setIndex(i);
                      decision.open({ loc, raw, replacements });
                    }}
                  >
                    Open decision
                  </Button>
                ) : (
                  <p>Cannot compare because replacement details are incomplete.</p>
                )}
              </li>
            ),
          )}
        </ul>
      ) : null}
      {selected && decision.comparing
        ? createPortal(
            <Dialog
              title="Compare decisions"
              onClose={back}
              returnFocus={field}
              onKeyDown={(event) => {
                // A portal still bubbles through the form. Keep its shortcuts out.
                event.stopPropagation();
                if (event.key === 'Enter' && (event.ctrlKey || event.metaKey))
                  event.preventDefault();
              }}
            >
              <div className="flex min-h-0 flex-col gap-3 overflow-y-auto px-6 py-4 text-md break-words text-fg">
                <h3 className="font-medium">Your draft</h3>
                <p>{text}</p>
                <h3 className="font-medium">
                  {selected.superseded ? 'Replaced decision' : 'Related decision'}
                </h3>
                <p className="text-sm text-fg-muted">
                  {selected.loc.vault} · {selected.loc.note} · {selected.loc.line_id}
                </p>
                <p className="flex flex-wrap gap-2">
                  <AuthorChip author={selected.line.author} />
                  <ProvenanceChip provenance={selected.line.provenance} />
                </p>
                <p className="font-mono text-mono">{selected.raw}</p>
                {selected.replacements.slice(0, SHOW).map((by) => (
                  <p key={JSON.stringify(by)}>
                    Replacement · {by.vault} · {by.note} · {by.line_id}
                  </p>
                ))}
                {selected.replacements.length > SHOW ? (
                  <p>Only three replacements are shown. All will be checked.</p>
                ) : null}
                <p className="text-sm text-fg-muted">
                  From your last check. This decision will be checked again before saving.
                </p>
              </div>
              <div className="border-t border-line px-6 py-4">
                <Button variant="primary" onClick={back}>
                  Back to draft
                </Button>
              </div>
            </Dialog>,
            document.body,
          )
        : null}
      {result ? <p>You can edit your draft or continue as written.</p> : null}
    </div>
  );
}
