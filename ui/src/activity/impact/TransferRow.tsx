import { useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router';

import type { NoteLoc } from '../../api/generated';
import { Handoff, type HandoffTransfer } from '../../atlas/handoffs';
import { atlasHref } from '../../briefing/links';
import { Button } from '../../components/Button';
import { LINK, identityName, inspectLineHref } from '../../provenance';
import { explainTransfer, type LineRef, type Transfer } from '../transfers';
import { receiverName } from '../transfers/explain';
import { ReceiptInspector } from '../transfers/ReceiptInspector';
import { TransferStages } from '../transfers/TransferStages';
import { placeKey, type ImpactReport } from './report';

// A two-point detail of the evidence path. The full Atlas keeps its own camera.
const viewport = { width: 224, height: 70 };
const camera = { x: 112, y: 35, zoom: 1 };
const replaced = {
  none: '',
  before: 'The line had already been replaced at the time of the read.',
  after: 'The line has been replaced since the read.',
  unknown: 'It is unclear whether the line had already been replaced.',
};

function handoff(t: Transfer, report: ImpactReport): HandoffTransfer | null {
  const source = report.records.get(placeKey(t.source));
  if (!source?.loc || !source.writtenAt || t.time.basis === 'stamp') return null;
  const base = {
    id: t.id,
    writtenAt: source.writtenAt,
    author: identityName(t.source.author.actor),
    receiver: receiverName(t) ?? 'Unknown receiver',
    source: {
      title: t.source.note,
      loc: source.loc,
      point: { x: t.destination ? 24 : 112, y: 35 },
    },
  };
  if (t.kind === 'read') return { ...base, strength: 'read', readAt: t.time.at };
  const loc = t.destination && report.records.get(placeKey(t.destination))?.loc;
  if (!loc) return null;
  // A pointer proves the citation but is not itself an Atlas evidence edge.
  // Require the matching read-set edge and the same versions of both records.
  const matches = (at: NoteLoc, end: NoteLoc) =>
    !end.cut &&
    at.note === end.note &&
    at.vault === end.vault &&
    at.checksum === end.checksum &&
    (!end.line_id || end.line_id === at.line_id) &&
    (!end.lines || !at.lines || (end.lines[0] <= at.lines[0] && end.lines[1] >= at.lines[1]));
  const edge = report.links.find(
    ({ kind, from, to, cut }) =>
      kind === 'evidence' &&
      !cut &&
      'note' in from &&
      'note' in to &&
      from.line_id === loc.line_id &&
      matches(loc, from) &&
      matches(base.source.loc, to),
  );
  if (!edge) return null;
  return {
    ...base,
    strength: t.kind,
    edge,
    usedAt: t.time.at,
    readAt: t.support.find((s) => s.kind === 'read')?.t,
    destination: { title: loc.note, loc, point: { x: 200, y: 35 } },
  };
}

function RecordLink({ at, role, report }: { at: LineRef; role: string; report: ImpactReport }) {
  const { vault, note, line_id } = at;
  const words = report.records.get(placeKey(at))?.words;
  return (
    <div className="min-w-0 space-y-1">
      <p className="text-sm text-fg-muted">
        {role} · {vault}/{note} · {line_id}
      </p>
      <Link to={inspectLineHref(at)} className={LINK}>
        {words || 'Open line ' + line_id}
      </Link>
      <p>
        <Link to={atlasHref({ vault, note, line: line_id })} className={`${LINK} text-sm`}>
          {role} in Atlas
          <span className="sr-only">
            {' '}
            · {vault}/{note}, line {line_id}
          </span>
        </Link>
      </p>
    </div>
  );
}

export function TransferRow({ transfer, report }: { transfer: Transfer; report: ImpactReport }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const [map, setMap] = useState<HTMLDivElement | null>(null);
  const navigate = useNavigate();
  const receiver = receiverName(transfer);
  const flight = handoff(transfer, report);
  const show = flight ? 'Show handoff' : 'Explain transfer';
  const hide = flight ? 'Hide handoff' : 'Hide explanation';
  const read = transfer.support.find((s) => s.kind === 'read');
  return (
    <li
      tabIndex={-1}
      className="space-y-3 rounded-lg border border-line bg-surface p-4 wrap-anywhere"
    >
      <h3 className="text-md font-medium">
        {transfer.kind === 'read'
          ? `${receiver ?? 'Unknown receiver'} was sent a line by ${identityName(transfer.source.author.actor)}. A read alone cannot prove later use.${transfer.repeats ? ' Repeated reads counted once.' : ''}`
          : explainTransfer(transfer)}
      </h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <RecordLink role="Source" at={transfer.source} report={report} />
        {transfer.destination && (
          <RecordLink role="Destination" at={transfer.destination} report={report} />
        )}
      </div>
      {read && (
        <p className="text-sm text-fg-muted">
          Read at {read.t} · Call {read.seq}
          {receiver && ` in session ${read.session}`} ·{' '}
          {read.shown === 'named'
            ? 'The trace names the line.'
            : read.shown === 'counted'
              ? 'The span sent had to include the line.'
              : 'Only the note is confirmed.'}
          {transfer.kind === 'read' && ' ' + replaced[transfer.source.replaced]}
        </p>
      )}
      {!flight && (
        <p className="text-sm text-fg-muted">
          Preview unavailable. The records lack matching locations, times or an evidence path.
        </p>
      )}
      <Button
        ref={trigger}
        aria-expanded={open}
        onClick={() => {
          setOpen(!open);
        }}
      >
        {open ? hide : show}
        <span className="sr-only">
          {' '}
          for {transfer.source.note}, line {transfer.source.line_id}
        </span>
      </Button>
      {open && <TransferStages transfer={transfer} />}
      {open && flight && (
        <>
          {transfer.destination && (
            <p className="text-sm text-fg-muted">
              In this preview, “Used at” is when the receiver wrote the link.
            </p>
          )}
          <div ref={setMap} aria-hidden="true" className="relative mx-auto h-[70px] w-[224px]" />
          <Handoff
            transfer={flight}
            map={map}
            viewport={viewport}
            camera={camera}
            isReadable={(loc) => report.readable.includes(loc.vault)}
            onOpen={(loc) => {
              void navigate(inspectLineHref(loc));
            }}
            onReturn={() => {
              setOpen(false);
              trigger.current?.focus();
            }}
          />
        </>
      )}
      {open && (
        <ReceiptInspector
          transfer={transfer}
          readable={report.readable}
          expectedRevision={{
            sourceChecksum: report.records.get(placeKey(transfer.source))?.loc?.checksum,
            destinationChecksum:
              transfer.destination &&
              report.records.get(placeKey(transfer.destination))?.loc?.checksum,
          }}
        />
      )}
    </li>
  );
}
