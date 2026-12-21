// `/inspect?compose=new` with no note named: the New observation composer on its own,
// for a note of any vault the person writes to, new or not (design spec 5's New note and
// New observation, 8.4). The person names the vault and the path; a path that does not
// exist yet turns the composer to create mode. Once written, the Inspector opens the
// note and shows the new line as it would after a write from the note itself.

import { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router';

import type { AppendResult } from '../api/generated';
import { useReadySession } from '../app/session-context';
import { inspectHref, type ComposeRequest } from '../provenance';
import { ComposerHost } from './ComposerHost';
import type { AppendedState } from './new-note';

export function NewNoteComposer() {
  const session = useReadySession();
  const navigate = useNavigate();
  const [, setParams] = useSearchParams();
  // One request for the composer's life: its draft starts from it once.
  const [request] = useState<ComposeRequest>(() => ({
    kind: 'new',
    vault: session.vaults.write[0] ?? '',
    note: '',
    title: '',
    checksum: '',
  }));

  const done = (result: AppendResult) => {
    // The composer's entry gives way to the note's, so Back does not open it again.
    const state: AppendedState = { appended: result };
    void navigate(inspectHref({ vault: result.vault, note: result.note }), {
      replace: true,
      state,
    });
  };
  const cancel = () => {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        next.delete('compose');
        return next;
      },
      { replace: true },
    );
    // Opened from the palette on another view, the composer's opener is gone with that
    // view: focus would be left on nothing, so it goes to the Inspector's heading
    // (spec 7). Once the dialog has closed and given focus back where it could.
    window.setTimeout(() => {
      const focused = document.activeElement;
      if (focused === null || focused === document.body || !focused.isConnected) {
        document.querySelector<HTMLElement>('h1[tabindex="-1"]')?.focus();
      }
    }, 0);
  };
  return <ComposerHost request={request} onDone={done} onCancel={cancel} />;
}
