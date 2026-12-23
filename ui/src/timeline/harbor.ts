// The late correction of eval/time_axes (#396), as `read` answers it once the correction
// is in the vault: an invented team sets a refund limit of 50 euros on 2 February 2026,
// raises it to 80 from the 16th on a call on the 13th, and nobody writes that down until
// 10 March. Captured from a server over eval/time_axes/root after `run.py` added the
// correction; harbor.test.ts holds it against eval/time_axes/case.json. Tests only.

import type { ReadResult } from '../api/generated';

export const HARBOR_VAULT = 'team/harbor';
export const HARBOR_NOTE = 'decisions/harbor-refunds.md';

/** The line ids of case.json's `lines`. */
export const HARBOR_LINES = {
  /** The limit is 50 euros: said, effective and written on 2 February. */
  first: '0ca6a6b41913',
  /** The limit is 80 euros: said on 13 February, effective from the 16th, written on 10 March. */
  late: 'c850201323f6',
  /** The box supplier: a stamp, but no date it was said and no effective range. */
  undated: 'e30d5c67b961',
  /** The courier: dated, but with no stamp, so nothing says when it was written. */
  unstamped: 'f746d9d115f5',
} as const;

/** `read` of the decision note at `detailed`, after the correction. */
export const HARBOR_READ: ReadResult = {
  drift: [],
  lines: [
    {
      anchors: [],
      author: {
        actor: 'person:alice',
        chain: ['person:alice'],
        id: '9fef4cb1',
        identity_trust: 'local',
        kind: 'unknown',
        origin: 'implicit',
        owners: {},
      },
      category: 'decision',
      date: '2026-02-02',
      loc: {
        checksum: 'sha256:5ac557a0d0e1b8847e543856779231f1b86a69f47ae02d03c65dbcda97fa370f',
        line_id: '0ca6a6b41913',
        lines: [12, 12],
        note: 'decisions/harbor-refunds.md',
        vault: 'team/harbor',
      },
      pointers: [],
      provenance: 'stated',
      sources: [
        {
          at: 'm1',
          resolved: true,
          target: 'Harbor sync 2026-02-02',
        },
      ],
      superseded_by: [
        {
          checksum: 'sha256:5ac557a0d0e1b8847e543856779231f1b86a69f47ae02d03c65dbcda97fa370f',
          line_id: 'c850201323f6',
          lines: [15, 15],
          note: 'decisions/harbor-refunds.md',
          vault: 'team/harbor',
        },
      ],
      valid: {
        from: '2026-02-02',
        to: '2026-02-16',
      },
      written: '2026-02-02',
    },
    {
      anchors: [],
      author: {
        actor: 'person:alice',
        chain: ['person:alice'],
        id: '9fef4cb1',
        identity_trust: 'local',
        kind: 'unknown',
        origin: 'implicit',
        owners: {},
      },
      category: 'decision',
      loc: {
        checksum: 'sha256:5ac557a0d0e1b8847e543856779231f1b86a69f47ae02d03c65dbcda97fa370f',
        line_id: 'e30d5c67b961',
        lines: [13, 13],
        note: 'decisions/harbor-refunds.md',
        vault: 'team/harbor',
      },
      pointers: [],
      provenance: 'stated',
      sources: [
        {
          at: 'm3',
          resolved: true,
          target: 'Harbor sync 2026-02-02',
        },
      ],
      written: '2026-02-05',
    },
    {
      anchors: [],
      author: {
        actor: 'person:alice',
        chain: ['person:alice'],
        id: '9fef4cb1',
        identity_trust: 'local',
        kind: 'unknown',
        origin: 'implicit',
        owners: {},
      },
      category: 'decision',
      date: '2026-02-02',
      loc: {
        checksum: 'sha256:5ac557a0d0e1b8847e543856779231f1b86a69f47ae02d03c65dbcda97fa370f',
        line_id: 'f746d9d115f5',
        lines: [14, 14],
        note: 'decisions/harbor-refunds.md',
        vault: 'team/harbor',
      },
      pointers: [],
      provenance: 'stated',
      sources: [
        {
          at: 'm2',
          resolved: true,
          target: 'Harbor sync 2026-02-02',
        },
      ],
      valid: {
        from: '2026-02-02',
      },
    },
    {
      anchors: [],
      author: {
        actor: 'person:alice',
        chain: ['person:alice'],
        id: '9fef4cb1',
        identity_trust: 'local',
        kind: 'unknown',
        origin: 'implicit',
        owners: {},
      },
      category: 'supersedes',
      date: '2026-02-13',
      loc: {
        checksum: 'sha256:5ac557a0d0e1b8847e543856779231f1b86a69f47ae02d03c65dbcda97fa370f',
        line_id: 'c850201323f6',
        lines: [15, 15],
        note: 'decisions/harbor-refunds.md',
        vault: 'team/harbor',
      },
      pointers: [
        {
          line_id: '0ca6a6b41913',
          resolved: true,
          target: 'Harbor refunds',
          type: 'supersedes',
        },
      ],
      provenance: 'stated',
      sources: [
        {
          at: 'm1',
          resolved: true,
          target: 'Harbor call 2026-02-13',
        },
      ],
      valid: {
        from: '2026-02-16',
      },
      written: '2026-03-10',
    },
  ],
  loc: {
    checksum: 'sha256:5ac557a0d0e1b8847e543856779231f1b86a69f47ae02d03c65dbcda97fa370f',
    note: 'decisions/harbor-refunds.md',
    vault: 'team/harbor',
  },
  superseded: [
    {
      by: [
        {
          checksum: 'sha256:5ac557a0d0e1b8847e543856779231f1b86a69f47ae02d03c65dbcda97fa370f',
          line_id: 'c850201323f6',
          lines: [15, 15],
          note: 'decisions/harbor-refunds.md',
          vault: 'team/harbor',
        },
      ],
      line: 12,
    },
  ],
  text: '---\ntitle: Harbor refunds\ntype: decision\nderived: true\nauthor: alice\ncreated: 2026-02-02\n---\n# Harbor refunds\n\n## Observations\n\n- [decision] The Harbor refund limit is 50 euros #stated (by:alice 2026-02-02) src:[[Harbor sync 2026-02-02]] @m1 (2026-02-02)\n- [decision] The Harbor box supplier is Oak and Sons #stated (by:alice 2026-02-05) src:[[Harbor sync 2026-02-02]] @m3\n- [decision] The Harbor courier is Swift #stated src:[[Harbor sync 2026-02-02]] @m2 (2026-02-02)\n- [supersedes] @effective:2026-02-16 The Harbor refund limit is 80 euros; replaces [[Harbor refunds#^0ca6a6b41913]] #stated (by:alice 2026-03-10) src:[[Harbor call 2026-02-13]] @m1 (2026-02-13)\n',
  truncated: false,
  vaults: ['team/harbor'],
};

/** `read` of the source the first line cites. */
export const HARBOR_SYNC: ReadResult = {
  loc: {
    checksum: 'sha256:a06730344e5a8dbff24c0abfbe2885e9add9d23c04603ff4e323a8eff3570f21',
    note: 'sources/meetings/harbor-sync-2026-02-02.md',
    vault: 'team/harbor',
  },
  text: '---\ntitle: Harbor sync 2026-02-02\ntype: source\n---\n# Harbor sync 2026-02-02\n\nm1 Alice: the Harbor refund limit is 50 euros, anything above needs a second person.\nm2 Alice: Swift carries the parcels.\nm3 Alice: the boxes come from Oak and Sons.\n',
  truncated: false,
  vaults: ['team/harbor'],
};

/** `read` of the source the correction cites. */
export const HARBOR_CALL: ReadResult = {
  loc: {
    checksum: 'sha256:ed0cbb4fa0d9cc240d50394c356ac56aeb437e54b2491c506a4d2a5796ec4f84',
    note: 'sources/meetings/harbor-call-2026-02-13.md',
    vault: 'team/harbor',
  },
  text: '---\ntitle: Harbor call 2026-02-13\ntype: source\n---\n# Harbor call 2026-02-13\n\nm1 Alice: from Monday the 16th the Harbor refund limit is 80 euros.\n',
  truncated: false,
  vaults: ['team/harbor'],
};
