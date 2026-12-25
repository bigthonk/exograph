import { describe, expect, it } from 'vitest';

import type { Hit, ObsLine } from '../api/generated';
import { filterHits, hitMatches, hitReplacements } from './filters';
import { EMPTY_STATE } from './grammar';

const line = (over: Partial<ObsLine> = {}): ObsLine => ({
  loc: {
    vault: 'eng',
    note: 'refund.md',
    checksum: 'sha256:' + 'a'.repeat(64),
    line_id: 'aaaaaaaaaaaa',
  },
  category: 'decision',
  provenance: 'stated',
  author: {
    id: 'abcd1234',
    kind: 'human',
    actor: 'person:alice',
    chain: ['person:alice'],
    owners: {},
    identity_trust: 'local',
    origin: 'record',
  },
  sources: [{ target: 'notes', resolved: true }],
  pointers: [],
  anchors: [],
  ...over,
});

const hit = (over: Partial<Hit> = {}, lineOver: Partial<ObsLine> = {}): Hit => ({
  loc: {
    vault: 'eng',
    note: 'refund.md',
    checksum: 'sha256:' + 'a'.repeat(64),
    line_id: 'aaaaaaaaaaaa',
  },
  scope: 'notes',
  score: 1,
  text: ['The refund window is 30 days'],
  line: line(lineOver),
  ...over,
});

describe('client filters', () => {
  it('keeps a stated line when prov=stated', () => {
    expect(hitMatches(hit(), { ...EMPTY_STATE, q: 'refund', prov: ['stated'] })).toBe(true);
    expect(
      hitMatches(hit({}, { provenance: 'inferred' }), {
        ...EMPTY_STATE,
        q: 'refund',
        prov: ['stated'],
      }),
    ).toBe(false);
  });

  it('keeps drifted anchors and defects', () => {
    const drifted = hit(
      {},
      {
        anchors: [
          {
            anchor: 'code://payments/refund.rs',
            line: 1,
            drift: 'changed',
            basis: 'symbol',
          },
        ],
      },
    );
    expect(hitMatches(drifted, { ...EMPTY_STATE, q: 'refund', drift: true })).toBe(true);
    expect(hitMatches(hit(), { ...EMPTY_STATE, q: 'refund', drift: true })).toBe(false);

    const defect = hit({}, { provenance: null, sources: [] });
    expect(hitMatches(defect, { ...EMPTY_STATE, q: 'refund', defect: true })).toBe(true);
    expect(hitMatches(hit(), { ...EMPTY_STATE, q: 'refund', defect: true })).toBe(false);
  });

  it('uses the longer replacement list once if the byte cap shortened the other', () => {
    const first = { ...line().loc, line_id: 'bbbbbbbbbbbb' };
    const both = [first, { ...first, line_id: 'cccccccccccc' }];
    const short = { cut: true as const, superseded_by: [first] };
    const full = { superseded_by: both };
    expect(hitReplacements(hit(short, full))).toEqual(both);
    expect(hitReplacements(hit(full, short))).toEqual(both);
    expect(hitReplacements(hit(full, full))).toEqual(both);
  });

  it('keeps a superseded note hit that has no line', () => {
    const bare: Hit = {
      loc: {
        vault: 'eng',
        note: 'refund.md',
        checksum: 'sha256:' + 'a'.repeat(64),
      },
      scope: 'notes',
      score: 1,
      superseded_by: [
        {
          vault: 'eng',
          note: 'refund.md',
          checksum: 'sha256:' + 'b'.repeat(64),
          line_id: 'bbbbbbbbbbbb',
        },
      ],
    };
    expect(hitMatches(bare, { ...EMPTY_STATE, q: 'refund', superseded: true })).toBe(true);
    expect(hitMatches(hit(), { ...EMPTY_STATE, q: 'refund', superseded: true })).toBe(false);
  });

  it('drops code hits when a note-line filter is on', () => {
    const code: Hit = {
      loc: { repo: 'payments', path: 'refund.rs', commit: 'abc' },
      scope: 'code',
      score: 1,
    };
    expect(
      filterHits([hit(), code], { ...EMPTY_STATE, q: 'refund', prov: ['stated'] }),
    ).toHaveLength(1);
  });
});
