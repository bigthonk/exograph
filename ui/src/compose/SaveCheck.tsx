import { useLayoutEffect, useRef, useState } from 'react';

import { ApiError } from '../api/client';
import { useReadySession, useSession } from '../app/session-context';
import { Button } from '../components/Button';
import { inspectHref } from '../provenance';
import { destinationVisible, draftOwner } from './access';
import { INCOMPLETE, reconcile, UNAVAILABLE, type Finding, type LostSave } from './recovery';
import { detailedPages, wholeNote } from './useComposer';

export function SaveCheck({ save }: { save: LostSave }) {
  const current = useReadySession();
  if (!destinationVisible(current, save.before.vault)) return <p>{UNAVAILABLE}</p>;
  return <Check key={JSON.stringify([current.vaults, save.before.checksum])} save={save} />;
}

function Check({ save }: { save: LostSave }) {
  const { api, retry } = useSession();
  const { vault, note } = save.before;
  const [finding, setFinding] = useState<Finding>();
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useLayoutEffect(() => () => pending.current?.abort(), []);

  async function check() {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    const { signal } = controller;
    setBusy(true);
    setFinding(undefined);
    try {
      const fresh = await api.session({ signal });
      signal.throwIfAborted();
      if (fresh.cut || fresh.caller.cut || fresh.server.cut) {
        setFinding(INCOMPLETE);
        return;
      }
      if (draftOwner(fresh) !== save.owner) {
        retry();
        return;
      }
      if (!destinationVisible(fresh, vault)) {
        setFinding(UNAVAILABLE);
        return;
      }
      const { author, server, cut } = await api.call(
        'status',
        { verbosity: 'detailed' },
        { signal },
      );
      signal.throwIfAborted();
      if (
        cut ||
        server.cut ||
        !author ||
        author.cut ||
        author.origin !== 'record' ||
        author.kind !== 'human' ||
        !/^[a-f0-9]{8}$/.test(author.id) ||
        author.actor !== fresh.caller.actor ||
        author.identity_trust !== fresh.caller.identity_trust ||
        JSON.stringify(author.chain) !== JSON.stringify(fresh.caller.chain) ||
        server.version !== save.version ||
        fresh.server.version !== save.version ||
        author.harness !== `exograph-ui ${save.version}` ||
        author.harness_trust !== 'client-reported'
      ) {
        setFinding(INCOMPLETE);
        return;
      }
      if (!server.vaults.includes(vault) || !server.write_vaults.includes(vault)) {
        setFinding(UNAVAILABLE);
        return;
      }
      const after = await wholeNote(
        detailedPages((page) => {
          signal.throwIfAborted();
          return api.call('read', { vault, note, ...page }, { signal });
        }, !save.before.observations),
      );
      if (!signal.aborted) setFinding(reconcile(save, after, author));
    } catch (error) {
      if (signal.aborted) return;
      setFinding(
        error instanceof ApiError && error.code === 'network'
          ? 'The server could not be reached. Check again when online.'
          : error instanceof ApiError && [401, 403, 404].includes(error.status)
            ? UNAVAILABLE
            : INCOMPLETE,
      );
    } finally {
      pending.current = null;
      if (!signal.aborted) setBusy(false);
    }
  }

  return (
    <section
      aria-label="Last save"
      className="flex flex-col items-start gap-2 rounded-lg border border-line p-3 text-md break-words"
    >
      <Button disabled={busy} onClick={() => void check()}>
        Check last save
      </Button>
      <div role="status" className="max-w-full">
        {busy ? (
          'Checking the original request…'
        ) : !finding ? (
          save.before.observations ? (
            'This only reads the note and write details. It sends nothing again.'
          ) : (
            'The original read lacked write details. This can only check whether the revision is unchanged.'
          )
        ) : typeof finding === 'string' ? (
          finding
        ) : (
          <>
            <p>
              One new observation matches your request and author. Saving again could duplicate it.
            </p>
            <p className="my-2 whitespace-pre-wrap">{finding.raw}</p>
            <p>
              {vault} · {note} · Line {finding.number} · #{finding.id} · Write {finding.write}
            </p>
            <a
              className="inline-flex min-h-8 items-center text-accent underline underline-offset-2"
              href={inspectHref({ vault, note, line: finding.shared ? undefined : finding.id })}
            >
              {finding.shared
                ? `Open the note and look for line ${String(finding.number)}`
                : 'Open this observation'}
            </a>
          </>
        )}
      </div>
    </section>
  );
}
