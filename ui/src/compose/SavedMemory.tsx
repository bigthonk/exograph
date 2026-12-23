// After a save: what was written, as whom, where, and the link that finds it again. For a
// correction, the earlier version too, which the note still holds.

import { useEffect, useRef, useState, type MouseEvent } from 'react';
import { Link, useLocation, useNavigate } from 'react-router';

import type { AppendResult } from '../api/generated';
import { Button } from '../components/Button';
import type { AppendedState } from '../inspector/new-note';
import { identityName, inspectHref, type ComposeRequest } from '../provenance';
import { plainText, scopeOf } from './plain';
import type { LinePlace } from './request';

const LINK =
  'inline-flex min-h-8 items-center font-medium text-accent underline underline-offset-2';

export function SavedMemory({
  result,
  from,
  title,
  onClose,
  onCorrect,
  onAdd,
}: {
  result: AppendResult;
  /** What was asked for: a correction names the line it replaced. */
  from: ComposeRequest;
  title: string;
  onClose: () => void;
  onCorrect: (line: LinePlace) => void;
  onAdd: () => void;
}) {
  const { pathname, search } = useLocation();
  const status = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    status.current?.focus();
  }, []);
  const { vault, note } = result;
  const lineId = result.written[0]?.line_id;
  const raw = result.text?.[0];
  const old = from.line?.loc.line_id;
  const state: AppendedState = { appended: result };
  // The Inspector already on this note read it before the write, and keeps what it read.
  // It is left first, and the note opened again once it is gone.
  const navigate = useNavigate();
  const shown = new URLSearchParams(search).get('note');
  const [next, setNext] = useState<{ to: string; state: AppendedState | null }>();
  const open = (to: string, given: AppendedState | null) => (event: MouseEvent) => {
    const elsewhere = event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey;
    if (elsewhere || event.altKey) return;
    if (!pathname.startsWith('/inspect') || shown !== note) {
      onClose();
      return;
    }
    event.preventDefault();
    setNext({ to, state: given });
    void navigate('/inspect');
  };
  useEffect(() => {
    if (!next || shown !== null) return;
    void navigate(next.to, { replace: true, state: next.state });
    onClose();
  }, [next, shown, navigate, onClose]);
  const here = inspectHref({ vault, note, line: lineId });
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 pt-3 pb-4">
        <p ref={status} tabIndex={-1} className="text-md text-fg">
          Saved to <span className="font-medium">{title}</span> as{' '}
          {identityName(result.author.actor)}. {scopeOf(vault)}.
        </p>
        {raw === undefined ? null : (
          <p className="rounded-lg border border-line bg-surface-2 p-3 text-md break-words text-fg">
            {plainText(raw)}
          </p>
        )}
        <p>
          <Link to={here} state={state} onClick={open(here, state)} className={LINK}>
            Open this memory
          </Link>
        </p>
        {old ? (
          <p className="text-md text-fg-muted">
            The earlier version is kept, marked as replaced.{' '}
            <Link
              to={inspectHref({ vault, note, line: old })}
              onClick={open(inspectHref({ vault, note, line: old }), null)}
              className={LINK}
            >
              Open the earlier version
            </Link>
          </p>
        ) : null}
      </div>
      <div className="flex flex-wrap justify-end gap-2 border-t border-line px-6 py-4">
        {lineId ? (
          <Button
            onClick={() => {
              onCorrect({ vault, note, line_id: lineId });
            }}
          >
            Correct it
          </Button>
        ) : null}
        <Button onClick={onAdd}>Add another</Button>
        <Button variant="primary" onClick={onClose}>
          Done
        </Button>
      </div>
    </div>
  );
}
