import { useEffect, useState } from 'react';

import type { SearchResult } from '../api/generated';
import { useApi, useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { AuthorChip, ProvenanceChip, parseLine } from '../provenance';
import { MAX_TEXT, textLength, type Draft } from './draft';

const LIMIT = 20;
const SHOW = 3;
const TIMEOUT_MS = 4000;

// Search the decision's words, independent of its title or amount. Compare bodies
// locally too: a search hit can owe its rank to its stamp or source.
function terms(text: string) {
  return new Set(text.toLowerCase().match(/[\p{L}\p{M}]+/gu));
}

function overlaps(words: Set<string>, body: string) {
  const other = terms(body);
  const shared = [...words].filter((word) => other.has(word)).length;
  return shared > 0 && shared * 3 >= Math.max(words.size, other.size) * 2;
}

function compare(answer: SearchResult, text: string, vaults: string[]) {
  const words = terms(text);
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
      !vaults.includes(loc.vault)
    ) {
      incomplete = true;
      return [];
    }
    if (line.category !== 'decision' || line.superseded_by?.length || hit.superseded_by?.length)
      return [];
    const { category, body } = parseLine(raw);
    if (category !== 'decision' || !body) {
      incomplete = true;
      return [];
    }
    const exact = body === text;
    if (!exact && !overlaps(words, body)) return [];
    return [{ exact, body, raw, loc, line }];
  });
  candidates.sort((a, b) => Number(b.exact) - Number(a.exact));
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
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<ReturnType<typeof compare> | string>();
  const pending = attempt > 0 && !result;

  useEffect(() => {
    if (!attempt) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      controller.abort();
      setResult('The check timed out.');
    }, TIMEOUT_MS);
    const query = [...terms(text)].slice(0, 12).join(' ') || text;
    void api
      .call(
        'search',
        {
          query,
          scope: ['notes'],
          vault: vaults.read,
          kind: ['decision'],
          limit: LIMIT,
          verbosity: 'detailed',
        },
        { signal: controller.signal },
      )
      .then((answer) => {
        if (!controller.signal.aborted) setResult(compare(answer, text, vaults.read));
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
  }, [api, attempt, text, vaults.read]);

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
          setAttempt((n) => n + 1);
        }}
      >
        Check related decisions
      </Button>
      <p role="status" className="empty:sr-only">
        {status}
      </p>
      {matches.length > 0 ? (
        <ul aria-label="Related decisions" className="flex w-full flex-col gap-2">
          {matches.map(({ exact, body, raw, loc, line }) => (
            <li key={JSON.stringify(loc)} className="rounded-md border border-line p-3 break-words">
              <p className="font-medium">{exact ? 'Same wording' : 'Possible overlap'}</p>
              <p className="text-md text-fg">{body}</p>
              <p>
                {loc.vault} · {loc.note} · {loc.line_id}
              </p>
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
