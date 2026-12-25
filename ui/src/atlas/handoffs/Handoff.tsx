import { useLayoutEffect, useState } from 'react';
import { createPortal } from 'react-dom';

import type { LinkEnd, NoteLoc } from '../../api/generated';
import { Button } from '../../components/Button';
import type { GraphEdge } from '../types';
import { visible } from './geometry';
import { Trail } from './Trail';
import type { HandoffProps, HandoffTransfer, ProjectedNote } from './types';

function matches(end: LinkEnd | GraphEdge['to'], loc: NoteLoc) {
  return (
    !end.cut &&
    'note' in end &&
    end.note === loc.note &&
    end.vault === loc.vault &&
    (!('checksum' in end) || end.checksum === loc.checksum) &&
    (!('line_id' in end) || end.line_id === loc.line_id) &&
    (!('lines' in end) ||
      !end.lines ||
      !loc.lines ||
      (end.lines[0] <= loc.lines[0] && end.lines[1] >= loc.lines[1]))
  );
}

function lineRange([first, last]: NonNullable<NoteLoc['lines']>) {
  return first === last ? `L${first}` : `L${first}–${last}`;
}

export function Handoff({ transfer, isReadable, ...props }: HandoffProps) {
  if (!transfer || transfer.source.loc.cut || !isReadable(transfer.source.loc)) return null;
  if (transfer.strength !== 'read') {
    const { edge, destination, source } = transfer;
    if (
      !edge ||
      edge.cut ||
      (edge.kind !== 'evidence' && edge.kind !== 'citation') ||
      destination.loc.cut ||
      !isReadable(destination.loc) ||
      !matches(edge.from, destination.loc) ||
      !matches(edge.to, source.loc)
    )
      return null;
  }
  return <Selection key={transfer.id} transfer={transfer} {...props} />;
}

const labels = { read: 'Recorded read', citation: 'Cited use', action: 'Linked action' };

function Selection({
  transfer,
  map,
  camera,
  viewport,
  onOpen,
  onReturn,
}: Omit<HandoffProps, 'transfer' | 'isReadable'> & { transfer: HandoffTransfer }) {
  const [original] = useState(() => ({ ...camera }));
  const [stopped, setStopped] = useState(false);
  const { source, author, receiver, strength } = transfer;
  const destination = strength === 'read' ? null : transfer.destination;

  // Navigation may also come from a toolbar or shortcut outside the map.
  if (
    !stopped &&
    (camera.x !== original.x || camera.y !== original.y || camera.zoom !== original.zoom)
  ) {
    setStopped(true);
  }
  useLayoutEffect(() => {
    if (!map || stopped) return;
    const stop = (event: Event) => {
      if (
        event instanceof KeyboardEvent &&
        ['Tab', 'Shift', 'Alt', 'Control', 'Meta'].includes(event.key)
      )
        return;
      setStopped(true);
    };
    const events = ['pointerdown', 'wheel', 'keydown'];
    for (const event of events) map.addEventListener(event, stop, true);
    return () => {
      for (const event of events) map.removeEventListener(event, stop, true);
    };
  }, [map, stopped]);

  const record = (note: ProjectedNote, role: 'Source' | 'Destination', at: string) => (
    <li className="min-w-0 flex-1 basis-48">
      <button
        type="button"
        className="min-h-9 text-left text-accent underline underline-offset-2"
        onClick={() => {
          setStopped(true);
          onOpen(note.loc);
        }}
      >
        <span aria-hidden="true">{role === 'Source' ? '◎' : '◆'} </span>
        {role} · {note.title}
      </button>
      {!visible(note.point, viewport) && (
        <span className="ml-2 text-xs font-medium text-fg-muted">Off map</span>
      )}
      <p className="text-xs text-fg-muted">
        {note.loc.vault}/{note.loc.note}
        {note.loc.lines && ` · ${lineRange(note.loc.lines)}`}
      </p>
      <p className="text-xs text-fg-muted">
        {role === 'Source' ? 'Written at' : 'Used at'} <time dateTime={at}>{at}</time>
      </p>
    </li>
  );

  return (
    <section
      aria-label="Handoff evidence"
      className="space-y-2 rounded-lg border border-line bg-surface p-3 text-sm wrap-anywhere text-fg"
    >
      {map &&
        !stopped &&
        createPortal(
          <Trail
            source={source.point}
            destination={destination?.point ?? null}
            viewport={viewport}
          />,
          map,
        )}
      <div className="space-y-1">
        <h3 className="text-lg font-semibold text-edge-evidence">{labels[strength]}</h3>
        <p>
          {strength === 'read'
            ? `${receiver} read a note by ${author}. A read alone does not show later use.`
            : strength === 'citation'
              ? `${receiver} cited ${author}’s note in ${transfer.destination.title}.`
              : `${receiver} linked an action in ${transfer.destination.title} to ${author}’s note.`}
        </p>
      </div>
      {transfer.readAt && (
        <p className="text-fg-muted">
          Read at <time dateTime={transfer.readAt}>{transfer.readAt}</time>
        </p>
      )}
      <ol className="flex flex-wrap gap-3 border-t border-line pt-1">
        {record(source, 'Source', transfer.writtenAt)}
        {strength !== 'read' && record(transfer.destination, 'Destination', transfer.usedAt)}
      </ol>
      <Button
        onClick={() => {
          setStopped(true);
          onReturn(original);
        }}
      >
        Return to original view
      </Button>
    </section>
  );
}
