// The Inspector keeps the note it read for as long as it shows it, so a write made over it
// from here would not turn up there. It is left, and the note opened again once it is
// gone, with the write handed over as the Inspector's own composer does (design spec 8.4).

import { useEffect, useState } from 'react';
import { useLocation, useNavigate } from 'react-router';

import type { AppendResult } from '../api/generated';
import type { AppendedState } from '../inspector/new-note';

export interface Reopen {
  /** Whether the Inspector behind the dialog shows the note of this write, at any date. */
  shows: (write: Pick<AppendResult, 'vault' | 'note'>) => boolean;
  /** Whether the page shows a past date, which closing the dialog must not leave. */
  past: boolean;
  /** Leaves the note and opens `to`, then closes the dialog. */
  open: (to: string, state: AppendedState | null) => void;
}

export function useReopen(onClose: () => void): Reopen {
  const { pathname, search } = useLocation();
  const navigate = useNavigate();
  const params = new URLSearchParams(search);
  const [note, vault] = [params.get('note'), params.get('vault')];
  const [next, setNext] = useState<{ to: string; state: AppendedState | null }>();
  useEffect(() => {
    if (!next || note !== null) return;
    void navigate(next.to, { replace: true, state: next.state });
    onClose();
  }, [next, note, navigate, onClose]);
  return {
    past: params.get('as_of') !== null,
    shows: (write) =>
      pathname.startsWith('/inspect') &&
      note === write.note &&
      (vault === null || vault === write.vault),
    open: (to, state) => {
      setNext({ to, state });
      void navigate('/inspect');
    },
  };
}
