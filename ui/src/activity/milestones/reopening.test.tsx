import { render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it } from 'vitest';

import { all, line, link, note, OPTIONS, replacedBy, SESSION, typed, VAULT } from './fixture';
import { Milestones, milestonesOf, topicDepth, type History } from './index';
import { resetMemory } from './memory';

const path = 'policy.md';
const by = (id: string) => replacedBy(path, id);
const against = (id: string, target: string) =>
  link([path, id], [path, target], { name: 'contradicts' });
const sides = [
  line('claim', '2026-01-01', by('choice')),
  line('objection', '2026-01-02', { category: 'contradiction', ...by('choice') }),
];
const choice = line('choice', '2026-01-03', {
  category: 'supersedes',
  valid: { from: '2026-01-03', to: '2026-01-04' },
  ...by('withdraw'),
});
const withdrawal = line('withdraw', '2026-01-06', {
  category: 'supersedes',
  valid: { from: '2026-01-04' },
  ...by('adopt'),
});
const fresh = line('fresh', '2026-01-07', { category: 'contradiction', ...by('adopt') });
const adoption = line('adopt', '2026-01-08', {
  category: 'supersedes',
  valid: { from: '2026-01-10' },
});
const history = (...lines: ReturnType<typeof line>[]): History => ({
  scope: { vault: VAULT, folder: null },
  notes: all(note(path, [...sides, ...lines])),
  links: all(against('objection', 'claim')),
});
const full = {
  ...history(choice, withdrawal, fresh, adoption),
  links: all(against('objection', 'claim'), against('fresh', 'withdraw')),
};
const at = (day: string) => ({ ...OPTIONS, now: new Date(day) });
const conflict = (h: History, day = '2026-01-10') =>
  milestonesOf(h, at(day)).milestones.find((m) => m.kind === 'conflict');

afterEach(resetMemory);

it('keeps the first settlement while following withdrawals, fresh objections and adoption', () => {
  expect(conflict(full, '2026-01-02')).toBeUndefined();
  for (const [day, state, evidence, open] of [
    ['2026-01-03', 'settled', [], 0],
    ['2026-01-04', 'settled', [], 0],
    ['2026-01-05', 'settled', [], 0],
    ['2026-01-06', 'open', ['withdraw'], 1],
    ['2026-01-09', 'open', ['withdraw', 'fresh'], 2],
    ['2026-01-10', 'settled', ['withdraw', 'fresh', 'adopt'], 0],
  ] as const) {
    const m = conflict(full, day);
    expect(m).toMatchObject({ day: '2026-01-03', current: { state, asOf: day } });
    expect(m?.current?.evidence.map((e) => e.line)).toEqual(evidence);
    const [topic] = topicDepth(
      [{ id: 'p', label: 'Policy', vault: VAULT, notes: [path] }],
      full,
      at(day),
    );
    expect(topic?.questions.value).toBe(open);
  }
});

it('does not revive a settlement from a one-sided correction or a busy note', () => {
  const busy = Array.from({ length: 30 }, (_, i) => line(String(i), '2026-01-09'));
  expect(conflict(history(choice, withdrawal, adoption, ...busy))?.current?.state).toBe('open');
  const ended = line('choice', '2026-01-03', { valid: { from: '2026-01-03', to: '2026-01-04' } });
  expect(conflict(history(ended))?.current).toMatchObject({
    state: 'open',
    evidence: [{ line: 'choice', role: 'Settlement ended on 2026-01-04' }],
  });
});

it('keeps incomplete, undated and same-day evidence uncertain', () => {
  for (const h of [
    history(choice),
    history(choice, typed(withdrawal), adoption),
    history(choice, { ...withdrawal, cut: true }, adoption),
    { ...full, links: { ...full.links, complete: false } },
    { ...full, notes: { ...full.notes, complete: false } },
    history(choice, line('withdraw', '2026-01-03')),
  ]) {
    expect(conflict(h)).toMatchObject({ day: '2026-01-03', current: { state: 'unknown' } });
  }
});

it('shows the exact reopening line, drops it on access loss and ignores hidden evidence', () => {
  const vault = 'team/review';
  const settled = line('choice', '2026-01-03');
  const base = history(settled);
  const extra = note(
    'challenge.md',
    [line('fresh', '2026-01-05', { category: 'contradiction' })],
    vault,
  );
  const edge = link([extra.path, 'fresh'], [path, 'choice'], { name: 'contradicts' });
  const more = {
    ...base,
    notes: all(...base.notes.records, extra),
    links: all(against('objection', 'claim'), { ...edge, from: { ...edge.from, vault } }),
  };
  expect(milestonesOf(more, OPTIONS)).toEqual(milestonesOf(base, OPTIONS));
  const topic = { id: 'p', label: 'Policy', vault: VAULT, notes: [path] };
  const depth = (readable: string[]) =>
    topicDepth([topic], more, { ...OPTIONS, readable })[0]?.questions;
  expect(depth([VAULT, vault])).toMatchObject({ value: 1, evidence: [{ line: 'objection' }] });
  expect(depth([VAULT])?.value).toBe(0);
  const view = (read: string[]) => (
    <MemoryRouter>
      <Milestones
        history={more}
        now={OPTIONS.now}
        session={{ ...SESSION, vaults: { read, write: [] } }}
      />
    </MemoryRouter>
  );
  const { rerender } = render(view([VAULT, vault]));
  const article = screen.getByRole('article');
  expect(article).toHaveTextContent('Open again');
  expect(article).toHaveTextContent('2026-01-05');
  expect(within(article).getByRole('link', { name: /challenge.md, line fresh/ })).toHaveAttribute(
    'href',
    '/inspect?vault=team%2Freview&note=challenge.md&line=fresh',
  );
  rerender(view([VAULT]));
  expect(screen.queryByText(/challenge.md/)).toBeNull();
  expect(screen.getByRole('article')).toHaveTextContent('Settled');
});

it('matches a stated withdrawal to the exact cited source and respects the write cutoff', () => {
  const sources = [{ target: 'Receipt', resolved: true }];
  const choice = line('choice', '2026-01-03', { sources });
  const withdrawn = line('notice', '2026-01-06', { category: 'withdrawal', sources });
  const cited = (id: string, name = 'receipt') =>
    link([path, id], [`sources/${name}.md`], { name: 'src' });
  const from = (notice = withdrawn, name?: string) => ({
    ...history(choice, notice),
    links: all(against('objection', 'claim'), cited('choice'), cited('notice', name)),
  });
  expect(conflict(from(), '2026-01-05')?.current?.state).toBe('settled');
  expect(conflict(from())?.current).toMatchObject({
    state: 'open',
    evidence: [{ line: 'notice', role: 'Source withdrawn on 2026-01-06' }],
  });
  expect(conflict(from(typed(withdrawn)))?.current?.state).toBe('unknown');
  expect(conflict(from(withdrawn, 'other'))?.current?.state).toBe('settled');
});

it('accepts a later correction of both sides, but leaves an unanswered new objection open', () => {
  const again = { superseded_by: [...by('choice').superseded_by, ...by('adopt').superseded_by] };
  const renewed = {
    ...history(),
    notes: all(
      note(path, [
        ...sides.map((side) => ({ ...side, ...again })),
        choice,
        withdrawal,
        adoption,
        line('objection2', '2026-01-07', { category: 'contradiction' }),
      ]),
    ),
  };
  expect(conflict(renewed)).toMatchObject({ day: '2026-01-03', current: { state: 'settled' } });
  const challenged = {
    ...renewed,
    links: all(against('objection', 'claim'), against('objection2', 'choice')),
  };
  expect(conflict(challenged)?.current?.state).toBe('open');
  const reversed = full.notes.records.map((n) => ({ ...n, lines: [...n.lines].reverse() }));
  expect(
    conflict({
      ...full,
      notes: all(...reversed),
      links: all(...full.links.records, ...full.links.records),
    }),
  ).toEqual(conflict(full));
});

it('retains the evidence for a renewed adoption that expired, without reviving the older one', () => {
  const expired = { ...adoption, valid: { from: '2026-01-10', to: '2026-01-12' } };
  const after = { ...history(choice, withdrawal, fresh, expired), links: full.links };
  expect(conflict(after, '2026-01-12')?.current).toMatchObject({
    state: 'open',
    evidence: [
      { line: 'withdraw' },
      { line: 'fresh' },
      { line: 'adopt', role: 'Joint correction on 2026-01-10' },
      { line: 'adopt', role: 'Settlement ended on 2026-01-12' },
    ],
  });
});

it('ignores future backdated settlements and handles cycles and incomplete paths', () => {
  const late = line('choice', '2026-01-05', { valid: { from: '2026-01-03' } });
  expect(conflict(history(late), '2026-01-04')).toBeUndefined();
  expect(conflict(history(late))?.day).toBe('2026-01-05');
  expect(conflict(history(choice, { ...withdrawal, ...by('choice') }))?.current?.state).toBe(
    'unknown',
  );
  expect(
    conflict({ ...history(choice, withdrawal, adoption), links: full.links })?.current?.state,
  ).toBe('unknown');
  expect(
    conflict(history(choice, { ...withdrawal, provenance: 'inferred' }, adoption))?.current?.state,
  ).toBe('unknown');
});

it('keeps a recorded first even when a step on its path has no server stamp', () => {
  const partial = {
    ...history(),
    notes: all(
      note(path, [
        line('claim', '2026-01-01', by('step')),
        line('objection', '2026-01-02', { category: 'contradiction', ...by('choice') }),
        typed(line('step', '2026-01-03', by('choice'))),
        line('choice', '2026-01-04'),
      ]),
    ),
  };
  expect(conflict(partial)).toMatchObject({ day: '2026-01-04', current: { state: 'unknown' } });
});

it('uses the text to distinguish an explicit end from a backdated replacement', () => {
  const withText = (text: string): History => {
    const record = note(path, [
      ...sides,
      { ...choice, loc: { ...choice.loc, lines: [5, 5] } },
      withdrawal,
      adoption,
    ]);
    return { ...history(), notes: all({ ...record, text: new Map([[5, text]]) }) };
  };
  const own = withText('- [supersedes] @effective[2026-01-03,2026-01-04) Adopted #stated');
  const derived = withText('- [supersedes] Adopted #stated');
  expect(conflict(own, '2026-01-04')?.current?.state).toBe('open');
  expect(conflict(derived, '2026-01-04')?.current?.state).toBe('settled');
  expect(conflict(derived, '2026-01-06')?.current?.state).toBe('open');
});

it('reopens on a fresh objection to the original claim once it takes effect', () => {
  const scope = { id: 'p', label: 'Policy', vault: VAULT, notes: [path] };
  const h = {
    ...history(
      line('choice', '2026-01-03'),
      line('challenge', '2026-01-05', {
        category: 'contradiction',
        valid: { from: '2026-01-07' },
      }),
    ),
    links: all(against('objection', 'claim'), against('challenge', 'claim')),
  };
  expect(conflict(h, '2026-01-06')?.current?.state).toBe('settled');
  expect(topicDepth([scope], h, at('2026-01-06'))[0]?.questions.value).toBe(0);
  expect(conflict(h, '2026-01-07')?.current).toMatchObject({
    state: 'open',
    evidence: [{ line: 'challenge' }],
  });
  expect(topicDepth([scope], h, at('2026-01-07'))[0]?.questions.value).toBe(2);
});

it('checks the renewed settlement against withdrawals of its own source', () => {
  const sources = [{ target: 'New receipt', resolved: true }];
  const cited = (id: string) => link([path, id], ['sources/new.md'], { name: 'src' });
  const h = {
    ...history(
      choice,
      withdrawal,
      fresh,
      { ...adoption, sources },
      line('notice', '2026-01-11', { category: 'withdrawal', sources }),
    ),
    links: all(...full.links.records, cited('adopt'), cited('notice')),
  };
  expect(conflict(h)?.current?.state).toBe('settled');
  const after = conflict(h, '2026-01-11');
  expect(after).toMatchObject({ day: '2026-01-03', current: { state: 'open' } });
  expect(after?.current?.evidence.at(-1)).toMatchObject({
    line: 'notice',
    role: 'Source withdrawn on 2026-01-11',
  });
});
