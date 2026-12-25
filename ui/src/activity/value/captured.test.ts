// The measures over what a real server answered (capture.py), so the shapes the rules
// rely on are the server's and not this folder's: the session in a write's id, evidence
// and pointer edges out of a line, `superseded_by`, and relations before and after.

import { describe, expect, it } from 'vitest';

import type { Graph, LinksResult, ReadResult, Session } from '../../api/generated';
import { parseTracePage } from '../../live/trace';
import type { Activity } from '../data';
import answers from './captured.json';
import { callsFrom, writesFrom } from './feeds';
import { isNote } from './records';
import { measureValue } from './measure';
import type { ValueInput } from './types';

interface Captured {
  window: { since: string; until: string };
  session: Session;
  trace: unknown;
  activity: Activity;
  before: Graph;
  after: Graph;
  reads: ReadResult[];
  links: LinksResult[];
  sources: Record<string, LinksResult>;
}

const captured = answers as unknown as Captured;

/** The answers as the input, in the way README.md describes. */
function input(): ValueInput {
  const { window, session, activity, before, after, reads, links, sources } = captured;
  const trace = parseTracePage(captured.trace);
  if (!trace) throw new Error('no trace');
  const at = window.until;
  return {
    window,
    readable: session.vaults.read,
    viewer: session.caller.chain,
    calls: callsFrom([trace], at),
    writes: writesFrom([activity], window),
    lines: { state: 'read', at, records: reads.flatMap((read) => read.lines ?? []) },
    links: { state: 'read', at, records: links.flatMap((page) => page.edges ?? []) },
    origins: {
      state: 'read',
      at,
      records: Object.entries(sources).map(([note, page]) => ({
        vault: 'org',
        note,
        cites: (page.edges ?? []).flatMap(({ name, to }) =>
          name === 'src' && isNote(to) ? [{ vault: to.vault, note: to.note }] : [],
        ),
        complete: !page.more,
      })),
    },
    relations: { state: 'read', at, records: after.edges },
    baseline: {
      state: 'read',
      at: window.since,
      vaults: before.vaults.map(({ id }) => id),
      records: before.edges,
    },
  };
}

describe('the answers of a real server', () => {
  it('measure as the story behind them goes', () => {
    const { values } = measureValue(input());
    const found = values.map((value) =>
      value.state === 'unavailable' || value.state === 'estimate'
        ? [value.id, value.state]
        : [
            value.id,
            value.state,
            value.counted.map(({ place }) => place.note).sort(),
            value.missed.map(({ place }) => place.note).sort(),
            value.undecided.length,
          ],
    );
    const notes = ['berths.md', 'fees.md', 'tides.md'];
    expect(found).toEqual([
      // Each note was read twice; the search also found a source.
      ['recalled', 'complete', notes, ['sources/pilot-log.md'], 0],
      ['reused', 'complete', notes, [], 0],
      ['reinforced', 'complete', ['tides.md'], [], 0],
      ['settled', 'complete', ['fees.md'], [], 0],
      ['connected', 'complete', ['crane.md'], [], 0],
      ['transferred', 'unavailable'],
      ['avoided', 'unavailable'],
    ]);
  });
});
