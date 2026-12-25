import { expect, it } from 'vitest';

import cases from '../../../../eval/current/cases.json?raw';
import operations from '../../../../eval/current/root/vaults/org/operations.md?raw';
import { buildDigest } from '../digest';
import type { Loaded, LoadedNote } from '../load';
import { EMPTY } from '../memory';
import { buildFollowups } from './index';

interface Scenario {
  query: string;
  question: string;
  dates: { as_of: string; effective?: string[]; conflict?: string[] }[];
}

const scenario = (JSON.parse(cases) as Scenario[]).find((c) => c.query === 'briefing');
if (!scenario) throw new Error('Missing briefing evaluation');

// Add the earlier open question to the two real lines from the invented Operations note.
const vault = 'org';
const note = 'operations.md';
const text = new Map(operations.split('\n').map((line, i) => [i + 1, line]));
text.set(16, `- [question] ${scenario.question}`);
const loaded: LoadedNote = {
  vault,
  path: note,
  title: 'Operations',
  text,
  lines: ['2025-12-01', '2026-01-01', '2026-02-01'].map((written, i) => {
    const n = [16, 14, 15][i] ?? 0;
    return {
      loc: { vault, note, lines: [n, n], line_id: String(n), checksum: 'fixture' },
      category: i === 0 ? 'question' : 'rule',
      provenance: 'stated',
      author: {
        id: '12345678',
        actor: 'person:alex',
        chain: ['person:alex'],
        owners: {},
        identity_trust: 'local',
        kind: 'human',
        origin: 'record',
      },
      written,
      valid: { from: written },
      unsourced: 'owner fiat',
      sources: [],
      anchors: [],
      pointers: [],
    };
  }),
};
const project: Loaded = {
  scope: { vault, folder: null },
  notes: [loaded],
  gaps: [],
  listed: [],
  folders: null,
  review: { inference: [], drift: [] },
};

it.each(scenario.dates)(
  'When does the briefing start on $as_of?',
  ({ as_of, effective, conflict }) => {
    const digest = buildDigest(project, { since: '2025-12-01', today: as_of }, EMPTY);
    expect(digest.groups.question[0]?.words).toBe(scenario.question);
    expect(digest.groups.change).toEqual([]);
    const original = digest.groups.question[0];
    if (!original) throw new Error('Missing question');
    const [review] = buildFollowups({
      project,
      asOf: as_of,
      work: [
        {
          original,
          kind: 'question',
          answers: [
            { ref: { vault, note, line: '14' }, position: 'noon' },
            { ref: { vault, note, line: '15' }, position: 'nine' },
          ],
        },
      ],
    });
    expect(review?.status).toBe(conflict ? 'conflict' : 'candidate');
    expect(review?.evidence.map((item) => `${item.vault}/${item.note}:${item.line}`)).toEqual(
      conflict ?? effective,
    );
  },
);
