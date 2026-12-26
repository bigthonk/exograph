import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';

import type { ReadArgs } from '../../api/generated';
import { ALICE, fakeApi, signedIn } from '../../compose/testing';
import { ThemeProvider } from '../../theme/theme';
import { loadImpact } from '../impact/report';
import { TransferRow } from '../impact/TransferRow';
import { classifyTransfers } from './classify';
import { FIRST_AGENT, HANDOFF, IDS, LAUNCH, LOG, SECOND_AGENT, story, VAULT } from './fixture';
import { TransferStages } from './TransferStages';

const source = {
  id: IDS.rehearse,
  by: FIRST_AGENT,
  text: 'Rehearse the rollback',
  t: '2025-12-01T10:00:00Z',
};
const citation = {
  id: IDS.rehearsed,
  by: SECOND_AGENT,
  note: LOG,
  t: '2025-12-02T10:00:00Z',
  text: `On the agenda [[Launch#^${source.id}]]`,
  points: [{ name: 'mentions', to: source.id }],
};

async function show(data: ReturnType<typeof story>) {
  const viewer = { ...ALICE, vaults: { read: [VAULT], write: [] } };
  const api = fakeApi((route, args) => {
    switch (route) {
      case 'activity':
        return { writes: data.writes, more: false };
      case 'trace':
        return { events: data.calls };
      case 'links':
        return { edges: data.links, more: false };
      case 'read':
        return data.reads?.find(({ loc }) => 'note' in loc && loc.note === (args as ReadArgs).note);
      default:
        throw new Error(route);
    }
  });
  api.session = () => Promise.resolve(viewer);
  const report = await loadImpact(api, viewer, new AbortController().signal);
  const [transfer] = report.transfers;
  if (!transfer) throw new Error('Expected a visible transfer');
  render(
    signedIn(
      <ThemeProvider>
        <ol>
          <TransferRow transfer={transfer} report={report} />
        </ol>
      </ThemeProvider>,
    ),
  );
  return userEvent.setup();
}

it('explains a citation without a map, delivery record or reported action', async () => {
  const user = await show(story([source, citation]));
  expect(screen.getByText(/Preview unavailable/)).toBeVisible();
  const button = screen.getByRole('button', { name: /Explain transfer/ });
  button.focus();
  await user.keyboard('{Enter}');
  expect(button).toHaveAccessibleName(/^Hide explanation/);
  const stages = screen.getByRole('region', { name: 'Transfer stages' });
  expect(stages).toHaveTextContent('Strongest evidence · Explicit citation');
  expect(stages).toHaveTextContent('second-assistant');
  expect(stages).toHaveTextContent('first-assistant');
  expect(stages).toHaveTextContent(source.id);
  expect(stages).toHaveTextContent('Delivery Unavailable');
  expect(stages).toHaveTextContent('Reported use Unavailable');
  expect(stages).toHaveTextContent('Independent check Unavailable');
  await user.keyboard(' ');
  expect(button).toHaveAttribute('aria-expanded', 'false');
  expect(stages).not.toBeInTheDocument();
});

it('keeps a trace-only receiver opaque in the whole row, including the preview', async () => {
  const user = await show(
    story([source], [{ by: 'agent:unconfirmed', t: '2025-12-02T10:00:00.000Z' }]),
  );
  await user.click(screen.getByRole('button', { name: /Show handoff/ }));
  const stages = screen.getByRole('region', { name: 'Transfer stages' });
  expect(stages).toHaveTextContent('Unknown receiver');
  expect(document.body).not.toHaveTextContent('unconfirmed');
  expect(stages).toHaveTextContent('Strongest evidence · Delivery');
  expect(stages).toHaveTextContent('Explicit citation Unavailable');
  expect(stages).toHaveTextContent('Reported use Unavailable');
  expect(stages).toHaveTextContent('Independent check Unavailable');
});

it('keeps note-level delivery and a linked edit separate from use', async () => {
  const user = await show(
    story([
      source,
      {
        ...citation,
        category: 'endorsed',
        served: [LAUNCH],
        points: [{ name: 'endorses', to: source.id }],
      },
    ]),
  );
  await user.click(screen.getByRole('button', { name: /Show handoff/ }));
  const stages = screen.getByRole('region', { name: 'Transfer stages' });
  expect(stages).toHaveTextContent('Strongest evidence · Explicit citation');
  expect(stages).toHaveTextContent('Only the note is confirmed');
  expect(stages).toHaveTextContent('endorses this line');
  expect(stages).toHaveTextContent('Reported use Unavailable');
  expect(stages).toHaveTextContent('Independent check Unavailable');
});

it('keeps the original day and its correction apart, even for a successful read of both', () => {
  const { transfers } = classifyTransfers(HANDOFF);
  const old = transfers.find((t) => t.source.line_id === IDS.thursday);
  if (!old) throw new Error('Expected the superseded launch day');
  render(<TransferStages transfer={old} />);
  const stages = screen.getByRole('region', { name: 'Transfer stages' });
  expect(stages).toHaveTextContent(IDS.thursday);
  expect(stages).not.toHaveTextContent(IDS.friday);
  expect(stages).toHaveTextContent('had already been replaced');
  expect(screen.getByText(/had already been replaced/).textContent).toMatch(/^The line/);
  expect(stages).toHaveTextContent('Strongest evidence · Delivery');
});

it('distinguishes the Juniper rehearsal report from an independently checked result', () => {
  const transfer = classifyTransfers(HANDOFF).transfers.find(
    (t) => t.destination?.line_id === IDS.rehearsed,
  );
  if (!transfer) throw new Error('Expected the rollback citation');
  const report = {
    transferId: transfer.id,
    reportedUse: 'I rehearsed the rollback with the on-call engineer.',
  };
  const criterion = 'The rehearsal restored the previous release';
  const view = render(
    <TransferStages transfer={transfer} followUp={{ ...report, transferId: 'other' }} />,
  );
  const stages = screen.getByRole('region', { name: 'Transfer stages' });
  expect(stages).toHaveTextContent('Strongest evidence · Explicit citation');
  expect(stages).not.toHaveTextContent(report.reportedUse);
  view.rerender(
    <TransferStages
      transfer={transfer}
      followUp={{ ...report, independentCheck: { criterion: '   ', passed: true } }}
    />,
  );
  expect(stages).toHaveTextContent('Strongest evidence · Reported use');
  expect(stages).toHaveTextContent(report.reportedUse);
  expect(stages).toHaveTextContent('Independent check Unavailable');
  for (const passed of [false, true]) {
    view.rerender(
      <TransferStages
        transfer={transfer}
        followUp={{ ...report, independentCheck: { criterion, passed } }}
      />,
    );
    expect(stages).toHaveTextContent('Strongest evidence · Independently checked outcome');
    expect(stages).toHaveTextContent(`${passed ? 'Passed' : 'Failed'} · ${criterion}`);
  }
});
