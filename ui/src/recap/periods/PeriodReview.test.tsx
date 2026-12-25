import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import type { NoteLoc } from '../../api/generated';
import { PeriodReview, type Evidence, type MetricRecord, type ReviewInput } from './index';

function source(note: string): NoteLoc {
  return {
    vault: 'team/harbor',
    note,
    checksum: 'sha256:' + 'a'.repeat(64),
    line_id: 'c850201323f6',
  };
}

const call = source('Call.md');
const ledger = source('Ledger.md');
const decision: Evidence = {
  theme: 'decision',
  at: '2026-03-10',
  origin: 'new',
  summary: 'Harbor recorded the higher refund limit.',
  sources: [call],
};
const coverage = { from: '2026-03-09', through: '2026-03-15', complete: true };
const week: ReviewInput = {
  kind: 'week',
  day: '2026-03-11',
  timeZone: 'America/New_York',
  coverage,
  evidence: [decision],
  readSource: (loc) => ({
    excerpt: loc === call ? 'The limit rose to 80 euros.' : 'The ledger still says 50 euros.',
    provenance: 'stated',
  }),
};

describe('weekly recap and annual review', () => {
  it('briefing-3: discloses partial years and limits examples to covered days', () => {
    render(
      <PeriodReview
        {...week}
        kind="year"
        evidence={[
          decision,
          { ...decision, at: '2026-05-01', theme: 'view', summary: 'Outside the sample' },
        ]}
      />,
    );
    expect(screen.getByText('Partial coverage')).toBeVisible();
    expect(screen.getByText(/2026-03-09.*2026-03-15/)).toBeVisible();
    expect(screen.getByText(decision.summary)).toBeVisible();
    expect(screen.queryByText('Outside the sample')).toBeNull();
  });
});

const metric: MetricRecord = {
  origin: 'new',
  measure: 'handoffs',
  value: 4,
  scope: 'harbor',
  timeZone: week.timeZone,
  coverage,
  sources: [call],
};
const prior = {
  ...metric,
  value: 2,
  sources: [ledger],
  coverage: { from: '2026-03-02', through: '2026-03-08', complete: true },
};

it('selects one editorial example per theme, preferring new work to imported history', () => {
  const evidence: Evidence[] = [
    { ...decision, theme: 'milestone', summary: 'I led the first dockside trial.' },
    { ...decision, origin: 'import', summary: 'An old decision.' },
    { ...decision, theme: 'collaboration', summary: 'We paired on the trial.' },
    { ...decision, theme: 'connection', summary: 'Freight reused the refunds checklist.' },
    {
      ...decision,
      theme: 'view',
      origin: 'import',
      summary: 'The team reconsidered weekend work.',
    },
    decision,
    { ...decision, summary: 'A routine decision.' },
  ];
  const { container } = render(<PeriodReview {...week} evidence={evidence} />);
  expect(
    Array.from(container.querySelectorAll('ol > li'), (li) => li.querySelector('h3')?.textContent),
  ).toEqual([
    'A decision that mattered',
    'A change of mind',
    'Across projects',
    'Working together',
    'A personal milestone',
  ]);
  expect(screen.getByText(decision.summary)).toBeVisible();
  expect(screen.getByText(/Imported/)).toBeVisible();
  expect(container).not.toHaveTextContent(/old decision|routine decision/);
  expect(screen.getAllByRole('button', { name: /Inspect sources/ })).toHaveLength(5);
});

it('uses local Monday boundaries across a DST change and keeps date-only stamps literal', () => {
  const dates: [string, boolean][] = [
    ['2026-03-02T04:59:59Z', false],
    ['2026-03-02T05:00:00Z', true],
    ['2026-03-09T04:00:00Z', false],
    ['2026-03-09T04:59:59+01:00', true],
    ['2026-03-02', true],
    ['2026-03-08T21:00', false],
    ['2026-02-30', false],
  ];
  const { rerender } = render(
    <PeriodReview {...week} day="2026-03-08" coverage={prior.coverage} evidence={[]} />,
  );
  for (const [at, expected] of dates) {
    rerender(
      <PeriodReview
        {...week}
        day="2026-03-08"
        coverage={prior.coverage}
        evidence={[{ ...decision, at }]}
      />,
    );
    const shown = screen.queryByText(decision.summary);
    expect(!!shown, at).toBe(expected);
  }
});

it('distinguishes an empty period from unknown coverage and makes no claim of zero activity', () => {
  const { rerender } = render(<PeriodReview {...week} evidence={[]} />);
  expect(screen.getByText(/No supported highlights/)).toBeVisible();
  rerender(<PeriodReview {...week} evidence={[{ ...decision, sources: [] }]} />);
  expect(screen.getByText(/No supported highlights/)).toBeVisible();
  rerender(<PeriodReview {...week} timeZone="No/Such_Zone" />);
  expect(screen.getByRole('status')).toHaveTextContent(/Coverage unavailable/);
  rerender(<PeriodReview {...week} day="2026-02-29" />);
  expect(screen.getByRole('status')).toHaveTextContent(/Coverage unavailable/);
  rerender(<PeriodReview {...week} day="2027-01-01" />);
  expect(screen.getByRole('status')).toHaveTextContent(/Coverage unavailable/);
});

it('lets the reader inspect both accounts, then drops the whole claim on access loss', async () => {
  const user = userEvent.setup();
  const props = { ...week, evidence: [{ ...decision, conflicts: [ledger] }] };
  const { container, rerender } = render(<PeriodReview {...props} />);
  expect(screen.getByText('Private draft')).toBeVisible();
  expect(screen.getByText('Sources disagree')).toBeVisible();
  expect(screen.queryByText(/publish/i)).toBeNull();
  await user.tab();
  expect(screen.getByRole('button', { name: /Inspect sources/, expanded: false })).toHaveFocus();
  await user.keyboard('{Enter}');
  expect(screen.getByText(/rose to 80/)).toBeVisible();
  expect(screen.getByText(/still says 50/)).toBeVisible();
  expect(screen.getByText(/Ledger.md/)).toHaveTextContent(/Conflicting account/);
  rerender(
    <PeriodReview
      {...props}
      readSource={(loc) => (loc === ledger ? undefined : week.readSource(loc))}
    />,
  );
  expect(container).not.toHaveTextContent(/Sources disagree|Ledger|Call|refund|euros/);
});

it('keeps presentation private and removes all source material and controls', () => {
  const props = { ...week, mode: 'presentation' as const, metrics: [metric, prior] };
  const { container, rerender } = render(<PeriodReview {...props} />);
  expect(screen.getByText(/Read only/)).toBeVisible();
  expect(screen.getByText(decision.summary)).toBeVisible();
  expect(container.querySelector('a, button, details, input')).toBeNull();
  expect(container.innerHTML).not.toMatch(/Call.md|Ledger.md|euros|c850201323f6/);
  rerender(<PeriodReview {...props} readSource={() => undefined} />);
  expect(container).not.toHaveTextContent(/refund|handoffs/);
});

it('marks tentative evidence even in presentation', () => {
  const { rerender } = render(
    <PeriodReview
      {...week}
      mode="presentation"
      readSource={() => ({ excerpt: 'A possibility', provenance: 'hunch' })}
    />,
  );
  expect(screen.getByText(/Evidence · hunch/)).toBeVisible();
  expect(screen.queryByText('A possibility')).toBeNull();
  rerender(
    <PeriodReview
      {...week}
      mode="presentation"
      evidence={[{ ...decision, sources: [call, ledger] }]}
      readSource={(loc) =>
        loc === call ? week.readSource(loc) : { excerpt: 'A possibility', provenance: 'hunch' }
      }
    />,
  );
  expect(screen.getByText('Evidence · stated, hunch')).toBeVisible();
  expect(screen.queryByText('A possibility')).toBeNull();
});

it('keeps a disclosure local to the claim the reader opened', async () => {
  const user = userEvent.setup();
  const metrics = [metric, { ...metric, measure: 'hours', sources: [ledger] }];
  const { rerender } = render(<PeriodReview {...week} metrics={metrics} />);
  await user.click(screen.getByRole('button', { name: /for A decision/ }));
  await user.click(screen.getByRole('button', { name: /for handoffs/ }));
  rerender(
    <PeriodReview
      {...week}
      evidence={[{ ...decision, sources: [ledger] }]}
      metrics={metrics}
      readSource={(loc) => (loc === call ? undefined : week.readSource(loc))}
    />,
  );
  expect(screen.queryByRole('button', { expanded: true })).toBeNull();
  expect(screen.getAllByRole('button', { expanded: false })).toHaveLength(2);
  await user.click(screen.getByRole('button', { name: /for A decision/ }));
  rerender(<PeriodReview {...week} kind="year" evidence={[{ ...decision, sources: [ledger] }]} />);
  expect(screen.getByRole('button', { expanded: false })).toHaveAccessibleName(/for A decision/);
});

describe('optional context', () => {
  it('sources both sides of an equivalent comparison and rechecks access independently', () => {
    const props = { ...week, evidence: [], metrics: [metric, prior] };
    const { container, rerender } = render(<PeriodReview {...props} />);
    expect(screen.getByText('Previous week · 2 handoffs')).toBeVisible();
    expect(screen.getAllByRole('button', { name: /Inspect sources/ })).toHaveLength(2);
    expect(container).toHaveTextContent('Call.md');
    expect(container).toHaveTextContent('Ledger.md');
    rerender(
      <PeriodReview
        {...props}
        readSource={(loc) => (loc === ledger ? undefined : week.readSource(loc))}
      />,
    );
    expect(container).toHaveTextContent('4 handoffs');
    expect(container).not.toHaveTextContent(/Previous|Ledger/);
  });

  it.each([
    { ...prior, scope: 'other' },
    { ...prior, origin: 'import' as const },
    { ...prior, measure: 'hours' },
    { ...prior, timeZone: 'UTC' },
    { ...prior, coverage: { ...prior.coverage, complete: false } },
    { ...prior, coverage: { ...prior.coverage, through: '2026-03-07' } },
  ])('omits unmatched baselines %#', (baseline) => {
    const { container } = render(<PeriodReview {...week} metrics={[metric, baseline]} />);
    expect(container).toHaveTextContent('4 handoffs');
    expect(container).not.toHaveTextContent(/Previous|Ledger/);
  });

  it('withholds comparison with gaps or conflicting totals', () => {
    const { container, rerender } = render(
      <PeriodReview
        {...week}
        coverage={{ ...coverage, complete: false }}
        metrics={[metric, prior]}
      />,
    );
    expect(container).toHaveTextContent('Partial coverage');
    expect(container).not.toHaveTextContent('Previous');
    rerender(<PeriodReview {...week} metrics={[metric, prior, { ...prior, value: 1 }]} />);
    expect(container).not.toHaveTextContent('Previous');
    rerender(<PeriodReview {...week} metrics={[metric, { ...metric, value: 9 }]} />);
    expect(container).not.toHaveTextContent('handoffs');
    const read = (loc: NoteLoc) => (loc === ledger ? undefined : week.readSource(loc));
    rerender(
      <PeriodReview
        {...week}
        readSource={read}
        metrics={[metric, { ...metric, value: 9, sources: [ledger] }]}
      />,
    );
    expect(container).not.toHaveTextContent('handoffs');
    rerender(
      <PeriodReview
        {...week}
        readSource={read}
        metrics={[metric, prior, { ...prior, value: 1, sources: [call] }]}
      />,
    );
    expect(container).not.toHaveTextContent('Previous');
  });

  it('compares complete equal-length years and separates imports from new work', () => {
    const annual = (year: number) => ({
      ...metric,
      value: year - 2020,
      origin: 'import' as const,
      coverage: {
        from: String(year) + '-01-01',
        through: String(year) + '-12-31',
        complete: true,
      },
    });
    const props = {
      ...week,
      kind: 'year' as const,
      coverage: annual(2026).coverage,
      metrics: [annual(2026), annual(2025), annual(2024)],
    };
    const { container, rerender } = render(<PeriodReview {...props} />);
    expect(container).toHaveTextContent('Imports');
    expect(container).toHaveTextContent('Previous year · 5 handoffs');
    rerender(<PeriodReview {...props} day="2025-07-01" coverage={annual(2025).coverage} />);
    expect(container).not.toHaveTextContent('Previous year');
  });
});
