// "Search notes on this map": the field above the map, in the overview and in the results. It
// takes the words and the tokens Search takes (design spec 8.2).

import { useId, useState, type Ref } from 'react';

import { Button } from '../../components/Button';
import { SearchIcon } from '../../components/icons';
import { formatTypedQuery, type SearchState } from '../../search/grammar';
import { refusal, typedRequest } from './request';

export function SearchBar({
  state,
  field,
  hidden = false,
  onSearch,
  onClear,
}: {
  /** The search shown, or the facets the map's filters stand for. */
  state: SearchState;
  field: Ref<HTMLInputElement>;
  /** The map's filters show no vault: a search must name one, or it would search them all. */
  hidden?: boolean;
  onSearch: (state: SearchState) => void;
  /** Back to the overview, while results are shown. */
  onClear: (() => void) | null;
}) {
  // The day has its own control, so the field does not repeat it.
  const text = formatTypedQuery({ ...state, as_of: '' });
  const [draft, setDraft] = useState(text);
  const [seen, setSeen] = useState(text);
  const [why, setWhy] = useState<string | null>(null);
  const id = useId();
  if (seen !== text) {
    setSeen(text);
    setDraft(text);
    setWhy(null);
  }
  return (
    <form
      role="search"
      aria-label="Search notes on this map"
      className="border-b border-line bg-surface px-3 py-2"
      onSubmit={(event) => {
        event.preventDefault();
        const next = typedRequest(draft, state);
        const refused =
          refusal(next) ??
          (hidden && next.vault.length === 0
            ? 'Your filters hide every vault. Show one, or name it here, such as vault:org.'
            : null);
        setWhy(refused);
        if (refused !== null) return;
        // A day typed here moves to the day's own control, which has the last word on it.
        setDraft(formatTypedQuery({ ...next, as_of: '' }));
        onSearch(next);
      }}
    >
      <div className="flex flex-wrap items-center gap-2">
        <label htmlFor={id} className="sr-only">
          Search notes on this map
        </label>
        <div className="flex min-w-0 flex-1 basis-52 items-center gap-2 rounded-md border border-line-control bg-surface px-3 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus">
          <SearchIcon className="shrink-0 text-fg-subtle" />
          <input
            ref={field}
            id={id}
            value={draft}
            onChange={(event) => {
              setDraft(event.target.value);
            }}
            aria-invalid={why !== null || undefined}
            aria-describedby={why !== null ? `${id}-why` : undefined}
            placeholder="Search notes on this map"
            className="min-h-9 w-full min-w-0 bg-transparent py-1 text-md text-fg outline-none placeholder:text-fg-subtle"
            spellCheck={false}
            autoComplete="off"
          />
        </div>
        <Button type="submit" variant={onClear ? 'secondary' : 'primary'}>
          Search
        </Button>
        {onClear ? <Button onClick={onClear}>Clear search</Button> : null}
      </div>
      {why !== null ? (
        <p id={`${id}-why`} role="alert" className="mt-1 text-sm text-danger">
          {why}
        </p>
      ) : null}
    </form>
  );
}
