// Where the inspector mounts a composer (design spec 8.4). The inspector decides when
// an action is offered and builds the ComposeRequest; the composer, from the compose
// stream, owns the form and calls onDone with the note_append answer or onCancel. Until
// that composer is in the build, this shows what the person asked to write, read-only,
// and says that appending from the inspector is not available yet.
//
// The compose stream replaces `Composer` below with its own component (ComposerProps),
// and nothing else in the inspector changes. The Dialog keeps Tab inside and gives the
// focus back on close; the frame's own keys (g chords, /, ?) go quiet behind it once the
// keyboard layer's useOverlay, which the compose stream adds, is called here.

import { useReadySession } from '../app/session-context';
import { Button } from '../components/Button';
import { Dialog } from '../components/Dialog';
import type { ComposerProps } from '../provenance';
import { LineText, composeCategory, composeDraft, composeTitle } from '../provenance';

function PendingComposer({ request, onCancel }: ComposerProps) {
  const session = useReadySession();
  const draft = composeDraft(request);
  const category = composeCategory(request.kind);
  return (
    <Dialog title={composeTitle(request)} onClose={onCancel}>
      <div className="flex flex-col gap-4 px-6 pt-2 pb-6">
        <p className="text-md text-fg-muted">
          Writing as <span className="font-mono text-mono text-fg">{session.caller.actor}</span>
          {' · '}trust {session.caller.identity_trust}
        </p>
        <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-2 text-md">
          <dt className="text-fg-muted">Note</dt>
          <dd className="min-w-0 break-words text-fg">
            {request.title} <span className="text-fg-muted">· {request.vault}</span>
          </dd>
          {category ? (
            <>
              <dt className="text-fg-muted">Category</dt>
              <dd className="font-mono text-mono text-fg">[{category}]</dd>
            </>
          ) : null}
          {draft ? (
            <>
              <dt className="text-fg-muted">Draft</dt>
              <dd className="min-w-0">
                <LineText text={draft} />
              </dd>
            </>
          ) : null}
          <dt className="text-fg-muted">Provenance</dt>
          <dd className="text-fg">stated (fixed)</dd>
        </dl>
        <p className="rounded-md border border-line bg-surface-2 px-3 py-2 text-md text-fg-muted">
          Appending from the inspector is not in this build yet. Nothing has been written.
        </p>
        <div className="flex justify-end">
          <Button variant="secondary" onClick={onCancel}>
            Close
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

/** The composer in this build. */
const Composer = PendingComposer;

export function ComposerHost(props: ComposerProps) {
  return <Composer {...props} />;
}
