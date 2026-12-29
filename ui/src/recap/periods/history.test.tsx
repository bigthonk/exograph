import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import type { NoteLoc, ObsLine } from '../../api/generated';
import { reviewInput } from '../../briefing/private-review/input';
import { rulesOf } from '../../briefing/rediscovery/exclusions';
import { withoutExcluded } from '../review/exclusions';
import { PeriodReview, type Evidence, type ReviewInput } from './index';

const vault = 'team/harbor';
const note = 'decisions/refunds.md';
const checksum = 'sha256:' + 'a'.repeat(64);
const loc = (line_id: string): NoteLoc => ({ vault, note, checksum, line_id });
const start = loc('111111111111');
const middle = loc('222222222222');
const end = loc('333333333333');
const first = '- [decision] Limit €50 #stated (by:alex 2026-03-09)';
const change =
  '- [supersedes] Limit €80, replacing [[Refunds#^111111111111]] @effective:2026-02-16 #stated (by:alex 2026-03-11) (2026-02-13)';
const restore =
  '- [supersedes] Limit €50, replacing [[Refunds#^222222222222]] @effective:2026-02-14 #stated (by:alex 2026-03-15)';
const records = new Map([
  [start.line_id, first],
  [middle.line_id, change],
  [end.line_id, restore],
]);
const opening: Evidence = {
  theme: 'decision',
  origin: 'new',
  at: '2026-03-09',
  summary: 'Limit €50',
  sources: [start],
};
const reversal: Evidence = {
  ...opening,
  theme: 'view',
  at: '2026-03-11',
  summary: 'Now €80',
  sources: [start, middle],
};
const restoration: Evidence = {
  ...reversal,
  at: '2026-03-15',
  summary: 'Back to €50',
  sources: [middle, end],
};
const week: ReviewInput = {
  day: '2026-03-13',
  kind: 'week',
  timeZone: 'UTC',
  coverage: { from: '2026-03-09', through: '2026-03-15', complete: true },
  evidence: [opening, reversal, restoration],
  readSource: (line) => {
    const excerpt = records.get(line.line_id);
    return line.vault === vault && line.note === note && line.checksum === checksum && excerpt
      ? { excerpt, provenance: 'stated' }
      : undefined;
  },
};
const history = () => screen.getByRole('region', { name: 'Reversal and restoration' });

it.each(['oldest', 'newest'])(
  'links every replacement once, %s first in the input',
  async (order) => {
    const evidence = [...week.evidence, { ...restoration }];
    if (order === 'newest') evidence.reverse();
    const user = userEvent.setup();
    const { rerender, container } = render(<PeriodReview {...week} evidence={evidence} />);
    const chain = within(history());
    expect(chain.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual(
      [start, middle, end].map(
        ({ line_id }) =>
          '/inspect?vault=team%2Fharbor&note=decisions%2Frefunds.md&line=' + String(line_id),
      ),
    );
    expect(chain.getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      expect.stringMatching(/Opening.*Limit €50.*Written 2026-03-09/),
      expect.stringMatching(
        /Reversal.*Limit €80.*Written 2026-03-11.*Effective from 2026-02-16.*Observed 2026-02-13/,
      ),
      expect.stringMatching(
        /Restoration.*Limit €50.*Written 2026-03-15.*Effective from 2026-02-14/,
      ),
    ]);
    await user.click(chain.getByRole('button', { name: /Inspect sources/ }));
    expect(chain.getAllByRole('blockquote').map((line) => line.textContent)).toEqual([
      first,
      change,
      restore,
    ]);
    rerender(
      <PeriodReview
        {...week}
        evidence={evidence}
        readSource={(line) => (line.line_id === middle.line_id ? undefined : week.readSource(line))}
      />,
    );
    expect(screen.getByText(/Decision history is incomplete/)).toBeVisible();
    expect(container.innerHTML).not.toMatch(
      /€80|222222222222|Back to|Restoration|No explicit reversal/,
    );
    rerender(<PeriodReview {...week} mode="presentation" />);
    expect(container.innerHTML).not.toMatch(/Refunds|222222222222|\/inspect|by:alex/);
  },
);

it.each(['oldest', 'newest'])('does not connect matching reports, %s first', async (order) => {
  const evidence = [opening, { ...opening, at: '2026-03-15' }];
  if (order === 'newest') evidence.reverse();
  const { container } = render(<PeriodReview {...week} evidence={evidence} />);
  expect(screen.getByText(/No explicit reversal/)).toBeVisible();
  expect(screen.getAllByText('Limit €50')).toHaveLength(1);
  expect(container.querySelector('a')).toBeNull();
  await userEvent.click(screen.getByRole('button', { name: /Inspect sources/ }));
  expect(screen.getByRole('blockquote')).toHaveTextContent(first);
});

it.each([
  change.replace('Refunds', 'Unrelated'),
  change.replace('111111111111', '333333333333'),
  change.replace('2026-03-11', '2026-03-15'),
  change.replace('2026-03-11', '2026-03'),
  change.replace('(by:alex 2026-03-11)', ''),
  change.replace('supersedes', 'fact'),
])('withholds an unverified step (%#)', (excerpt) => {
  render(
    <PeriodReview
      {...week}
      evidence={[restoration]}
      readSource={(where) =>
        where.line_id === middle.line_id
          ? { excerpt, provenance: 'stated' }
          : week.readSource(where)
      }
    />,
  );
  expect(screen.getByText(/Decision history is incomplete/)).toBeVisible();
  expect(screen.queryByRole('link')).toBeNull();
});

it.each([
  { at: '2026-03-15T03:00:00Z', origin: 'new', label: 'New work · 2026-03-14' },
  { at: '2026-05-06', origin: 'import', label: 'Imported · 2026-05-06' },
] as const)(
  'places the highlight at $at and the linked change on its written day',
  ({ at, origin, label }) => {
    const { container } = render(
      <PeriodReview
        {...week}
        kind="year"
        timeZone="America/New_York"
        coverage={{ from: '2026-01-01', through: '2026-12-31', complete: true }}
        evidence={[{ ...restoration, at, origin }]}
      />,
    );
    expect(container).toHaveTextContent(label);
    expect(history()).toHaveTextContent(/Restoration · Limit €50.*Written 2026-03-15/);
    expect(screen.queryByText(/Decision history is incomplete/)).toBeNull();
  },
);

it('keeps a one-source reflection separate from a replacement with missing support', () => {
  const view = { ...opening, theme: 'view' as const, summary: 'I reconsidered the limit.' };
  const { rerender } = render(<PeriodReview {...week} evidence={[view]} />);
  expect(screen.getByText(view.summary)).toBeVisible();
  expect(screen.queryByText(/Decision history is incomplete/)).toBeNull();
  rerender(<PeriodReview {...week} evidence={[{ ...restoration, sources: [end] }]} />);
  expect(screen.getByText(/Decision history is incomplete/)).toBeVisible();
});

it('keeps a supplied line span for the first step', async () => {
  const report = { ...opening, sources: [{ ...start, lines: [12, 12] as [number, number] }] };
  render(<PeriodReview {...week} evidence={[restoration, report]} />);
  const chain = within(history());
  await userEvent.click(chain.getByRole('button', { name: /Inspect sources/ }));
  expect(chain.getByText(/lines 12–12/)).toBeVisible();
});

it('uses written days inside the selected period, even when effective dates run backwards', () => {
  const early: ReviewInput['readSource'] = (where) =>
    where.line_id === start.line_id
      ? { excerpt: first.replace('03-09', '03-08'), provenance: 'stated' }
      : week.readSource(where);
  const props = {
    ...week,
    evidence: [restoration],
    readSource: early,
    coverage: { from: '2026-01-01', through: '2026-12-31', complete: true },
  };
  const { rerender } = render(<PeriodReview {...props} />);
  expect(screen.getByText(/No explicit reversal/)).toBeVisible();
  rerender(<PeriodReview {...props} kind="year" />);
  expect(history()).toHaveTextContent('Written 2026-03-08');
});

it('keeps the objection to an earlier report and drops the trace if that source becomes unreadable', async () => {
  const objection = loc('444444444444');
  const disputed = { ...reversal, conflicts: [objection] };
  const evidence = [restoration, disputed, disputed];
  const { rerender } = render(
    <PeriodReview
      {...week}
      evidence={evidence}
      readSource={(where) =>
        where === objection
          ? { excerpt: 'Check the limit', provenance: 'stated' }
          : week.readSource(where)
      }
    />,
  );
  expect(history()).toHaveTextContent('Sources disagree');
  await userEvent.click(within(history()).getByRole('button', { name: /Inspect sources/ }));
  expect(screen.getByText('Check the limit')).toBeVisible();
  rerender(<PeriodReview {...week} evidence={evidence} />);
  expect(screen.getByText(/Decision history is incomplete/)).toBeVisible();
  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.queryByText('Check the limit')).toBeNull();
});

it('briefing-7: follows the earlier pointer through the same filtered reader as the current claim', () => {
  const lines: ObsLine[] = [start, middle, end].map((where, i) => ({
    loc: { ...where, lines: [i + 1, i + 1] },
    category: i ? 'supersedes' : 'decision',
    provenance: 'stated',
    written: week.evidence[i]?.at ?? '',
    author: {
      id: '12345678',
      kind: 'human',
      actor: 'person:alex',
      chain: ['person:alex'],
      owners: {},
      identity_trust: 'credential',
      origin: 'record',
    },
    sources: [],
    anchors: [],
    pointers: [],
    superseded_by: i === 0 ? [middle] : i === 1 ? [end] : [],
  }));
  const rules = rulesOf({});
  const { evidence, readSource } = reviewInput(
    {
      scope: { vault, folder: null },
      listed: [],
      folders: null,
      gaps: [],
      review: { inference: [], drift: [] },
      notes: [
        {
          vault,
          path: note,
          title: 'Refunds',
          lines,
          text: new Map([
            [1, first],
            [2, change],
            [3, restore],
          ]),
        },
      ],
    },
    { leftOut: { rules, topics: [] }, fresh: true, today: '2026-03-15' },
  );
  expect(evidence).toHaveLength(1);
  const shown = withoutExcluded({ evidence, readSource }, rules, [vault]);
  const { rerender } = render(<PeriodReview {...week} {...shown} />);
  expect(history()).toBeVisible();
  const limited = withoutExcluded({ evidence, readSource }, rulesOf({ categories: ['decision'] }), [
    vault,
  ]);
  rerender(<PeriodReview {...week} {...limited} />);
  expect(screen.getByText(/Decision history is incomplete/)).toBeVisible();
  expect(screen.queryByRole('link')).toBeNull();
});
