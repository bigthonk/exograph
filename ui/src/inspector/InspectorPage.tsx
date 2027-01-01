import { useCallback, useEffect, useState } from 'react';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router';

import { InspectorIcon } from '../components/icons';
import { Page } from '../components/Page';
import { EmptyState } from '../components/states';
import { useReadySession } from '../app/session-context';
import { CodeReader } from '../provenance';
import { AsOfBar, BadAsOf } from './AsOfBar';
import { NewNoteComposer } from './NewNote';
import { appendedOf, newNoteBlocked } from './new-note';
import { NoteInspector } from './NoteInspector';
import { useAsOf } from './useAsOf';

const DESCRIPTION =
  'Every line of a note: who wrote it, for whom, on what evidence, and what replaced it.';

/**
 * `/inspect?vault=<id>&note=<path>&line=<line_id>&as_of=<when>`: one note, line by line
 * (design spec 2, 8.3). `/inspect?anchor=<code://…>` opens the code reader for an anchor
 * (8.2, 13.15). `/inspect?compose=new` with no note opens the New observation composer
 * for any note the person may write, new or not (5, 8.4).
 */
export default function InspectorPage() {
  const [params, setParams] = useSearchParams();
  const anchor = params.get('anchor');
  const note = params.get('note');
  const vault = params.get('vault') ?? undefined;
  const asOfParam = params.get('as_of') ?? undefined;
  const { asOf, bad } = useAsOf(asOfParam);
  const session = useReadySession();
  const location = useLocation();
  const navigate = useNavigate();
  // A write from the composer on its own, handed to the note's view once.
  const appended = appendedOf(location.state);
  useEffect(() => {
    // Read once: a reload or Back does not announce the write again.
    if (appended) void navigate(location, { replace: true, state: null });
  }, [appended, location, navigate]);

  // A new note is a new view: selection and pending writes start over. The address
  // naming the same note by its vault and path once it is found (by its title, say) is
  // not a new note, and neither is a new date: the note is read once.
  const asked = JSON.stringify([vault ?? null, note]);
  const [view, setView] = useState({ id: 0, asked, resolved: '' });
  if (asked !== view.asked && asked !== view.resolved) {
    setView({ id: view.id + 1, asked, resolved: '' });
  }
  const resolved = useCallback((vaultId: string, path: string) => {
    setView((v) => ({ ...v, resolved: JSON.stringify([vaultId, path]) }));
  }, []);

  // The bar is always on the Inspector (spec 4); with no note there are no ticks, and
  // the date field and Now still set `as_of`.
  const setAsOf = (next: string | undefined) => {
    setParams((current) => {
      const changed = new URLSearchParams(current);
      if (next) changed.set('as_of', next);
      else changed.delete('as_of');
      return changed;
    });
  };
  const bar = <AsOfBar ticks={[]} asOf={asOf} onChange={setAsOf} />;
  const badDate = bad ? (
    <BadAsOf
      value={bad}
      onNow={() => {
        setAsOf(undefined);
      }}
    />
  ) : null;

  if (anchor) {
    return (
      <Page
        title="Inspector"
        description="A span of code at a commit, and the notes that cite it."
        wide
      >
        {badDate}
        <CodeReader anchor={anchor} asOf={asOf} />
        {bar}
      </Page>
    );
  }

  if (!note) {
    const composing = params.get('compose') === 'new';
    const blocked = composing ? newNoteBlocked(session, asOf) : undefined;
    return (
      <Page title="Inspector" description={DESCRIPTION} wide>
        {badDate}
        <div className="rounded-lg border border-dashed border-line-control bg-surface">
          <EmptyState
            icon={<InspectorIcon size={22} />}
            title="Pick a note to inspect."
            action={
              <Link
                to="/search"
                className="inline-flex min-h-9 items-center rounded-md border border-line-control bg-surface px-3 py-1 text-md font-medium text-fg hover:bg-surface-2"
              >
                Open Search
              </Link>
            }
          >
            {blocked ?? 'Open a note from the Atlas or Search, or find one in the command palette.'}
          </EmptyState>
        </div>
        {composing && blocked === undefined ? <NewNoteComposer /> : null}
        {bar}
      </Page>
    );
  }

  return (
    <Page title="Inspector" description={DESCRIPTION} wide>
      <NoteInspector
        key={view.id}
        note={note}
        vault={vault}
        asOf={asOfParam}
        onResolved={resolved}
        appended={appended}
      />
    </Page>
  );
}
