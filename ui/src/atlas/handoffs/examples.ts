// Invented continuation of eval/handoff's Juniper "next" question.
import type { HandoffTransfer } from './types';

const source = {
  title: 'Juniper launch',
  loc: {
    vault: 'team/juniper',
    note: 'decisions/juniper-launch.md',
    checksum: `sha256:${'a'.repeat(64)}`,
    line_id: 'rollback-task',
    lines: [8, 8] as [number, number],
  },
  point: { x: 60, y: 80 },
};

const destination = {
  title: 'Rollback rehearsal',
  loc: {
    vault: 'team/juniper',
    note: 'runbooks/rollback.md',
    checksum: `sha256:${'b'.repeat(64)}`,
    line_id: 'rehearsal',
    lines: [3, 3] as [number, number],
  },
  point: { x: 260, y: 80 },
};

export const readExample = {
  id: 'juniper-read',
  strength: 'read',
  author: 'Scout',
  receiver: 'Finch',
  source,
  writtenAt: '2026-12-02T12:30:00Z',
  readAt: '2026-12-03T09:00:00Z',
} satisfies HandoffTransfer;

export const citationExample = {
  ...readExample,
  id: 'juniper-citation',
  strength: 'citation',
  destination,
  usedAt: '2026-12-03T09:15:00Z',
  edge: { kind: 'evidence', from: destination.loc, to: source.loc, depth: 1 },
} satisfies HandoffTransfer;
