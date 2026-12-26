import { useEffect, useState } from 'react';

import type { SearchResult } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { AuthorChip, ProvenanceChip, anchorSpans, currentDay, parseLine } from '../provenance';
import { currentText } from '../provenance/plain';
import { hitReplaced, hitReplacements } from '../search/filters';
import { MAX_TEXT, textLength, type Draft } from './draft';

const LIMIT = 20;
const SHOW = 3;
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
      !raw ||
      hit.cut ||
      line.cut ||
      loc.cut ||
      hit.loc.cut ||
      !('note' in hit.loc) ||
      hit.loc.vault !== loc.vault ||
      hit.loc.note !== loc.note ||
      hit.loc.line_id !== loc.line_id ||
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
    const replacements = by
      .filter((r) => !r.cut && r.vault === loc.vault && r.note && r.line_id)
      .slice(0, SHOW);
    if (replacements.length !== by.length) incomplete = true;
    return [{ exact, score, body, raw, loc, line, superseded, later, replacements }];
  });
  candidates.sort((a, b) => Number(a.superseded) - Number(b.superseded) || b.score - a.score);
  return {
    candidates: candidates.slice(0, SHOW),
    incomplete: incomplete || candidates.length > SHOW,
  };
}

export function DecisionCheck({
  draft,
  words = draft.text,
  destination = [draft.note, draft.title, draft.type],
}: {
  draft: Draft;
  words?: string;
  destination?: string[];
}) {
  const { caller, vaults, cut } = useReadySession();
  if (
    draft.kind !== 'new' ||
    draft.category.trim() !== 'decision' ||
    !draft.text.trim() ||
    textLength(draft.text) > MAX_TEXT
  )
    return null;

  if (cut || vaults.cut || !vaults.read.length) {
    return (
      <p className="text-sm text-fg-muted">
        No readable vault list available to check related decisions.
      </p>
    );
  }

  // Discard the entire previous check on edits, even when the person changes
  // back before its answer arrives. Topic resolution itself is not an edit.
  const key = JSON.stringify([
    caller,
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
  return <Lookup key={key} text={draft.text.trim().replace(/\s+/g, ' ')} />;
}

function Lookup({ text }: { text: string }) {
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

  const matches = typeof result === 'object' ? result.candidates : [];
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
          {matches.map(({ exact, body, raw, loc, line, later, superseded, replacements }) => (
            <li key={JSON.stringify(loc)} className="rounded-md border border-line p-3 break-words">
              <p className="font-medium">{exact ? 'Same wording' : 'Possible overlap'}</p>
              {exact && body !== text ? <p>Code anchors differ.</p> : null}
              {superseded ? <p className="font-medium">Replaced decision</p> : null}
              <p className="text-md text-fg">{body}</p>
              {line.valid ? (
                <p>
                  Recorded dates · {currentText({ ...line, superseded_by: replacements }, { raw })}
                </p>
              ) : null}
              {later ? <p>Will be replaced from {later}</p> : null}
              <p>
                {loc.vault} · {loc.note} · {loc.line_id}
              </p>
              {replacements.map((by) => (
                <p key={JSON.stringify(by)}>
                  Replacement · {by.vault} · {by.note} · {by.line_id}
                </p>
              ))}
              <details>
                <summary className="min-h-8 cursor-pointer py-1 font-medium text-accent">
                  Open decision
                </summary>
                <p className="flex flex-wrap gap-2">
                  <AuthorChip author={line.author} />
                  <ProvenanceChip provenance={line.provenance} />
                </p>
                <p className="mt-1 font-mono text-mono text-fg">{raw}</p>
              </details>
            </li>
          ))}
        </ul>
      ) : null}
      {result ? <p>You can edit your draft or continue as written.</p> : null}
    </div>
  );
}
