import { Suspense, lazy, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router';

import { ApiError } from '../api/client';
import { useReadySession, useSession } from '../app/session-context';
import { atlasSearch } from '../atlas/url';
import { Button } from '../components/Button';
import { Page } from '../components/Page';
import { ServerError } from '../components/RetryLater';
import { bookmarks, forget, save } from './bookmarks';
import type { Place } from './ChangesPanel';
import {
  MAX_PINS,
  reference,
  resolveView,
  sameReach,
  type Pin,
  type Restored,
  type View,
} from './reference';

// Asked for by a button, so the map does not wait for it.
const ChangesPanel = lazy(() => import('./ChangesPanel').catch(() => ({ default: NotLoaded })));

/** In place of the panel, so that a server that is away does not take the map with it. */
function NotLoaded() {
  return (
    <div className="flex flex-col gap-2">
      <p role="alert">
        The changes could not be loaded. Reload the page once the server answers. Removing the
        bookmark also removes its checkpoint.
      </p>
      <Button
        onClick={() => {
          window.location.reload();
        }}
      >
        Reload the page
      </Button>
    </div>
  );
}

export function OpenView({
  hash,
  onOpen,
}: {
  hash: string;
  onOpen: (view: Restored | null) => void;
}) {
  const { api, retry } = useSession();
  const session = useReadySession();
  const navigate = useNavigate();
  const [error, setError] = useState<Error | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const open = async () => {
      onOpen(null);
      const fragment = hash.startsWith('#bookmark=')
        ? bookmarks(session).find((item) => item.id === hash.slice('#bookmark='.length))?.fragment
        : session.mode === 'hosted'
          ? hash.slice(1)
          : undefined;
      if (!fragment) throw new Error('Unavailable');
      // This could be a long-lived tab. Refresh the whole shell if its
      // identity or reach changed, then resolve under that new session.
      const current = await api.session({ signal: controller.signal });
      controller.signal.throwIfAborted();
      if (!sameReach(current, session)) {
        retry();
        return;
      }
      const view = await resolveView(fragment, api, session, controller.signal);
      controller.signal.throwIfAborted();
      if (hash.startsWith('#view=')) view.loc.live = false;
      onOpen(view);
      await navigate({ pathname: '/atlas', search: atlasSearch(view.loc) }, { replace: true });
    };
    void open().catch((failure: unknown) => {
      if (!controller.signal.aborted)
        setError(
          failure instanceof ApiError
            ? failure
            : new Error(
                'This view could not be opened. Check the link, browser profile and server.',
              ),
        );
    });
    return () => {
      controller.abort();
    };
  }, [api, session, navigate, hash, onOpen, retry, attempt]);
  return (
    <Page title="Atlas">
      {error instanceof ApiError && (error.status === 400 || error.status === 403) ? (
        <ServerError error={error} />
      ) : error instanceof ApiError ? (
        <ServerError
          error={error}
          onRetry={() => {
            setError(null);
            setAttempt((n) => n + 1);
          }}
        />
      ) : error ? (
        <p role="alert">{error.message}</p>
      ) : (
        <p role="status">Opening saved view…</p>
      )}
      <Link className="text-accent underline" to="/atlas">
        Back to Atlas
      </Link>
    </Page>
  );
}

interface Props {
  view: View;
  categoryVaults: () => string[];
  onSelect: (pin: Pin | Place) => void;
  restored: boolean;
  ready: boolean;
}

export function SavedViews({ view, categoryVaults, onSelect, restored, ready }: Props) {
  const session = useReadySession();
  const load = () => {
    try {
      return bookmarks(session);
    } catch {
      return null;
    }
  };
  const [items, setItems] = useState(load);
  const [name, setName] = useState('');
  const [error, setError] = useState('');
  /** The bookmark whose changes are shown. */
  const [checking, setChecking] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState<{
    url: string;
    selection: string;
    filters: View['filters'];
    pins: Pin[];
  } | null>(null);
  const [pins, setPins] = useState(view.pins);
  const selection = JSON.stringify([view.loc, view.centre]);
  const { vault, note } = view.loc;
  const pinned = pins.some((p) => p.vault === vault && p.path === note);
  const full = pins.length >= MAX_PINS;

  async function capture(share: boolean) {
    setBusy(true);
    setError('');
    setLink(null);
    try {
      const loc = share ? { ...view.loc, live: false } : view.loc;
      const fragment = await reference({ ...view, loc, pins }, session.mode, categoryVaults());
      if (share) {
        setLink({
          url: window.location.origin + '/atlas#' + fragment,
          selection,
          filters: view.filters,
          pins,
        });
      } else {
        const label = name.trim();
        if (bookmarks(session).some((item) => item.name === label)) {
          setError('Choose another name or remove the existing bookmark.');
          return;
        }
        save(session, label, fragment);
        setItems(load());
        setName('');
      }
    } catch (failure) {
      setError(
        failure instanceof RangeError
          ? failure.message
          : 'Could not save this view. Check browser storage and use a secure connection or localhost.',
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <details open={restored} className="border-b border-line text-sm">
      <summary
        id="atlas-saved-views"
        className="cursor-pointer px-4 py-3 font-semibold hover:bg-surface-2"
      >
        Saved views
      </summary>
      <div className="flex flex-col gap-2 px-3 pb-3">
        <Button
          disabled={!note || !vault || (full && !pinned)}
          onClick={() => {
            if (vault && note)
              setPins(
                pinned
                  ? pins.filter((p) => p.vault !== vault || p.path !== note)
                  : [...pins, { vault, path: note }],
              );
          }}
        >
          {pinned ? 'Unpin selected note' : 'Pin selected note'}
        </Button>
        {full ? <p>Up to {MAX_PINS} pins per view.</p> : null}
        {pins.length ? (
          <p className="text-fg-muted">Save a new view to keep changes to your pins.</p>
        ) : null}
        {pins.length ? (
          <ul aria-label="Pinned notes">
            {pins.map((pin) => (
              <li key={JSON.stringify(pin)} className="flex items-center gap-1">
                <button
                  type="button"
                  className="flex-1 py-1 text-left break-all text-accent hover:underline"
                  onClick={() => {
                    onSelect(pin);
                  }}
                >
                  {pin.vault} / {pin.path}
                </button>
                <Button
                  variant="ghost"
                  aria-label={`Unpin ${pin.vault} / ${pin.path}`}
                  onClick={() => {
                    setPins(pins.filter((p) => p !== pin));
                  }}
                >
                  ×
                </Button>
              </li>
            ))}
          </ul>
        ) : null}
        <form
          className="flex flex-col gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            if (name.trim() && ready && !busy) void capture(false);
          }}
        >
          <label htmlFor="atlas-view-name">View name</label>
          <input
            id="atlas-view-name"
            onKeyDown={(event) => {
              if (event.key === 'Escape') event.stopPropagation();
            }}
            className="min-h-8 rounded-md border border-line-control bg-surface-2 px-2 py-1"
            value={name}
            maxLength={80}
            disabled={busy}
            onChange={(event) => {
              setName(event.target.value);
            }}
          />
          <Button variant="primary" type="submit" disabled={!name.trim() || !ready || busy}>
            Save view
          </Button>
          {!ready ? (
            <p role="status">
              Wait for the map and selection to load. If a note is missing, clear the selection.
            </p>
          ) : null}
        </form>
        <p className="text-fg-muted">
          Bookmarks stay in this browser.{' '}
          {session.mode === 'local' ? 'Use the same root and port.' : 'Return on the same server.'}{' '}
          Other roots on this origin can show the same names.
        </p>
        {items ? (
          <ul aria-label="Local bookmarks">
            {items.map((item) => (
              <li key={item.id}>
                <div className="flex items-center gap-1">
                  <Link
                    className="min-w-0 flex-1 py-1 wrap-anywhere text-accent hover:underline"
                    to={'/atlas#bookmark=' + item.id}
                  >
                    {item.name}
                  </Link>
                  <button
                    type="button"
                    className="rounded-md px-2 py-1 text-fg-muted underline hover:bg-surface-2 hover:text-fg"
                    aria-label={'Changes in ' + item.name}
                    aria-expanded={checking === item.id}
                    onClick={() => {
                      setChecking(checking === item.id ? null : item.id);
                    }}
                  >
                    Changes
                  </button>
                  <Button
                    variant="ghost"
                    aria-label={'Remove ' + item.name}
                    onClick={() => {
                      try {
                        forget(session, item.id);
                        setItems(load());
                      } catch {
                        setError('Could not remove this bookmark.');
                      }
                    }}
                  >
                    ×
                  </Button>
                </div>
                {checking === item.id ? (
                  <Suspense fallback={<p role="status">Checking this view…</p>}>
                    <ChangesPanel bookmark={item} onSelect={onSelect} />
                  </Suspense>
                ) : null}
              </li>
            ))}
          </ul>
        ) : (
          <p>Browser storage is unavailable.</p>
        )}
        {session.mode === 'hosted' ? (
          <>
            <Button
              disabled={!ready || busy}
              onClick={() => {
                void capture(true);
              }}
            >
              Share current view
            </Button>
            <p className="text-fg-muted">
              For signed-in readers on this server. Each sees only what they can read.
            </p>
            {link &&
            link.selection === selection &&
            link.filters === view.filters &&
            link.pins === pins ? (
              <input
                readOnly
                className="min-h-8 rounded-md border border-line-control bg-surface-2 px-2 py-1"
                aria-label="View reference"
                onFocus={(event) => {
                  event.currentTarget.select();
                }}
                value={link.url}
              />
            ) : null}
          </>
        ) : null}
        {error ? <p role="alert">{error}</p> : null}
      </div>
    </details>
  );
}
