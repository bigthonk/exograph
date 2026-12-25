import { describe, expect, it } from 'vitest';

import recorded from '../../../../examples/source-lineage/lift.jsonl?raw';
import type { Link, ReadResult } from '../../api/generated';
import { arrivals, classify, type Resonance, type ResonanceInput } from './classify';
import {
  answers,
  burst,
  CLAIM,
  CLAIM_LINE,
  COPIED,
  DISPUTED,
  REINFORCED,
  VAULT,
  VISIT,
  type Memory,
  type Observation,
} from './testing';

const of = (memory: Memory, more: Partial<ResonanceInput> = {}, hidden: string[] = []) =>
  classify({ claim: CLAIM, ...answers(memory, hidden), ...more });

/** The state of each reaction, by the note it is in. */
const states = (r: Resonance) =>
  Object.fromEntries(r.reactions.map(({ at, state }) => [`${at.note} ${at.line_id}`, state]));
const state = (r: Resonance, note: string) => r.reactions.find(({ at }) => at.note === note)?.state;
const placesOf = (r: Resonance) =>
  r.origins.map(({ places }) =>
    places.map((p) => ('note' in p ? p.note : 'path' in p ? p.path : p.commit)).join(' = '),
  );

const says = (id: string, more: Partial<Observation>): Observation => ({
  id: id.padEnd(12, '0'),
  says: `Line ${id}.`,
  ...more,
});
const backs = CLAIM.line_id;

function freeze<T>(value: T): T {
  if (typeof value === 'object' && value !== null && !Object.isFrozen(value)) {
    Object.freeze(value);
    Object.values(value).forEach(freeze);
  }
  return value;
}

describe('origins', () => {
  it('counts one source once, however many agents pass it on', () => {
    const r = of(COPIED);
    expect(placesOf(r)).toEqual(['sources/pump-log.md']);
    expect(r.reinforced).toBe(false);
    expect(r.complete).toBe(true);
    expect([state(r, 'digest.md'), state(r, 'scout.md')]).toEqual(['repeated', 'repeated']);
  });

  it('is reinforced by two separate origins, with the lines that lead to each', () => {
    const r = of(REINFORCED);
    expect(r.reinforced).toBe(true);
    expect(placesOf(r).sort()).toEqual(['sources/night-visit.md', 'sources/pump-log.md']);
    expect(state(r, 'visit.md')).toBe('independent');
    const log = r.origins.find((o) => o.ids.some((id) => id.includes('pump-log')));
    expect(log?.paths.map((path) => path.map((at) => at.note))).toEqual([
      [],
      ['digest.md'],
      ['scout.md', 'digest.md'],
    ]);
  });

  it('counts separate origins, not writers: one writer may bring both', () => {
    const r = of({
      'pump.md': [{ ...CLAIM_LINE, src: ['sources/a.md', 'sources/b.md'] }],
      'sources/a.md': 'a',
      'sources/b.md': 'b',
    });
    expect(r.reinforced).toBe(true);
    expect(r.reactions).toEqual([]);
  });

  it('takes the same text saved under two names as one origin', () => {
    const r = of({ ...REINFORCED, 'sources/night-visit.md': 'Pump log, first copy' });
    expect(r.reinforced).toBe(false);
    expect(placesOf(r)).toEqual(['sources/pump-log.md = sources/night-visit.md']);
    expect(state(r, 'visit.md')).toBe('repeated');
  });

  it('counts a code file once at any commit, and apart from a source', () => {
    const r = of({
      ...COPIED,
      'code.md': [
        says('a1', { code: ['pump.rs'], endorses: backs }),
        says('a2', { code: [`pump.rs@${'ab'.repeat(20)}`], endorses: backs }),
      ],
    });
    expect(placesOf(r).sort()).toEqual(['pump.rs', 'sources/pump-log.md']);
    expect(states(r)).toMatchObject({
      'code.md a10000000000': 'independent',
      'code.md a20000000000': 'repeated',
    });
    expect(r.origins.find((o) => o.key.startsWith('code'))).toMatchObject({ drift: 'changed' });
  });

  it('does not follow what an endorsement endorses, nor what a writer was served', () => {
    const r = of({
      ...REINFORCED,
      'visit.md': [says('b1', { endorses: backs, served: { 'sources/night-visit.md': 'x' } })],
    });
    expect(state(r, 'visit.md')).toBe('endorsement');
    expect(r.reinforced).toBe(false);
  });

  it('does not reach a source through what a cited line endorses', () => {
    const r = of({
      ...COPIED,
      'pump.md': [{ ...CLAIM_LINE, src: ['sources/pump-log.md', 'a.md'] }],
      'a.md': [says('b2', { endorses: says('b3', {}).id })],
      'b.md': [says('b3', { src: ['sources/other.md'] })],
      'sources/other.md': 'other',
    });
    expect([r.origins.length, state(r, 'a.md')]).toEqual([1, 'uncertain']);
  });

  it('gives the same answer whatever order the answers came in', () => {
    const { reads, links } = answers(DISPUTED);
    const turned = classify({
      claim: CLAIM,
      reads: [...reads].reverse(),
      links: [...links].reverse(),
    });
    const r = of(DISPUTED);
    expect(states(turned)).toEqual(states(r));
    expect(turned.origins).toEqual(r.origins);
  });

  it('lists a path once, though the line cites the origin twice', () => {
    const r = of({
      ...COPIED,
      'pump.md': [{ ...CLAIM_LINE, src: ['sources/pump-log.md', 'sources/again.md'] }],
      'sources/again.md': 'Pump log, first copy',
    });
    expect(r.origins).toHaveLength(1);
    expect(r.origins[0]?.paths.filter((path) => path.length === 0)).toHaveLength(1);
  });

  it('changes nothing it is given, and no confidence', () => {
    const input = freeze({ claim: CLAIM, ...answers(DISPUTED) });
    const copy = structuredClone(input);
    const r = classify(input);
    expect(input).toEqual(copy);
    expect(r.lines.get(JSON.stringify([VAULT, 'pump.md', backs]))?.line.provenance).toBe(
      'inferred',
    );
  });
});

describe('what a line does', () => {
  it('keeps contradiction, endorsement, uncertain origin, repeats and old lines apart', () => {
    const r = of(DISPUTED);
    expect(states(r)).toEqual({
      'digest.md d19e57000001': 'repeated',
      'scout.md 5c0070000001': 'repeated',
      'visit.md 715170000001': 'independent',
      'review.md a9ee00000001': 'endorsement',
      'review.md d15a00000001': 'contradiction',
      'review.md 5ee400000001': 'uncertain',
      'review.md 01d000000001': 'not-current',
    });
    // The bench test speaks against the claim, and the thermostat line was replaced.
    expect(placesOf(r).sort()).toEqual(['sources/night-visit.md', 'sources/pump-log.md']);
  });

  it('finds a circle of citations, through other lines or through the claim', () => {
    const circle = of({
      ...COPIED,
      'x.md': [says('c1', { src: ['y.md'], endorses: backs })],
      'y.md': [says('c2', { src: ['z.md'] })],
      'z.md': [says('c3', { src: ['y.md'] })],
      'back.md': [says('c4', { src: ['pump.md'], endorses: backs })],
    });
    expect(circle.reinforced).toBe(false);
    expect(circle.complete).toBe(false);
    for (const note of ['x.md', 'back.md']) {
      const found = circle.reactions.find(({ at }) => at.note === note);
      expect(found?.state).toBe('uncertain');
      expect(found?.gaps.map((g) => g.reason)).toEqual(['circular']);
    }
  });

  it('does not take a diamond for a circle', () => {
    const r = of({
      ...COPIED,
      'top.md': [says('d1', { src: ['left.md', 'right.md'], endorses: backs })],
      'left.md': [says('d2', { src: ['digest.md'] })],
      'right.md': [says('d3', { src: ['digest.md'] })],
    });
    expect(r.reactions.find(({ at }) => at.note === 'top.md')).toMatchObject({
      state: 'repeated',
      gaps: [],
    });
  });

  it('still counts an origin beside a circle', () => {
    const r = of({
      ...REINFORCED,
      'visit.md': [says('e1', { src: ['sources/night-visit.md', 'loop.md'], endorses: backs })],
      'loop.md': [says('e2', { src: ['loop.md'] })],
    });
    expect(r.reinforced).toBe(true);
    expect(r.complete).toBe(false);
    expect(state(r, 'visit.md')).toBe('independent');
  });

  it.each([
    ['replaced', { replaced: { by: '5c0070000001', on: '2026-11-06' } }],
    ['not started', { written: '2999-01-01' }],
  ])('stops counting a line that is %s', (_, change) => {
    const r = of({ ...REINFORCED, 'visit.md': [{ ...VISIT, ...change }] });
    expect(state(r, 'visit.md')).toBe('not-current');
    expect(r.reinforced).toBe(false);
  });

  it('stops counting a line that was taken out of its note, when the link is older', () => {
    const { reads } = answers({ ...REINFORCED, 'visit.md': [] });
    const r = classify({ claim: CLAIM, reads, links: answers(REINFORCED).links });
    expect(state(r, 'visit.md')).toBe('not-current');
    expect(r.reinforced).toBe(false);
  });

  it('counts by the day shown', () => {
    const memory = {
      ...REINFORCED,
      'visit.md': [
        { ...VISIT, replaced: { by: says('a1', {}).id, on: '2026-11-08' } },
        says('a1', { written: '2026-11-08' }),
      ],
    };
    expect(of(memory, { asOf: '2026-11-07' }).reinforced).toBe(true);
    expect(of(memory, { asOf: '2026-11-08' }).reinforced).toBe(false);
    expect(of(memory, { asOf: '2026-11-04' }).reinforced).toBe(false);
  });

  it('carries nothing through a line that was replaced or that contradicts the claim', () => {
    const through = (middle: Partial<Observation>) =>
      of({
        ...COPIED,
        'sources/other.md': 'other',
        'middle.md': [says('f1', { src: ['sources/other.md'], ...middle })],
        'top.md': [says('f2', { src: ['middle.md'], endorses: backs })],
      });
    expect(through({}).reinforced).toBe(true);
    const replaced = through({ replaced: { by: 'd19e57000001', on: '2026-11-03' } });
    expect([replaced.reinforced, state(replaced, 'top.md')]).toEqual([false, 'uncertain']);
    const against = through({ contradicts: backs });
    expect([against.reinforced, state(against, 'top.md')]).toEqual([false, 'uncertain']);
  });

  it('takes a line that both contradicts and endorses the claim for a contradiction', () => {
    const both = {
      ...COPIED,
      'x.md': [says('f3', { src: ['sources/x.md'], endorses: backs, contradicts: backs })],
      'sources/x.md': 'x',
    };
    const { reads, links } = answers(both);
    for (const order of [links, [...links].reverse()]) {
      const r = classify({ claim: CLAIM, reads, links: order });
      expect([state(r, 'x.md'), r.reinforced]).toEqual(['contradiction', false]);
    }
  });

  it.each([
    ['not-current', 'not-current', { replaced: { by: 'd19e57000001', on: '2026-11-03' } }],
    ['contradiction', 'contradicts', { contradicts: backs }],
    ['contradiction', 'contradicts', { contradicts: backs, src: [] }],
    ['not-current', 'not-current', { src: [], replaced: { by: 'd19e57000001', on: '2026-11-03' } }],
    ['endorsement', 'no-origin', { endorses: backs, src: [] }],
  ])('is not complete when the claim itself cites a line that is: %s', (does, reason, change) => {
    const r = of({
      ...COPIED,
      'pump.md': [{ ...CLAIM_LINE, src: ['sources/pump-log.md', 'x.md'] }],
      'x.md': [says('f4', { src: ['sources/x.md'], ...change })],
      'sources/x.md': 'x',
    });
    expect(state(r, 'x.md')).toBe(does);
    expect(r.gaps.map((g) => g.reason)).toEqual([reason]);
    expect([r.reinforced, r.complete]).toEqual([false, false]);
  });

  it('says once that a line the claim cites leads nowhere', () => {
    const r = of({
      ...COPIED,
      'pump.md': [{ ...CLAIM_LINE, src: ['sources/pump-log.md', 'x.md'] }],
      'x.md': [says('f6', {})],
    });
    expect([r.gaps, r.complete]).toEqual([[], false]);
    expect(r.reactions.find(({ at }) => at.note === 'x.md')).toMatchObject({
      state: 'uncertain',
      gaps: [{ reason: 'no-origin' }],
    });
  });

  it('lists a cited line that was taken out of its note', () => {
    const memory = {
      ...COPIED,
      'pump.md': [{ ...CLAIM_LINE, src: ['sources/pump-log.md', 'x.md'] }],
      'x.md': [says('f5', { src: ['sources/pump-log.md'] })],
    };
    const at = says('f5', {}).id;
    const links = answers(memory).links.map((link): Link =>
      'note' in link.to && link.to.note === 'x.md'
        ? { ...link, to: { ...link.to, line_id: at } }
        : link,
    );
    const { reads } = answers({ ...memory, 'x.md': [] });
    const r = classify({ claim: CLAIM, reads, links });
    expect(state(r, 'x.md')).toBe('not-current');
    expect(r.gaps.map((g) => g.reason)).toEqual(['not-current']);
  });

  it('reinforces no claim that was replaced or was not read', () => {
    const old = { ...CLAIM_LINE, replaced: { by: 'd19e57000001', on: '2026-11-04' } };
    expect(of({ ...REINFORCED, 'pump.md': [old] })).toMatchObject({
      reinforced: false,
      status: 'not-current',
    });
    const { reads, links } = answers(REINFORCED);
    const unread = classify({
      claim: CLAIM,
      reads: reads.filter(({ loc }) => 'note' in loc && loc.note !== 'pump.md'),
      links,
    });
    expect(unread).toMatchObject({ reinforced: false, status: 'unread', loaded: false });
  });
});

describe('what cannot be followed', () => {
  it('says that a kept source cannot be opened, and nothing else about it', () => {
    const r = of(REINFORCED, {}, ['sources/night-visit.md']);
    expect(r.reinforced).toBe(false);
    expect(state(r, 'visit.md')).toBe('uncertain');
    const { lines, ...said } = r;
    expect(JSON.stringify(said)).not.toContain('night-visit');
    // Two kept sources read the same as one, or as one that never was.
    const cites = (src: string[]) =>
      of({ ...REINFORCED, 'visit.md': [{ ...VISIT, src }] }, {}, [
        'sources/night-visit.md',
        'sources/thermostat.md',
      ]);
    const one = cites(['sources/night-visit.md']).reactions;
    expect(cites(['sources/night-visit.md', 'sources/thermostat.md']).reactions).toEqual(one);
    expect(cites(['sources/never-was.md']).reactions).toEqual(one);
    expect(lines.size).toBeGreaterThan(0);
  });

  it('names the note to read next until all are read', () => {
    const { reads, links } = answers(REINFORCED);
    let have = reads.filter(({ loc }) => 'note' in loc && loc.note === 'pump.md');
    for (let round = 0; ; round += 1) {
      const r = classify({ claim: CLAIM, reads: have, links });
      const wanted = new Set(r.reactions.flatMap((x) => x.gaps.flatMap((g) => g.to?.note ?? [])));
      if (wanted.size === 0) {
        expect(r).toEqual(of(REINFORCED));
        expect(round).toBeGreaterThan(0);
        break;
      }
      expect(r.loaded).toBe(false);
      expect(round).toBeLessThan(5);
      have = [...have, ...reads.filter(({ loc }) => 'note' in loc && wanted.has(loc.note))];
    }
  });

  it('notices a citation or an anchor whose link did not arrive', () => {
    const memory = { ...COPIED, 'code.md': [says('a1', { code: ['pump.rs'], endorses: backs })] };
    const { reads, links } = answers(memory);
    const r = classify({
      claim: CLAIM,
      reads,
      links: links.filter((l) => l.name === 'endorses'),
    });
    expect(r.gaps.map((g) => g.reason)).toEqual(['unlinked']);
    expect(state(r, 'code.md')).toBe('uncertain');
    expect(r.loaded).toBe(false);
  });

  it.each([
    ['ambiguous', [says('a1', {}), says('a2', {})]],
    ['no-origin', [says('a1', {})]],
    ['no-origin', []],
    ['unresolved', [says('a1', { code: ['!pump.rs'] })]],
  ])('calls the origin uncertain: %s', (reason, middle) => {
    const r = of({
      ...COPIED,
      'middle.md': middle,
      'top.md': [says('b1', { src: ['middle.md'], endorses: backs })],
    });
    const top = r.reactions.find(({ at }) => at.note === 'top.md');
    expect(top?.state).toBe('uncertain');
    expect(top?.gaps.map((g) => g.reason)).toEqual([reason]);
  });

  it('does not take a note read in part for one with a single observation', () => {
    const memory = { ...COPIED, 'two.md': [says('a1', { src: ['sources/pump-log.md'] })] };
    const { reads, links } = answers({
      ...memory,
      'top.md': [says('b1', { src: ['two.md'], endorses: backs })],
    });
    const cut = reads.map((read): ReadResult =>
      'note' in read.loc && read.loc.note === 'two.md' ? { ...read, truncated: true } : read,
    );
    const r = classify({ claim: CLAIM, reads: cut, links });
    expect(r.reactions.find(({ at }) => at.note === 'top.md')?.gaps[0]?.reason).toBe('unread');
  });
});

describe('arrivals', () => {
  const news = (before: Resonance, after: Resonance) =>
    arrivals(before, after).flatMap(({ places }) => places.map((p) => ('note' in p ? p.note : '')));

  it('is the origin that is new', () => {
    expect(news(of(COPIED), of(REINFORCED))).toEqual(['sources/night-visit.md']);
    expect(news(of(REINFORCED), of(REINFORCED))).toEqual([]);
  });

  it('is nothing for a burst of duplicates', () => {
    const r = of(burst(REINFORCED, 'sources/pump-log.md', 500));
    expect(r.origins).toHaveLength(2);
    expect(r.reactions.filter((x) => x.state === 'repeated')).toHaveLength(502);
    expect(news(of(REINFORCED), r)).toEqual([]);
  });

  it('is one origin for a burst that copies a new source', () => {
    const memory = burst({ ...COPIED, 'sources/new.md': 'new' }, 'sources/new.md', 50);
    expect(news(of(COPIED), of(memory))).toEqual(['sources/new.md']);
    expect(of(memory).reactions.filter((x) => x.state === 'independent')).toHaveLength(1);
  });

  it('is nothing when a counted source is edited or renamed', () => {
    const edited = of({ ...REINFORCED, 'sources/night-visit.md': 'Priya’s notes, corrected' });
    expect(edited.origins).toHaveLength(2);
    expect(news(of(REINFORCED), edited)).toEqual([]);
    const { 'sources/night-visit.md': text, ...rest } = REINFORCED;
    const renamed = of({
      ...rest,
      'sources/visit-1.md': text as string,
      'visit.md': [{ ...VISIT, src: ['sources/visit-1.md'] }],
    });
    expect(renamed.reinforced).toBe(true);
    expect(news(of(REINFORCED), renamed)).toEqual([]);
  });

  it('knows from what a writer was served that a cited source was edited since', () => {
    const r = of({
      ...REINFORCED,
      'visit.md': [{ ...VISIT, served: { 'sources/night-visit.md': 'draft' } }],
    });
    expect(r.origins).toHaveLength(2);
    expect(r.origins.map((o) => o.versions.length).sort()).toEqual([1, 2]);
  });

  it('is nothing while answers load, for a past day, or for another claim', () => {
    const before = of(COPIED);
    expect(news(of(COPIED, { partial: true }), of(REINFORCED))).toEqual([]);
    expect(news(before, of(REINFORCED, { partial: true }))).toEqual([]);
    expect(news(before, of(REINFORCED, { asOf: '2026-11-20' }))).toEqual([]);
    expect(news({ ...before, claim: { ...CLAIM, line_id: 'other' } }, of(REINFORCED))).toEqual([]);
  });

  it('is nothing for a first origin or an endorsement', () => {
    const bare = { 'pump.md': [{ ...CLAIM_LINE, src: [] }] };
    const first = {
      ...bare,
      'a.md': [says('a1', { src: ['sources/a.md'], endorses: backs })],
      'sources/a.md': 'a',
    };
    expect(of(first).origins).toHaveLength(1);
    expect(news(of(bare), of(first))).toEqual([]);
  });
});

// The answers of a real server to the synthetic story of #653, and what its own walk finds.
describe('the recorded lift story of examples/source-lineage', () => {
  const rows = recorded
    .trim()
    .split('\n')
    .map((row) => JSON.parse(row) as [string, unknown, unknown]);
  const reads = rows.filter(([tool]) => tool === 'read').map(([, , body]) => body as ReadResult);
  const links = rows
    .filter(([tool]) => tool === 'links')
    .flatMap(([, , body]) => (body as { edges: Link[] }).edges);
  const at = (line_id: string) =>
    classify({ claim: { vault: 'org', note: 'claims.md', line_id }, reads, links });

  it.each([
    ['95dc972e5f14', 1, true],
    ['41dd9bed37a1', 2, true],
    ['0491b7b99873', 1, false],
  ])('%s has %i origins', (id, count, complete) => {
    const r = at(id);
    expect([r.origins.length, r.complete, r.reinforced]).toEqual([count, complete, count > 1]);
    expect(r.loaded).toBe(true);
  });

  it('finds the review of the first claim, which cites nothing', () => {
    expect(state(at('95dc972e5f14'), 'review.md')).toBe('endorsement');
  });
});
