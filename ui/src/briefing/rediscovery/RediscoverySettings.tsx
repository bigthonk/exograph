// What the person can change about the daily memory, and what this browser keeps for it.
// The card shows it folded. It also stands alone, because on most days with nothing to
// offer the card is not there: an app should put it where its other settings are.

import { useId } from 'react';

import { Button } from '../../components/Button';
import { choicesOf, setExcluded, useRediscoveryState } from './state';

export function RediscoverySettings({ viewer, vault }: { viewer: string; vault: string }) {
  const { state, kept, update, forget } = useRediscoveryState(viewer);
  const { dismissed, notes, folders } = choicesOf(state, vault);
  const headingId = useId();
  const excluded = [
    ...folders.map((path) => ({ what: 'folders' as const, path, words: `the folder ${path}` })),
    ...notes.map((path) => ({ what: 'notes' as const, path, words: `the note ${path}` })),
  ];
  return (
    <div className="flex flex-col gap-3 text-md text-fg">
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={!state.off}
          onChange={(event) => {
            const off = !event.target.checked;
            update((s) => ({ ...s, off }));
          }}
        />
        Offer me an older memory each day
      </label>
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={state.onThisDay}
          onChange={(event) => {
            const onThisDay = event.target.checked;
            update((s) => ({ ...s, onThisDay }));
          }}
        />
        Include memories from this day in earlier years
      </label>
      {excluded.length > 0 ? (
        <div>
          <p id={headingId}>Left out of {vault}</p>
          <ul aria-labelledby={headingId} className="mt-1 flex flex-col gap-1">
            {excluded.map(({ what, path, words }) => (
              <li key={`${what}\n${path}`} className="flex flex-wrap items-center gap-2">
                <span className="min-w-0 break-words text-fg-muted">{words}</span>
                <Button
                  variant="ghost"
                  aria-label={`Offer lines of ${words} again`}
                  onClick={() => {
                    update((s) => setExcluded(s, vault, what, path, false));
                  }}
                >
                  Offer again
                </Button>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <p className="text-sm text-fg-muted">
        This browser keeps, for {viewer}: which line was offered on which of the last 30 days, and
        what you snoozed, dismissed ({String(dismissed.length)} in this vault) or left out, as note
        paths, line ids and days. No words of a note. The server keeps none of it.
        {kept ? '' : ' This browser refused to store it, so it lasts only as long as this page.'}
      </p>
      <div>
        <Button onClick={forget}>Forget all of it, for every project</Button>
      </div>
    </div>
  );
}
