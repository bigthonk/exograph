import { describe, expect, it } from 'vitest';

import {
  access,
  accessAfter,
  afterEdit,
  checksum,
  edge,
  linked,
  long,
  mixed,
  noPath,
  throughHidden,
} from './example/testing';
import { hasChanged, planRoute, stopsOf, type Route } from './route';
import type { Access, JourneyEdge, NotePlace, Suggestion } from './types';
import { headline, legText, linkText, locatorText, summary } from './words';

function plan(suggestion: Suggestion, as: Access = access): Route {
  const route = planRoute(suggestion, as);
  if (!route) throw new Error('no route');
  return route;
}
/** Each leg as `from > to status`. */
const shape = (route: Route) =>
  route.legs.map((leg) => `${leg.from.title} > ${leg.to.title} ${leg.status}`);
const withEdges = (edges: readonly JourneyEdge[]): Suggestion => ({ ...noPath, edges });

const at = (note: string, title: string): NotePlace => ({ vault: 'org', note, title });
const retry = at('decisions/retry-budget.md', 'Retry budget');
const checkout: NotePlace = {
  vault: 'team/payments',
  note: 'projects/checkout-timeouts.md',
  title: 'Checkout timeouts',
};
const [b, c, d] = [at('b.md', 'B'), at('c.md', 'C'), at('d.md', 'D')];

describe('the route', () => {
  it('follows links that point either way, and says each in its own direction', () => {
    const route = plan(linked);
    expect(shape(route)).toEqual([
      'Retry budget > Queue limits established',
      'Queue limits > Incident review established',
      'Incident review > Checkout timeouts established',
    ]);
    expect(route.legs.map(legText)).toEqual([
      '“Queue limits” depends on “Retry budget”',
      '“Queue limits” cites “Incident review”',
      '“Checkout timeouts” cites “Incident review”',
    ]);
    expect(headline(route)).toBe('How these ideas connect');
  });

  it('is one gap when no link is given', () => {
    const route = plan(noPath);
    expect(shape(route)).toEqual(['Retry budget > Checkout timeouts gap']);
    expect(headline(route)).toBe('A possible connection');
  });

  it('never calls an inferred link or a hunch established', () => {
    for (const provenance of ['inferred', 'hunch'] as const) {
      const route = plan(withEdges([edge(retry, checkout, { provenance })]));
      expect(route.legs[0]?.status).toBe('unconfirmed');
      expect(route.legs[0]?.links[0]?.doubts).toEqual([provenance]);
      expect(headline(route)).toBe('A possible connection');
    }
    expect(plan(withEdges([edge(retry, checkout, { provenance: null })])).legs[0]?.status).toBe(
      'established',
    );
  });

  it('does not call a link established that has no evidence to open', () => {
    const none = plan(withEdges([edge(retry, checkout, { evidence: [] })]));
    expect(none.legs[0]?.status).toBe('unconfirmed');
    // Evidence in a vault out of reach reads the same as no evidence.
    const loc = { vault: 'person/bob', note: 'x.md', checksum: checksum('x.md') };
    const secret = plan(
      withEdges([edge(retry, checkout, { evidence: [{ loc, title: 'Private plan' }] })]),
    );
    expect(secret).toEqual(none);
  });

  it('fills every place where two links do not meet with a gap', () => {
    expect(shape(plan(withEdges([edge(retry, b), edge(c, d)])))).toEqual([
      'Retry budget > B established',
      'B > C gap',
      'C > D established',
      'D > Checkout timeouts gap',
    ]);
    // The link apart is entered at the end from which the next one goes on.
    expect(shape(plan(withEdges([edge(c, b), edge(c, d)])))).toEqual([
      'Retry budget > B gap',
      'B > C established',
      'C > D established',
      'D > Checkout timeouts gap',
    ]);
    expect(shape(plan(withEdges([edge(checkout, b)])))).toEqual([
      'Retry budget > B gap',
      'B > Checkout timeouts established',
    ]);
  });

  it('takes links between the same two places as one step, as sure as its best link', () => {
    const route = plan(
      withEdges([
        edge(retry, b, { provenance: 'hunch' }),
        edge(b, retry, { kind: 'citation' }),
        edge(b, checkout),
      ]),
    );
    expect(shape(route)).toEqual([
      'Retry budget > B established',
      'B > Checkout timeouts established',
    ]);
    expect(route.legs[0]?.links.map(linkText)).toEqual([
      '“Retry budget” relates to “B”',
      '“B” cites “Retry budget”',
    ]);
  });

  it('claims nothing of two lines of one note but the links that are given', () => {
    const sameNote = { ...noPath, to: { ...noPath.to, loc: { ...noPath.from.loc, line_id: 'b' } } };
    const bare = plan(sameNote);
    expect(bare.legs).toEqual([]);
    expect(headline(bare)).toBe('A possible connection');
    expect(summary(bare)).toBe('Both ideas are in the same note. No link between them is shown.');
    const own = edge(retry, retry, { kind: 'supersedes', provenance: 'inferred' });
    const route = plan({ ...sameNote, edges: [own] });
    expect(shape(route)).toEqual(['Retry budget > Retry budget unconfirmed']);
    expect(headline(route)).toBe('A possible connection');
  });

  it('ends where it reaches the second idea', () => {
    expect(shape(plan(withEdges([edge(retry, checkout), edge(checkout, b)])))).toEqual([
      'Retry budget > Checkout timeouts established',
    ]);
    expect(shape(plan(withEdges([edge(checkout, b), edge(b, c)])))).toEqual([
      'Retry budget > Checkout timeouts gap',
    ]);
  });

  it('keeps two files of one repository apart', () => {
    const file = (path: string) => ({ repo: 'example.test/shop', path, title: path });
    const kind = 'anchor' as const;
    expect(
      shape(
        plan(
          withEdges([edge(retry, file('a.ts'), { kind }), edge(checkout, file('b.ts'), { kind })]),
        ),
      ),
    ).toEqual([
      'Retry budget > a.ts established',
      'a.ts > b.ts gap',
      'b.ts > Checkout timeouts established',
    ]);
  });

  it('gives every step its own id on a long path and one that comes back', () => {
    for (const route of [
      plan(long),
      plan(withEdges([edge(retry, b), edge(b, c), edge(c, retry), edge(retry, b)])),
    ]) {
      expect(new Set(route.legs.map((leg) => leg.id)).size).toBe(route.legs.length);
    }
    expect(plan(long).legs).toHaveLength(15);
    expect(stopsOf(plan(long))).toHaveLength(16);
    expect(summary(plan(long))).toBe('15 established links.');
  });
});

describe('what the viewer may read', () => {
  it('plans the same route for a hidden note between as for none', () => {
    expect(plan(throughHidden)).toEqual(plan(noPath));
  });

  it('says nothing when either idea is out of reach', () => {
    expect(planRoute(mixed, { ...access, vaults: new Set(['org']) })).toBeNull();
    expect(planRoute(mixed, accessAfter('org', retry.note, null))).toBeNull();
  });

  it('leaves a note out that was closed since', () => {
    const closed = accessAfter('org', 'decisions/queue-limits.md', null);
    expect(plan(mixed, closed).legs).toEqual(plan(noPath).legs);
  });
});

describe('a source that changed', () => {
  it('takes the link it carries out of the established ones', () => {
    expect(plan(mixed).legs[0]?.status).toBe('established');
    expect(hasChanged(plan(mixed))).toBe(false);
    const route = plan(mixed, afterEdit);
    expect(route.legs[0]?.status).toBe('unconfirmed');
    expect(route.legs[0]?.links[0]?.doubts).toEqual(['changed']);
    expect(hasChanged(route)).toBe(true);
  });

  it('is noticed in an idea, in the evidence and in code', () => {
    const edited = plan(noPath, accessAfter('org', retry.note, checksum('edited')));
    expect([edited.fromState, edited.toState]).toEqual(['changed', 'same']);
    expect(hasChanged(edited)).toBe(true);
    expect(
      hasChanged(plan(mixed, accessAfter('team/payments', checkout.note, checksum('edited')))),
    ).toBe(true);
    const loc = { repo: 'example.test/shop', path: 'a.ts', commit: 'a'.repeat(40) };
    const state = (drift: 'none' | 'changed' | 'gone' | 'unresolved') =>
      plan({ ...noPath, evidence: [{ loc, title: 'a.ts', drift }] }).evidence[0]?.state;
    expect((['none', 'changed', 'gone', 'unresolved'] as const).map(state)).toEqual([
      'same',
      'changed',
      'changed',
      'unchecked',
    ]);
  });

  it('is not claimed to be unchanged when nobody looked', () => {
    const route = plan(mixed, { vaults: access.vaults });
    expect(route.fromState).toBe('unchecked');
    expect(route.legs[0]?.links[0]?.evidence[0]?.state).toBe('unchecked');
  });
});

it('says where each kind of evidence is', () => {
  const repo = 'example.test/shop';
  const commit = 'a'.repeat(40);
  const note = { vault: 'org', note: 'b.md', checksum: checksum('b.md') };
  const code = { repo, commit, path: 'pay.ts' };
  expect(
    [
      { ...note, line_id: '0a1b2c3d4e5f' },
      { ...note, lines: [3, 5] as [number, number] },
      note,
      { ...code, symbol: 'charge', lines: [7, 9] as [number, number] },
      { ...code, lines: [7, 9] as [number, number] },
      code,
      { repo, commit },
    ].map((loc) => locatorText({ loc, title: '' })),
  ).toEqual([
    'org · b.md #0a1b2c3d4e5f',
    'org · b.md line 3',
    'org · b.md',
    'example.test/shop/pay.ts#charge@aaaaaaaaaaaa',
    'example.test/shop/pay.ts#L7@aaaaaaaaaaaa',
    'example.test/shop/pay.ts@aaaaaaaaaaaa',
    'example.test/shop@aaaaaaaaaaaa',
  ]);
});
