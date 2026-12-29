import { Link } from 'react-router';

import { inspectHref } from '../../provenance';
import { refKey, type Evidence, type LineRef } from './types';

/** Links to lines in the Inspector, which reads each one again with the viewer's access. */
export function EvidenceList({ evidence }: { evidence: ReadonlyArray<LineRef | Evidence> }) {
  return (
    <ul className="mt-2 flex flex-col gap-1">
      {evidence.map((ref) => (
        <li
          key={'role' in ref ? JSON.stringify([refKey(ref), ref.role]) : refKey(ref)}
          className="text-sm break-words text-fg-muted"
        >
          {'role' in ref ? `${ref.role}: ` : null}
          <Link
            to={inspectHref({ vault: ref.vault, note: ref.note, line: ref.line })}
            className="text-accent underline-offset-2 hover:underline"
          >
            {ref.note}
            <span className="sr-only">, line {ref.line}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
