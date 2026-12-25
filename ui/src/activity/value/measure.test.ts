import { describe, expect, it } from 'vitest';

import type { GraphEdge, Link, ObsLine } from '../../api/generated';
import {
  BERTH,
  DISPUTE,
  ENDORSED,
  FEE,
  HARBOR,
  HIDDEN,
  NEW_FEE,
  PLAN,
  S1,
  S2,
  S3,
  SINCE,
  TIDE,
  UNTIL,
  VAULT,
  anchor,
  at,
  byPerson,
  cites,
  emptyInput,
  inputOf,
  link,
  loc,
  readCall,
  relation,
  searchCall,
  source,
  written,
} from './fixture';
import { measureValue } from './measure';
import { citeLine, linesOf, momentOfDay } from './records';
import type {
  Counterfactual,
  CrossAgentRecord,
  Item,
  Snapshot,
  Span,
  Unread,
  Value,
  ValueId,
  ValueInput,
} from './types';

function valueOf(input: ValueInput, id: ValueId): Value {
  const value = measureValue(input).values.find((v) => v.id === id);
  if (!value) throw new Error(`no ${id}`);
  return value;
}

/** `state count/of`, and what is undecided. */
function short(input: ValueInput, id: ValueId): string {
  const value = valueOf(input, id);
  if (value.state === 'unavailable') return 'unavailable';
  if (value.state === 'estimate') return `estimate ${String(value.low)}-${String(value.high)}`;
  const open = value.undecided.length > 0 ? ` +${String(value.undecided.length)}` : '';
  return `${value.state} ${String(value.count)}/${String(value.of)}${open}`;
}

function misses(input: ValueInput, id: ValueId): Array<string | undefined> {
  const value = valueOf(input, id);
  if (value.state === 'unavailable' || value.state === 'estimate') return [];
  return [...value.missed, ...value.undecided].map((item) => item.miss);
}

function kinds(input: ValueInput, id: ValueId): string[] {
  return valueOf(input, id).reasons.map((r) => r.kind);
}

function records<T>(feed: Span<T> | Snapshot<T> | Unread): readonly T[] {
  return feed.state === 'read' ? feed.records : [];
}

/** `HARBOR` with each list of records changed. */
function harbor(change: {
  lines?: (lines: ObsLine[]) => ObsLine[];
  links?: (links: Link[]) => Link[];
}): ValueInput {
  const { lines, links } = HARBOR;
  if (lines.state !== 'read' || links.state !== 'read') throw new Error('unread');
  return {
    ...HARBOR,
    lines: { ...lines, records: change.lines?.([...lines.records]) ?? lines.records },
    links: { ...links, records: change.links?.([...links.records]) ?? links.records },
  };
}

const MEASURED = ['recalled', 'reused', 'reinforced', 'settled', 'connected'] as const;

describe('the harbour story', () => {
  it('gives each value its count, its denominator and its records', () => {
    expect(short(HARBOR, 'recalled')).toBe('complete 2/3');
    // The plan names one of the notes it was served; the endorsement and the dispute
    // name the tide claim and the fee.
    expect(short(HARBOR, 'reused')).toBe('complete 3/3');
    expect(short(HARBOR, 'reinforced')).toBe('complete 1/1');
    expect(short(HARBOR, 'settled')).toBe('complete 1/1');
    expect(short(HARBOR, 'connected')).toBe('complete 1/1');
    expect(short(HARBOR, 'transferred')).toBe('unavailable');
    expect(short(HARBOR, 'avoided')).toBe('unavailable');
  });

  it('cites the lines, writes and calls behind each result', () => {
    const cited = (id: ValueId) => {
      const value = valueOf(HARBOR, id);
      const items: readonly Item[] = value.state === 'unavailable' ? [] : value.counted;
      return items.map((item) =>
        item.cited.map((c) => {
          if (c.kind === 'place') return `${c.role} ${c.line_id ?? c.note}`;
          return c.kind === 'call' ? `call ${String(c.seq)}` : c.kind;
        }),
      );
    };
    expect(cited('recalled')).toEqual([['call 2'], ['call 3']]);
    expect(cited('reused')[0]).toEqual([`memory ${BERTH.line_id}`, `used-in ${PLAN.line_id}`]);
    expect(cited('reinforced')).toEqual([
      [`claim ${TIDE.line_id}`, `endorsement ${ENDORSED.line_id}`, 'origin sources/pilot-log.md'],
    ]);
    expect(cited('settled')).toEqual([
      [`disputed ${FEE.line_id}`, `dispute ${DISPUTE.line_id}`, `replacement ${NEW_FEE.line_id}`],
    ]);
    expect(cited('connected')).toEqual([
      [`from ${PLAN.note}`, `to ${BERTH.note}`, `write ${PLAN.line_id}`],
    ]);
  });

  it('counts nothing when everything was read and nothing happened', () => {
    for (const id of MEASURED) expect(short(emptyInput(), id)).toBe('complete 0/0');
  });
});

describe('nothing inflates a result', () => {
  it('ignores repeated records of every kind', () => {
    const twice = <T>(list: readonly T[]) => [...list, ...list];
    const repeated = {
      ...HARBOR,
      calls: { ...HARBOR.calls, records: twice(records(HARBOR.calls)) },
      writes: { ...HARBOR.writes, records: twice(records(HARBOR.writes)) },
      lines: { ...HARBOR.lines, records: twice(records(HARBOR.lines)) },
      links: { ...HARBOR.links, records: twice(records(HARBOR.links)) },
      origins: { ...HARBOR.origins, records: twice(records(HARBOR.origins)) },
      relations: { ...HARBOR.relations, records: twice(records(HARBOR.relations)) },
    } as ValueInput;
    expect(measureValue(repeated)).toEqual(measureValue(HARBOR));
  });

  it('counts a note once, however often and in however many sessions it was read', () => {
    const calls = [1, 2, 3, 4, 5].map((seq) => readCall(seq, BERTH.note));
    const more = [...calls, readCall(6, BERTH.note, { session: S3 })];
    expect(short(inputOf({ calls: more }), 'recalled')).toBe('complete 1/1');
  });

  it('does not count failed calls, people’s calls, or this page’s own', () => {
    const calls = [
      readCall(1, 'a.md', { ok: false }),
      readCall(2, 'b.md', { chain: ['person:ada'] }),
      readCall(3, 'c.md', { via: 'ui', chain: ['agent:relay'] }),
    ];
    const input = { ...inputOf({ calls }), viewer: ['agent:relay'] };
    expect(short(input, 'recalled')).toBe('complete 0/0');
  });

  it('does not take a session’s own work for recall', () => {
    const write = { vault: VAULT, note: 'new.md', line_ids: ['999999999999'] };
    const calls = [
      readCall(1, 'new.md', { tool: 'note_append', write }),
      readCall(2, 'new.md'),
      readCall(3, 'new.md', { session: S3 }),
    ];
    const value = valueOf(inputOf({ calls }), 'recalled');
    expect(value.state === 'complete' && value.counted[0]?.cited).toMatchObject([
      { kind: 'call', session: S3 },
    ]);
    expect(short(inputOf({ calls: calls.slice(0, 2) }), 'recalled')).toBe('complete 0/0');
  });

  it('credits a line written again, by a retry in another session, to its first writing', () => {
    const again = written(BERTH, `${S2}.9`, '2026-03-04T09:05:00Z');
    const input = harbor({ lines: (lines) => [...lines, again.obs] });
    expect(short(input, 'reused')).toBe(short(HARBOR, 'reused'));
  });

  it('needs both a served note and a line that names it', () => {
    const onlyServed = harbor({
      links: (links) => links.filter((l) => !(l.name === 'mentions')),
    });
    expect(short(onlyServed, 'reused')).toBe('complete 2/3');
    expect(misses(onlyServed, 'reused')).toEqual(['not-named']);
    const onlyNamed = harbor({ links: (links) => links.filter((l) => l.kind !== 'evidence') });
    expect(short(onlyNamed, 'reused')).toBe('partial 0/0 +3');
    expect(new Set(misses(onlyNamed, 'reused'))).toEqual(new Set(['not-served']));
  });

  it('does not count a session that uses its own lines', () => {
    const a = written(at('a.md', 'a00000000001'), `${S2}.1`, '2026-03-04T09:00:00Z');
    const b = written(at('b.md', 'b00000000001'), `${S2}.2`, '2026-03-04T09:01:00Z');
    const input = inputOf({
      lines: [a, b],
      links: [
        link('evidence', at('b.md', 'b00000000001'), { vault: VAULT, note: 'a.md' }),
        link('relation', at('b.md', 'b00000000001'), at('a.md', 'a00000000001'), 'mentions'),
      ],
    });
    expect(short(input, 'reused')).toBe('complete 0/0');
  });

  it('does not count a line written after the one that names its note', () => {
    const late = written(at('a.md', 'a00000000001'), `${S1}.1`, '2026-03-05T09:00:00Z');
    const early = written(at('b.md', 'b00000000001'), `${S2}.1`, '2026-03-04T09:00:00Z');
    const input = inputOf({
      lines: [late, early],
      links: [
        link('evidence', at('b.md', 'b00000000001'), { vault: VAULT, note: 'a.md' }),
        link('relation', at('b.md', 'b00000000001'), { vault: VAULT, note: 'a.md' }, 'mentions'),
      ],
    });
    expect(short(input, 'reused')).toBe('complete 0/0');
  });
});

describe('independent origins', () => {
  const second = at('facts/tides.md', '888888888888');

  /** The tide claim, endorsed from `Pilot log`, with other origins behind the sources. */
  function withOrigins(origins: ReturnType<typeof source>[]): ValueInput {
    return { ...HARBOR, origins: { state: 'read', at: UNTIL, records: origins } };
  }

  it('counts copies of one source as one origin', () => {
    const input = withOrigins([
      source('sources/tide-table.md', ['sources/notice.md']),
      source('sources/pilot-log.md', ['sources/notice.md']),
      source('sources/notice.md'),
    ]);
    expect(short(input, 'reinforced')).toBe('complete 0/1');
    expect(misses(input, 'reinforced')).toEqual(['same-origin']);
  });

  it('counts no origin for sources that cite each other', () => {
    const input = withOrigins([
      source('sources/tide-table.md'),
      source('sources/pilot-log.md', ['sources/echo.md']),
      source('sources/echo.md', ['sources/pilot-log.md']),
    ]);
    expect(short(input, 'reinforced')).toBe('complete 0/1');
    expect(misses(input, 'reinforced')).toEqual(['origin-unknown']);
  });

  it('does not trust a claim’s origins when one of its citations goes in a circle', () => {
    const input = withOrigins([
      source('sources/tide-table.md', ['sources/echo.md', 'sources/notice.md']),
      source('sources/echo.md', ['sources/tide-table.md']),
      source('sources/notice.md'),
      source('sources/pilot-log.md'),
    ]);
    expect(misses(input, 'reinforced')).toEqual(['origin-unknown']);
  });

  it('counts no origin when the claim’s own, or the new one, was not followed', () => {
    for (const known of ['sources/tide-table.md', 'sources/pilot-log.md']) {
      expect(misses(withOrigins([source(known)]), 'reinforced')).toEqual(['origin-unknown']);
    }
    const cut = [source('sources/tide-table.md'), source('sources/pilot-log.md', [], false)];
    expect(misses(withOrigins(cut), 'reinforced')).toEqual(['origin-unknown']);
  });

  it('counts a claim once, and only for an origin no earlier endorsement brought', () => {
    const extra = written(second, `${S3}.1`, '2026-03-06T09:00:00Z', {
      category: 'endorsed',
      ...cites('Pilot log'),
    });
    const edges = [
      link('relation', second, TIDE, 'endorses'),
      link('relation', second, { vault: VAULT, note: 'sources/pilot-log.md' }, 'src'),
    ];
    const both = harbor({
      lines: (lines) => [...lines, extra.obs],
      links: (links) => [...links, ...edges],
    });
    expect(short(both, 'reinforced')).toBe('complete 1/1');

    // The same two, but the first endorsement came before the window.
    const lines = records(HARBOR.lines).map((obs) =>
      obs.loc.line_id === ENDORSED.line_id
        ? { ...obs, write_id: `${S1}.9`, written: '2026-02-21' }
        : obs,
    );
    const old = inputOf({
      lines: [...lines, extra],
      links: [...records(HARBOR.links), ...edges],
      origins: [...records(HARBOR.origins)],
    });
    expect(misses(old, 'reinforced')).toEqual(['same-origin']);
  });

  it('takes two places of one code file for one origin', () => {
    const commit = 'a'.repeat(40);
    const code = (symbol: string) => ({
      repo: 'example.test/quay',
      path: 'tide.rs',
      commit,
      symbol,
    });
    const drift = (symbol: string) => ({
      anchor: `code://example.test/quay/tide.rs#${symbol}@${commit}`,
      line: 1,
      drift: 'none' as const,
      basis: 'symbol' as const,
    });
    const input = inputOf({
      lines: [
        written(TIDE, `${S1}.1`, '2026-02-20T10:00:00Z', { anchors: [drift('high')] }),
        written(ENDORSED, `${S2}.1`, '2026-03-04T10:00:00Z', {
          category: 'endorsed',
          anchors: [drift('low')],
        }),
      ],
      links: [
        anchor(TIDE, code('high')),
        anchor(ENDORSED, code('low')),
        link('relation', ENDORSED, TIDE, 'endorses'),
      ],
    });
    expect(misses(input, 'reinforced')).toEqual(['same-origin']);
  });

  it('notices a code link that was not read, though another was read twice', () => {
    const commit = 'a'.repeat(40);
    const code = (path: string) => ({ repo: 'example.test/quay', path, commit });
    const drift = (path: string) => ({
      anchor: `code://example.test/quay/${path}@${commit}`,
      line: 1,
      drift: 'none' as const,
      basis: 'blob' as const,
    });
    const input = inputOf({
      lines: [
        written(TIDE, `${S1}.1`, '2026-02-20T10:00:00Z', {
          anchors: [drift('tide.rs'), drift('gauge.rs')],
        }),
        written(ENDORSED, `${S2}.1`, '2026-03-04T10:00:00Z', { anchors: [drift('gauge.rs')] }),
      ],
      links: [
        anchor(TIDE, code('tide.rs')),
        anchor(TIDE, code('tide.rs')),
        anchor(ENDORSED, code('gauge.rs')),
        link('relation', ENDORSED, TIDE, 'endorses'),
      ],
    });
    expect(misses(input, 'reinforced')).toEqual(['origin-unknown']);
  });

  it('leaves out an endorsement or a claim that was replaced', () => {
    for (const replaced of [ENDORSED, TIDE]) {
      const input = harbor({
        lines: (lines) =>
          lines.map((obs) =>
            obs.loc.line_id === replaced.line_id ? { ...obs, superseded_by: [loc(NEW_FEE)] } : obs,
          ),
      });
      expect(short(input, 'reinforced')).toBe('complete 0/0');
    }
  });
});

describe('disputes', () => {
  function dispute(end?: { t: string; from?: string }): ValueInput {
    const by = end ? { superseded_by: [loc(NEW_FEE)] } : {};
    const lines = [
      written(FEE, `${S1}.1`, '2026-02-20T10:00:00Z', by),
      written(DISPUTE, `${S2}.1`, '2026-03-04T09:00:00Z', { category: 'contradiction' }),
    ];
    if (end) {
      const valid = end.from === undefined ? {} : { valid: { from: end.from } };
      lines.push(written(NEW_FEE, `${S3}.1`, end.t, { category: 'supersedes', ...valid }));
    }
    return inputOf({ lines, links: [link('relation', DISPUTE, FEE, 'contradicts')] });
  }

  it('counts a dispute when a later line replaced what was disputed', () => {
    expect(short(dispute({ t: '2026-03-05T09:00:00Z' }), 'settled')).toBe('complete 1/1');
    expect(misses(dispute(), 'settled')).toEqual(['open']);
  });

  it('does not count a replacement from before the dispute, or one that starts later', () => {
    expect(short(dispute({ t: '2026-03-03T09:00:00Z' }), 'settled')).toBe('complete 0/0');
    const later = dispute({ t: '2026-03-05T09:00:00Z', from: '2026-04-01' });
    expect(misses(later, 'settled')).toEqual(['open']);
  });

  it('passes over a dispute that ended before the window', () => {
    const lines = [
      written(FEE, `${S1}.1`, '2026-02-20T10:00:00Z', { superseded_by: [loc(NEW_FEE)] }),
      written(DISPUTE, `${S2}.1`, '2026-02-21T09:00:00Z'),
      written(NEW_FEE, `${S3}.1`, '2026-02-23T09:00:00Z'),
    ];
    const input = inputOf({ lines, links: [link('relation', DISPUTE, FEE, 'contradicts')] });
    expect(short(input, 'settled')).toBe('complete 0/0');
  });

  it('counts several contradictions of one line as one, settled when all are', () => {
    const more = at('rules/fees.md', '999999999999');
    const replaced = { superseded_by: [loc(NEW_FEE)] };
    const both = (first: Partial<ObsLine>) =>
      inputOf({
        lines: [
          written(FEE, `${S1}.1`, '2026-02-20T10:00:00Z'),
          written(DISPUTE, `${S2}.1`, '2026-03-04T09:00:00Z', first),
          written(more, `${S3}.1`, '2026-03-05T10:00:00Z', replaced),
          written(NEW_FEE, `${S3}.2`, '2026-03-06T09:00:00Z'),
        ],
        links: [
          link('relation', DISPUTE, FEE, 'contradicts'),
          link('relation', more, FEE, 'contradicts'),
        ],
      });
    expect(short(both({}), 'settled')).toBe('complete 0/1');
    expect(short(both(replaced), 'settled')).toBe('complete 1/1');
  });

  it('leaves a same-day answer of a person undecided', () => {
    const base = dispute();
    const answer = byPerson(written(NEW_FEE, `${S3}.1`, '2026-03-04T18:00:00Z'));
    const lines = records(base.lines).map((obs) =>
      obs.loc.line_id === FEE.line_id ? { ...obs, superseded_by: [loc(NEW_FEE)] } : obs,
    );
    const input = {
      ...base,
      lines: { ...base.lines, records: [...lines, answer] },
    } as ValueInput;
    expect(short(input, 'settled')).toBe('partial 0/0 +1');
    expect(misses(input, 'settled')).toEqual(['time-unknown']);
  });
});

describe('records that leave something open', () => {
  const other = at('notes/other.md', '888888888888');
  const lateDay = { ...HARBOR.lines, at: '2026-03-10T00:00:00Z' } as Snapshot<ObsLine>;

  it('does not call a dispute settled while another contradiction was not read', () => {
    const input = harbor({
      links: (links) => [...links, link('relation', other, FEE, 'contradicts')],
    });
    expect(short(input, 'settled')).toBe('partial 0/0 +1');
    expect(misses(input, 'settled')).toEqual(['line-missing']);
  });

  it('does not count a claim while another endorsement was not read', () => {
    const input = harbor({
      links: (links) => [...links, link('relation', other, TIDE, 'endorses')],
    });
    expect(short(input, 'reinforced')).toBe('partial 0/0 +1');
  });

  it('says so when a claim or an endorsement may have been replaced', () => {
    for (const { line_id } of [TIDE, ENDORSED]) {
      const input = harbor({
        lines: (lines) =>
          lines.map((obs) =>
            obs.loc.line_id === line_id ? { ...obs, superseded_by: [loc(other)] } : obs,
          ),
      });
      expect(misses(input, 'reinforced')).toEqual(['line-missing']);
    }
  });

  /** HARBOR read a day late, with a person's endorsement of that day from `Pilot log`. */
  function endorsedAgain(day: string): ValueInput {
    const again = byPerson(
      written(other, `${S3}.1`, `${day}T12:00:00Z`, {
        category: 'endorsed',
        ...cites('Pilot log'),
      }),
    );
    const input = harbor({
      links: (links) => [
        ...links,
        link('relation', other, TIDE, 'endorses'),
        link('relation', other, { vault: VAULT, note: 'sources/pilot-log.md' }, 'src'),
      ],
    });
    return { ...input, lines: { ...lateDay, records: [...lateDay.records, again] } };
  }

  it('does not take an endorsement from the window’s last day for an earlier one', () => {
    expect(short(endorsedAgain('2026-03-09'), 'reinforced')).toBe('complete 1/1');
  });

  it('leaves a claim open when the window’s first day decides who came first', () => {
    // Before the window, it had brought the origin already. In it, it brings it now.
    expect(short(endorsedAgain('2026-03-02'), 'reinforced')).toBe('partial 0/0 +1');
  });

  it('counts a memory a session named, or may have named, over one that did not', () => {
    const user = at('b.md', 'b00000000001');
    const passer = at('c.md', 'c00000000001');
    const memory = { vault: VAULT, note: BERTH.note };
    const input = (day: string) =>
      inputOf({
        lines: [
          written(BERTH, `${S1}.1`, '2026-02-20T10:00:00Z'),
          byPerson(written(user, `${S3}.1`, `${day}T10:00:00Z`)),
          written(passer, `${S2}.1`, '2026-03-04T10:00:00Z'),
        ],
        links: [
          link('evidence', passer, memory),
          link('evidence', user, memory),
          link('relation', user, BERTH, 'mentions'),
        ],
      });
    expect(short(input('2026-03-04'), 'reused')).toBe('complete 1/1');
    expect(short(input('2026-03-02'), 'reused')).toBe('partial 0/0 +1');
  });

  it('passes over a note neither served nor used, whatever its times', () => {
    const theirs = at('fees.md', 'f00000000001');
    const mine = at('fees.md', 'f00000000002');
    const plan = at('plan.md', 'b00000000001');
    const input = inputOf({
      lines: [
        byPerson(written(theirs, `${S1}.1`, '2026-03-04T10:00:00Z')),
        written(mine, `${S2}.1`, '2026-03-04T10:00:00Z'),
        written(plan, `${S2}.2`, '2026-03-04T11:00:00Z'),
      ],
      links: [link('relation', plan, mine, 'mentions')],
    });
    expect(short(input, 'reused')).toBe('complete 0/0');
  });

  it('gives a day for a line whose time is not known, however short the time it leaves', () => {
    // Read at the very start of the day in UTC+14.
    const obs = byPerson(written(BERTH, `${S1}.1`, '2026-03-02T00:00:00Z'));
    const line = linesOf({
      ...HARBOR,
      lines: { state: 'read', at: '2026-03-01T10:00:00.500Z', records: [obs] },
    }).get(BERTH);
    expect(line && citeLine('memory', line)).toMatchObject({ t: '2026-03-02' });
  });

  it('keeps the exact time of a line that is there twice', () => {
    const first = written(BERTH, `${S1}.1`, '2026-03-04T08:00:00Z');
    const again = byPerson(written(BERTH, `${S3}.1`, '2026-03-04T20:00:00Z'));
    const input = inputOf({
      lines: [first, again, written(PLAN, `${S2}.1`, '2026-03-04T09:00:00Z')],
      links: [
        link('evidence', PLAN, { vault: VAULT, note: BERTH.note }),
        link('relation', PLAN, BERTH, 'mentions'),
      ],
    });
    expect(short(input, 'reused')).toBe('complete 1/1');
  });

  it('takes the day a replacement starts to hold for a day of the server', () => {
    // 21:00 in UTC is the next morning in UTC+9, whose day the server writes.
    const until = '2026-03-04T22:00:00Z';
    const east = (from: string) => {
      const base = inputOf({
        lines: [
          written(FEE, `${S1}.1`, '2026-02-20T10:00:00Z', { superseded_by: [loc(NEW_FEE)] }),
          written(DISPUTE, `${S2}.1`, '2026-03-04T09:00:00Z'),
          written(NEW_FEE, `${S2}.2`, '2026-03-04T21:00:00Z', {
            written: '2026-03-05',
            valid: { from },
          }),
        ],
        links: [link('relation', DISPUTE, FEE, 'contradicts')],
      });
      return { ...base, window: { since: SINCE, until } };
    };
    expect(short(east('2026-03-05'), 'settled')).toBe('complete 1/1');
    expect(short(east('2026-03-07'), 'settled')).toBe('complete 0/1');
    // A later day whose midnight may or may not have come yet.
    const west = { ...east('2026-03-06'), window: { since: SINCE, until: '2026-03-06T02:00:00Z' } };
    expect(short(west, 'settled')).toBe('partial 0/0 +1');
  });

  it('knows that a line without a date was written before it was read', () => {
    const undated = written(DISPUTE, `${S2}.1`, UNTIL).obs;
    delete undated.written;
    delete undated.write_id;
    const input = inputOf({
      lines: [written(FEE, `${S1}.1`, '2026-02-20T10:00:00Z'), undated],
      links: [link('relation', DISPUTE, FEE, 'contradicts')],
    });
    expect(short(input, 'settled')).toBe('complete 0/1');
  });

  it('settles a dispute by its first end, whatever came at the window’s last day', () => {
    const second = byPerson(written(other, `${S3}.1`, '2026-03-09T12:00:00Z'));
    const input = harbor({
      lines: (lines) =>
        lines.map((obs) =>
          obs.loc.line_id === FEE.line_id
            ? { ...obs, superseded_by: [loc(NEW_FEE), loc(other)] }
            : obs,
        ),
    });
    const late = { ...lateDay, records: [...records(input.lines), second] };
    expect(short({ ...input, lines: late }, 'settled')).toBe('complete 1/1');
  });

  it('passes over a dispute from after the window, even of a line that was not read', () => {
    const late = written(DISPUTE, `${S2}.1`, '2026-03-09T18:00:00Z');
    const base = inputOf({ links: [link('relation', DISPUTE, FEE, 'contradicts')] });
    const writes = { state: 'read', since: SINCE, until: lateDay.at, records: [late.write] };
    const input = { ...base, writes, lines: { ...lateDay, records: [late.obs] } } as ValueInput;
    expect(short(input, 'settled')).toBe('complete 0/0');
  });

  it('does not say that nothing names a note when the line named was not read', () => {
    const input = harbor({
      links: (links) => [
        ...links.filter((l) => l.name !== 'mentions'),
        link('relation', PLAN, at(BERTH.note, '999999999999'), 'mentions'),
      ],
    });
    expect(short(input, 'reused')).toBe('partial 2/2 +1');
    expect(misses(input, 'reused')).toEqual(['line-missing']);
  });

  it('compares relations only with older ones', () => {
    const baseline = { ...HARBOR.baseline, at: '2026-03-06T00:00:00Z' };
    const relations = { ...HARBOR.relations, at: '2026-03-04T00:00:00Z' };
    const input = { ...HARBOR, baseline, relations } as ValueInput;
    expect(kinds(input, 'connected')).toEqual(['baseline-late']);
  });

  it('does not let a write made after the relations were read vouch for one', () => {
    const relations = { ...HARBOR.relations, at: '2026-03-04T00:00:00Z' };
    const input = { ...HARBOR, relations } as ValueInput;
    expect(short(input, 'connected')).toBe('partial 0/1');
  });
});

describe('new relationships', () => {
  it('needs a baseline, and counts a pair once whatever its relations', () => {
    const more = {
      ...HARBOR,
      relations: {
        ...HARBOR.relations,
        records: [
          ...records(HARBOR.relations),
          relation(BERTH.note, PLAN.note, 'part_of'),
          relation(PLAN.note, BERTH.note, 'uses'),
          relation(PLAN.note, TIDE.note, 'mentions'),
          relation(PLAN.note, PLAN.note),
        ],
      },
    } as ValueInput;
    expect(short(more, 'connected')).toBe('complete 1/1');
    expect(short({ ...HARBOR, baseline: { state: 'unread', why: 'not-asked' } }, 'connected')).toBe(
      'unavailable',
    );
  });

  it('does not take an old relation, or a vault just loaded, for a new relationship', () => {
    const known = { ...HARBOR.baseline, records: [relation(PLAN.note, BERTH.note)] };
    expect(short({ ...HARBOR, baseline: known }, 'connected')).toBe('complete 0/0');
    const other = { ...HARBOR.baseline, vaults: [] } as ValueInput['baseline'];
    expect(short({ ...HARBOR, baseline: other }, 'connected')).toBe('partial 0/0 +1');
  });

  it('counts none without a write whose writer had the other note', () => {
    const relations: GraphEdge[] = [relation(PLAN.note, 'facts/cranes.md')];
    const input = { ...HARBOR, relations: { state: 'read', at: UNTIL, records: relations } };
    expect(misses(input as ValueInput, 'connected')).toEqual(['no-write']);
  });

  it('is unavailable when the two readings do not bound the window', () => {
    const early = { ...HARBOR.baseline, at: '2026-03-01T00:00:00Z' } as ValueInput['baseline'];
    expect(kinds({ ...HARBOR, baseline: early }, 'connected')).toEqual(['baseline-early']);
    const cut = { ...HARBOR.baseline, gaps: ['more'] } as ValueInput['baseline'];
    expect(short({ ...HARBOR, baseline: cut }, 'connected')).toBe('unavailable');
    const late = { ...HARBOR.relations, at: '2026-03-10T00:00:00Z' } as ValueInput['relations'];
    expect(kinds({ ...HARBOR, relations: late }, 'connected')).toEqual(['relations-late']);
  });
});

describe('what the viewer may not read', () => {
  const secret = at('secret.md', 'dddddddddddd', HIDDEN);

  it('changes no number, no list and no reason', () => {
    const hidden = (list: readonly unknown[], more: unknown[]) => [...list, ...more];
    const seen = {
      ...HARBOR,
      calls: {
        ...HARBOR.calls,
        records: hidden(records(HARBOR.calls), [
          readCall(9, '', { subject: { kind: 'note', vault: HIDDEN, note: 'secret.md' } }),
        ]),
      },
      lines: {
        ...HARBOR.lines,
        records: hidden(records(HARBOR.lines), [
          written(secret, `${S3}.1`, '2026-03-04T12:00:00Z').obs,
        ]),
      },
      links: {
        ...HARBOR.links,
        records: hidden(records(HARBOR.links), [
          link('evidence', PLAN, { vault: HIDDEN, note: 'secret.md' }),
          link('relation', PLAN, secret, 'mentions'),
          link('relation', secret, TIDE, 'endorses'),
          link('relation', secret, FEE, 'contradicts'),
        ]),
      },
      relations: {
        ...HARBOR.relations,
        records: hidden(records(HARBOR.relations), [
          relation('secret.md', 'other.md', 'depends_on', HIDDEN),
          {
            kind: 'relation',
            name: 'uses',
            from: { vault: VAULT, note: PLAN.note },
            to: { vault: HIDDEN, note: 'secret.md' },
          },
        ]),
      },
    } as ValueInput;
    expect(measureValue(seen)).toEqual(measureValue(HARBOR));
    // The hidden records do count for somebody who reads them.
    expect(measureValue({ ...seen, readable: [VAULT, HIDDEN] })).not.toEqual(measureValue(HARBOR));
  });

  it('does not make an origin of a source that cites one it hides', () => {
    const origins = [
      source('sources/tide-table.md'),
      { ...source('sources/pilot-log.md'), cites: [{ vault: HIDDEN, note: 'secret.md' }] },
    ];
    const input = {
      ...HARBOR,
      origins: { state: 'read', at: UNTIL, records: origins },
    } as ValueInput;
    expect(short(input, 'reinforced')).toBe('complete 0/1');
    expect(JSON.stringify(measureValue(input))).not.toContain('secret');
  });

  it('drops a transfer when either side is hidden', () => {
    const base = { from: 'agent:scout', to: 'agent:relay', t: '2026-03-04T09:10:00Z' };
    const list: CrossAgentRecord[] = [
      { ...base, source: secret, destination: PLAN, strength: 'citation' },
      { ...base, source: BERTH, destination: secret, strength: 'citation' },
    ];
    const crossAgent = { state: 'read', since: SINCE, until: UNTIL, records: list } as const;
    expect(short({ ...HARBOR, crossAgent }, 'transferred')).toBe('complete 0/0');
  });
});

describe('coverage', () => {
  it('says which records are missing instead of giving a zero', () => {
    const unread = { state: 'unread', why: 'failed' } as const;
    const input = { ...HARBOR, calls: unread, links: unread };
    expect(valueOf(input, 'recalled')).toEqual({
      id: 'recalled',
      state: 'unavailable',
      reasons: [{ kind: 'unread', feed: 'calls', why: 'failed' }],
    });
    expect(short(input, 'settled')).toBe('unavailable');
  });

  it('is partial when the trace starts inside the window, or was cut', () => {
    const since = '2026-03-04T00:00:00Z';
    const late = { ...HARBOR, calls: { ...HARBOR.calls, since } } as ValueInput;
    expect(valueOf(late, 'recalled')).toMatchObject({
      state: 'partial',
      count: 2,
      reasons: [{ kind: 'starts', feed: 'calls', at: since }],
    });
    const many = Array.from({ length: 50 }, (_, i) => `n${String(i)}.md`);
    expect(short(inputOf({ calls: [searchCall(1, many)] }), 'recalled')).toBe('partial 0/50');
  });

  it('is unavailable when the records are of another time', () => {
    const calls = { state: 'read', records: [], since: UNTIL, until: '2026-03-10T00:00:00Z' };
    expect(kinds({ ...HARBOR, calls } as ValueInput, 'recalled')).toEqual(['outside']);
  });

  it('refuses a window that is none', () => {
    for (const window of [
      { since: UNTIL, until: SINCE },
      { since: 'yesterday', until: UNTIL },
    ]) {
      const { values } = measureValue({ ...HARBOR, window });
      expect(values.every((v) => v.state === 'unavailable')).toBe(true);
    }
  });

  it('counts what falls on the window’s end, and not on its start', () => {
    const calls = [readCall(1, 'a.md', { t: SINCE }), readCall(2, 'b.md', { t: UNTIL })];
    const value = valueOf(inputOf({ calls }), 'recalled');
    expect(value.state === 'complete' && value.counted.map((i) => i.place.note)).toEqual(['b.md']);
  });

  it('knows an agent’s line of the first day was earlier when Activity does not list it', () => {
    const noon = '2026-03-02T12:00:00Z';
    const base = inputOf({
      lines: [written(DISPUTE, `${S2}.1`, '2026-03-02T08:00:00Z')],
      links: [link('relation', DISPUTE, DISPUTE, 'endorses')],
    });
    const writes = { state: 'read', records: [], since: noon, until: UNTIL } as const;
    const input = { ...base, window: { since: noon, until: UNTIL }, writes };
    expect(short(input, 'reinforced')).toBe('complete 0/0');
    const unknown = { ...input, writes: { ...writes, gaps: ['more'] } } as ValueInput;
    expect(short(unknown, 'reinforced')).toBe('partial 0/0 +1');
  });

  it('gives a stamp every moment its day can have anywhere', () => {
    expect(momentOfDay('2026-03-02')).toEqual({
      from: Date.parse('2026-03-01T10:00:00Z'),
      to: Date.parse('2026-03-03T12:00:00Z') - 1,
    });
    expect(momentOfDay('2026-12')?.to).toBe(Date.parse('2027-01-01T12:00:00Z') - 1);
    expect(momentOfDay(undefined)).toBeUndefined();
  });
});

describe('transfers between agents', () => {
  it('counts a cited note once, and keeps a mere read apart', () => {
    const base = { from: 'agent:scout', to: 'agent:relay', source: BERTH, destination: PLAN };
    const list: CrossAgentRecord[] = [
      { ...base, t: '2026-03-04T09:10:00Z', strength: 'citation' },
      { ...base, t: '2026-03-04T09:11:00Z', strength: 'action' },
      { ...base, t: '2026-03-04T09:12:00Z', source: TIDE, strength: 'read' },
      { ...base, t: '2026-03-04T09:13:00Z', to: 'agent:scout', source: FEE, strength: 'citation' },
    ];
    const crossAgent = { state: 'read', since: SINCE, until: UNTIL, records: list } as const;
    const input = { ...HARBOR, crossAgent };
    expect(short(input, 'transferred')).toBe('complete 1/2');
    expect(misses(input, 'transferred')).toEqual(['only-read']);
  });
});

describe('explanations avoided', () => {
  const study: Counterfactual = {
    name: 'Harbour handoffs',
    sessions: 40,
    validated: { by: 'person:ada', on: '2026-02-01' },
    perReuse: { low: 0.4, high: 0.8 },
  };

  it('is unavailable without a confirmation or a checked comparison', () => {
    expect(kinds(HARBOR, 'avoided')).toEqual(['no-basis']);
    const none = { state: 'read', since: SINCE, until: UNTIL, records: [] } as const;
    expect(kinds({ ...HARBOR, confirmations: none }, 'avoided')).toEqual(['no-basis']);
    const unchecked = { ...study, validated: null };
    expect(kinds({ ...HARBOR, counterfactual: unchecked }, 'avoided')).toEqual(['not-validated']);
    for (const bad of [
      { ...study, sessions: 0 },
      { ...study, sessions: Infinity },
      { ...study, perReuse: { low: 0.5, high: 3 } },
      { ...study, perReuse: { low: NaN, high: 1 } },
    ]) {
      expect(kinds({ ...HARBOR, counterfactual: bad }, 'avoided')).toEqual(['bad-study']);
    }
  });

  it('says when confirmations were not read to the end', () => {
    const cut = { state: 'read', since: SINCE, until: UNTIL, records: [], gaps: ['more'] } as const;
    expect(kinds({ ...HARBOR, confirmations: cut }, 'avoided')).toEqual(['gap', 'no-basis']);
  });

  it('counts a person’s confirmation once for a memory and a session', () => {
    const one = { by: 'person:ada', t: '2026-03-04T10:00:00Z', session: S2, memory: BERTH };
    const list = [
      one,
      { ...one, t: '2026-03-04T11:00:00Z' },
      { ...one, by: 'agent:relay', session: S3 },
    ];
    const confirmations = { state: 'read', since: SINCE, until: UNTIL, records: list } as const;
    expect(short({ ...HARBOR, confirmations }, 'avoided')).toBe('estimate 1-1');
  });

  it('estimates from the reuses, so reads alone never raise it', () => {
    // Three reuses, each in session S2.
    const input = { ...HARBOR, counterfactual: study };
    expect(short(input, 'avoided')).toBe('estimate 1-3');
    const reads_ = Array.from({ length: 30 }, (_, i) => readCall(100 + i, BERTH.note));
    const calls = { ...HARBOR.calls, records: [...records(HARBOR.calls), ...reads_] };
    expect(short({ ...input, calls }, 'avoided')).toBe('estimate 1-3');
  });
});
