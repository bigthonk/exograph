import { useEffect, useMemo, useRef, useState } from 'react';

import { useApi, useReadySession } from '../app/session-context';
import { inspectHref } from '../provenance/model';
import {
  parseCitation,
  resolveCitation,
  unavailable,
  type Citation,
  type Resolution,
} from './citation';
import type { Command } from './types';
import { PALETTE_DEBOUNCE_MS } from './usePaletteHits';

function status(title: string): Command {
  return {
    id: 'citation.status',
    title,
    group: 'Citation',
    disabled: true,
    wrap: 'whole',
    run: () => {},
  };
}

export function useCitation(query: string, close: () => void): Command[] | null {
  const api = useApi();
  const opening = useRef<AbortSignal | null>(null);
  const session = useReadySession();
  const parsed = useMemo(() => parseCitation(query, session), [query, session]);
  const [pick, setPick] = useState<{ from: Citation; scoped: Citation } | null>(null);
  const citation = pick?.from === parsed ? pick.scoped : parsed;
  const [answer, setAnswer] = useState<{
    citation: Citation;
    result: Resolution;
    signal: AbortSignal;
  } | null>(null);

  useEffect(() => {
    if (!citation || typeof citation === 'string') return;
    const controller = new AbortController();
    const { signal } = controller;
    const timer = window.setTimeout(() => {
      void resolveCitation(api, session, citation, signal).then((result) => {
        if (!signal.aborted) setAnswer({ citation, result, signal });
      });
    }, PALETTE_DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [api, session, citation]);

  if (citation === null) return null;
  if (typeof citation === 'string') return [status(citation)];
  if (answer?.citation !== citation) return [status('Checking citation…')];
  const { result, signal } = answer;
  const chooseAgain: Command[] = citation.choice
    ? [
        {
          id: 'citation.choose',
          title: 'Check another note with this name',
          group: 'Citation',
          stayOpen: true,
          run: () => setPick(null),
        },
      ]
    : [];
  if ('message' in result) return [status(result.message), ...chooseAgain];
  const suffix = citation.line ? '#^' + citation.line : '';
  if ('choices' in result)
    return [
      status('Choose a vault and path with the arrow keys. Press Enter to preview.'),
      ...result.choices.map(({ vault, note }): Command => ({
        id: JSON.stringify([vault, note]),
        title: 'Preview ' + note,
        subtitle: vault,
        group: 'Citation',
        wrap: 'whole',
        stayOpen: true,
        run: () => setPick({ from: citation, scoped: { ...citation, choice: { vault, note } } }),
      })),
    ];

  const repeated = 'occurrences' in result;
  const { vault, note } = repeated ? result.scope : result.found;
  const address = vault + ' · ' + note + suffix;
  const previews: Command[] = [];
  if (repeated) {
    const count = result.occurrences.length;
    previews.push(
      status(
        result.incomplete
          ? 'Could not verify uniqueness within 25 reads. More occurrences may follow.'
          : `${String(count)} occurrences share this line ID. The Inspector link cannot select a specific occurrence.`,
      ),
      ...result.occurrences.map(({ number, provenance, preview }, index): Command => ({
        ...status('Occurrence ' + String(index + 1)),
        id: 'citation.line.' + String(number),
        subtitle: address + ' · ' + provenance,
        preview,
      })),
    );
    if (result.incomplete) return [...previews, ...chooseAgain];
  }
  const line = repeated ? undefined : citation.line;
  return [
    ...previews,
    {
      id: 'citation.open',
      title: repeated
        ? 'Open note without selecting a line'
        : line
          ? 'Open exact line'
          : 'Open exact note',
      subtitle: repeated ? vault + ' · ' + note : address,
      ...(!repeated && result.preview ? { preview: result.preview } : {}),
      group: 'Citation',
      wrap: 'whole',
      stayOpen: true,
      run: ({ navigate }) => {
        // Access and title resolution can change while the palette is open.
        if (signal.aborted || opening.current === signal) return;
        opening.current = signal;
        setAnswer(null);
        void resolveCitation(api, session, citation, signal).then((checked) => {
          if (signal.aborted) return;
          // Compare the entire normalized result, including the checksum and
          // write provenance in file order, even for a note-only fallback.
          if (JSON.stringify(checked) === JSON.stringify(result)) {
            close();
            navigate(inspectHref({ vault, note, line }) + '&via=citation');
          } else {
            setAnswer({
              citation,
              signal,
              result:
                'found' in checked || 'occurrences' in checked ? { message: unavailable } : checked,
            });
          }
        });
      },
    },
    ...chooseAgain,
  ];
}
