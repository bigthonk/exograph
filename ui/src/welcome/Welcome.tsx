import { useRef, useState, type ReactNode } from 'react';
import { Link, useNavigate } from 'react-router';

import { useToolQuery } from '../api/hooks';
import { useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import { CompassIcon, MonitorIcon, NewNoteIcon } from '../components/icons';
import { Page } from '../components/Page';
import { ServerError } from '../components/RetryLater';
import { LoadingState } from '../components/states';
import { isSinglePerson } from '../inspector/gate';
import { useOverlay } from '../keyboard/useOverlay';
import { Sample } from './Sample';

const actions = [
  {
    title: 'Try the sample',
    description: 'Correct a release decision and see how the evidence stays with it.',
    icon: CompassIcon,
  },
  {
    title: 'Connect a client',
    description: 'Let your assistant remember a decision for your next conversation.',
    icon: MonitorIcon,
  },
  {
    title: 'Bring notes',
    description: 'Make your existing Markdown searchable while keeping the originals.',
    icon: NewNoteIcon,
  },
] as const;

type Action = (typeof actions)[number]['title'];

function Connect() {
  const session = useReadySession();
  return session.mode === 'local' ? (
    <>
      <p>
        For a personal root created with <code>exograph init</code>, restart your assistant and
        check its MCP servers for Exograph.
      </p>
      <p>
        If it’s missing, open a terminal in the directory containing this memory’s
        <code> exograph.toml</code>. Run <code>exograph init --help</code> to list supported
        clients. For example, to register Cursor for a personal root, run
      </p>
      <code className="rounded-md bg-surface-2 p-3 text-fg">
        exograph init --root . --client cursor
      </code>
      <p>
        Restart the client and ask it to check Exograph’s status. Confirm the organisation and
        vaults before saving anything.
      </p>
    </>
  ) : (
    <p>
      Ask the server administrator for the MCP address and a separate credential for your assistant.
      Add them in the client’s MCP settings. Keep your browser token private.
    </p>
  );
}

function BringNotes() {
  const session = useReadySession();
  const personal = session.vaults.write.find(
    (vault) => vault === session.caller.actor.replace('person:', 'person/'),
  );
  return session.mode === 'local' && personal ? (
    <>
      <p>
        In the directory containing this memory’s <code>exograph.toml</code>, open your personal
        vault. If it doesn’t exist, create it and run <code>git init</code> inside it.
      </p>
      <code className="rounded-md bg-surface-2 p-3 text-fg">vaults/{personal}/sources/</code>
      <p>
        Copy your Markdown files into a new folder under <code>sources/</code>. Keep the originals
        and avoid symbolic links. Exograph indexes the copies as read-only sources.
      </p>
      <p>
        The running server indexes changes in the background. Open{' '}
        <Link className="text-accent underline" to="/search">
          Search
        </Link>{' '}
        and look for a phrase from a copied note.
      </p>
    </>
  ) : (
    <p>
      Ask the root owner to help import Markdown under <code>sources/</code> in a vault you can
      read. Check who else can read that vault before sharing any files.
    </p>
  );
}

/** Graph counts derived notes only. Mount a fresh status query on each empty
 * overview so an earlier visit cannot hide newly indexed sources or repos. */
export function Welcome({
  onOpenAtlas,
  children,
}: {
  onOpenAtlas: () => void;
  children: ReactNode;
}) {
  const { data, error, loading, reload } = useToolQuery('status', {});
  if (error || loading || !data) {
    return (
      <Page title="Atlas">
        {error ? (
          <ServerError error={error} onRetry={reload} />
        ) : (
          <LoadingState label="Checking memory" />
        )}
      </Page>
    );
  }
  const { notes, skipped } = data.vault;
  if (notes || skipped.unreadable || skipped.oversize || data.totals.repos) return children;
  return <WelcomeScreen onOpenAtlas={onOpenAtlas} />;
}

function WelcomeScreen({ onOpenAtlas }: { onOpenAtlas: () => void }) {
  const session = useReadySession();
  const navigate = useNavigate();
  const [action, setAction] = useState<Action | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  useOverlay(action !== null);
  const close = () => setAction(null);

  return (
    <>
      <div inert={action !== null}>
        <Page
          title="Welcome to Exograph"
          description="Keep decisions, their authors and the evidence behind them in one place."
        >
          <div className="grid gap-4 lg:grid-cols-3">
            {actions.map(({ title, description, icon: Icon }) => (
              <section
                key={title}
                className="flex min-w-0 flex-col items-start gap-4 rounded-lg border border-line bg-surface p-6 shadow-sm"
              >
                <Icon size={24} className="text-accent" />
                <p className="flex-1 text-md text-fg-muted">{description}</p>
                <Button
                  variant={title === 'Try the sample' ? 'primary' : 'secondary'}
                  aria-haspopup="dialog"
                  onClick={(event) => {
                    opener.current = event.currentTarget;
                    setAction(title);
                  }}
                >
                  {title}
                </Button>
              </section>
            ))}
          </div>
          <div className="mt-6 flex flex-wrap items-center gap-3">
            <h2 className="mr-auto text-md text-fg-muted">No notes you can read yet.</h2>
            {isSinglePerson(session) && session.vaults.write.length > 0 ? (
              <Button onClick={() => void navigate('/inspect?compose=new')}>New note</Button>
            ) : null}
            <Button onClick={onOpenAtlas}>Open Atlas</Button>
          </div>
        </Page>
      </div>
      {action ? (
        <Dialog
          title={action === 'Try the sample' ? 'Sample memory' : action}
          onClose={close}
          returnFocus={opener}
        >
          <div className="flex flex-col gap-4 overflow-y-auto p-6 text-md wrap-anywhere text-fg-muted">
            {action === 'Try the sample' ? (
              <Sample />
            ) : action === 'Connect a client' ? (
              <Connect />
            ) : (
              <BringNotes />
            )}
            <Button className="self-end" onClick={close}>
              Close
            </Button>
          </div>
        </Dialog>
      ) : null}
    </>
  );
}
