import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Route, Routes } from 'react-router';
import { expect, it } from 'vitest';

import type { LinksArgs, ReadArgs } from '../../api/generated';
import { SessionProvider } from '../../app/session';
import { useSession } from '../../app/session-context';
import { ALICE, fakeApi, signedIn } from '../../compose/testing';
import { publishMemoryChange } from '../../live/changes';
import { ThemeProvider } from '../../theme/theme';
import ActivityPage from '../ActivityPage';
import { loadImpact } from '../impact/report';
import { TransferRow } from '../impact/TransferRow';
import { classifyTransfers } from './classify';
import { FIRST_AGENT, HANDOFF, IDS, LAUNCH, LOG, SECOND_AGENT, story, VAULT } from './fixture';
import { liveSourceChecksum, RECEIPT_SCHEMA, type ReviewedReceipt } from './receipt';
import { ReceiptInspector } from './ReceiptInspector';
import { TransferStages } from './TransferStages';

const handoffRevision = {
  sourceLine: HANDOFF.reads
    ?.flatMap((r) => r.lines ?? [])
    .find((l) => l.loc.line_id === IDS.rehearse)?.loc,
};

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

function ReadyActivity() {
  return useSession().state.status === 'ready' ? <ActivityPage /> : null;
}

function renderKnowledgeReuse(data = story([source, { ...citation, served: [LAUNCH] }])) {
  let viewer = { ...ALICE, vaults: { read: [VAULT, 'org'], write: [] } };
  const api = fakeApi((route, args) => {
    switch (route) {
      case 'activity':
        return { writes: data.writes, more: false };
      case 'trace':
        return { events: data.calls };
      case 'links':
        return {
          more: false,
          edges: data.links?.filter(
            ({ from }) => 'note' in from && from.line_id === (args as LinksArgs).line_id,
          ),
        };
      case 'read':
        return data.reads?.find(({ loc }) => 'note' in loc && loc.note === (args as ReadArgs).note);
      default:
        throw new Error(route);
    }
  });
  api.session = () => Promise.resolve(viewer);
  render(
    signedIn(
      <ThemeProvider>
        <Routes>
          <Route
            path="/activity"
            element={
              <SessionProvider client={api}>
                <ReadyActivity />
              </SessionProvider>
            }
          />
        </Routes>
      </ThemeProvider>,
      { api, path: '/activity?view=reuse', session: viewer },
    ),
  );
  return {
    user: userEvent.setup(),
    api,
    setViewer: (next: typeof viewer) => {
      viewer = next;
    },
  };
}

function sourceChecksumOf(data: ReturnType<typeof story>): string {
  const found = data.reads?.find(({ loc }) => 'note' in loc && loc.note === LAUNCH);
  if (!found || !('note' in found.loc)) throw new Error('Expected source checksum');
  return found.loc.checksum;
}

function receiptFor(checksum: string, overrides: Partial<ReviewedReceipt> = {}): ReviewedReceipt {
  return {
    schema: RECEIPT_SCHEMA,
    task: source.text,
    citation: {
      vault: VAULT,
      note: LAUNCH,
      line_id: source.id,
      checksum,
      destination: { vault: VAULT, note: LOG, line_id: citation.id },
    },
    provenance: {
      reviewed_by: 'person:alice',
      reviewed_at: '2025-12-02T11:00:00Z',
      source: 'desk-audit',
      receipt_id: 'rcpt-01',
    },
    reported_action: {
      actor: SECOND_AGENT.actor,
      status: 'completed',
      summary: 'Rehearsed the rollback with the on-call engineer.',
      at: '2025-12-02T10:15:00Z',
    },
    independent_check: {
      checker: 'person:oncall-reviewer',
      criterion: 'Staging restore completed within five minutes',
      outcome: 'failed',
      at: '2025-12-02T10:40:00Z',
      summary: 'Staging restore failed on a migration lock.',
    },
    ...overrides,
  };
}

it('inspects a valid action with a failing independent check while leaving live stages and counts unchanged', async () => {
  const data = story(
    [source, { ...citation, served: [LAUNCH] }],
    [{ by: SECOND_AGENT.actor, t: '2025-12-02T09:00:00.000Z', names: [source.id] }],
  );
  const checksum = sourceChecksumOf(data);

  const { user, api } = renderKnowledgeReuse(data);
  await screen.findByRole('list', { name: 'Knowledge transfers' });

  const countsLine = () => screen.getByText(/Citations \d+/).textContent;
  const usedMetric = () =>
    screen.getByRole('article', { name: 'Used by another agent' }).textContent;
  const countsBefore = countsLine();
  const metricBefore = usedMetric();
  expect(countsBefore).toBe('Citations 1 · Linked actions 0 · Recorded reads 1');

  await user.selectOptions(screen.getByLabelText('Evidence type'), 'citation');
  await user.click(screen.getByRole('button', { name: /Show handoff/ }));
  const stages = screen.getByRole('region', { name: 'Transfer stages' });
  expect(stages).toHaveTextContent('Strongest evidence · Explicit citation');

  const callsBefore = api.calls.length;
  const assertLiveUnchanged = () => {
    const liveStages = screen.getByRole('region', { name: 'Transfer stages' });
    expect(liveStages).toHaveTextContent('Strongest evidence · Explicit citation');
    expect(liveStages).toHaveTextContent('Reported use Unavailable');
    expect(liveStages).toHaveTextContent('Independent check Unavailable');
    expect(countsLine()).toBe(countsBefore);
    expect(usedMetric()).toBe(metricBefore);
    expect(api.calls).toHaveLength(callsBefore);
  };

  await user.click(screen.getByRole('button', { name: /Inspect reviewed receipt/ }));
  const inspector = screen.getByRole('region', { name: 'Reviewed receipt inspection' });

  await user.type(within(inspector).getByLabelText('Expected task'), source.text);
  const jsonField = within(inspector).getByLabelText('Reviewed receipt JSON');
  await user.click(jsonField);
  await user.paste(JSON.stringify(receiptFor(checksum)));
  await user.click(within(inspector).getByRole('button', { name: 'Inspect receipt' }));

  const result = within(inspector).getByRole('region', { name: 'Receipt inspection result' });
  expect(result).toHaveTextContent('Negative result · Independent check failed');
  expect(result).toHaveTextContent('person:alice');
  expect(result).toHaveTextContent('desk-audit');
  expect(result).toHaveTextContent('Self-report (completed)');
  expect(result).toHaveTextContent('Negative result (Failed)');
  expect(result).toHaveTextContent('Staging restore failed on a migration lock.');
  expect(result).toHaveTextContent('Contradictory outcomeNone recorded');
  assertLiveUnchanged();

  // Even while a passing external receipt is displayed, live stages and counts stay unchanged.
  await user.click(within(inspector).getByRole('button', { name: 'Clear receipt' }));
  await user.type(within(inspector).getByLabelText('Expected task'), source.text);
  await user.click(jsonField);
  await user.paste(
    JSON.stringify(
      receiptFor(checksum, {
        independent_check: {
          checker: 'person:oncall-reviewer',
          criterion: 'Staging restore completed within five minutes',
          outcome: 'passed',
          at: '2025-12-02T10:40:00Z',
        },
      }),
    ),
  );
  await user.click(within(inspector).getByRole('button', { name: 'Inspect receipt' }));
  expect(
    within(inspector).getByRole('region', { name: 'Receipt inspection result' }),
  ).toHaveTextContent('Corroborated locally · External receipt (live stage unchanged)');
  assertLiveUnchanged();

  // Arbitrary JSON is rejected and leaves live stages untouched.
  await user.clear(jsonField);
  await user.click(jsonField);
  await user.paste('{"stage":"Independently checked outcome","passed":true}');
  await user.click(within(inspector).getByRole('button', { name: 'Inspect receipt' }));
  expect(inspector).toHaveTextContent('Not inspected · Invalid receipt JSON');
  assertLiveUnchanged();
});

it('rejects mismatched revisions, self-attestation, and hidden source references in the inspector', async () => {
  const transfer = classifyTransfers(HANDOFF).transfers.find(
    (t) => t.destination?.line_id === IDS.rehearsed,
  );
  if (!transfer) throw new Error('Expected rollback citation');
  const expected = liveSourceChecksum(transfer);
  if (!expected) throw new Error('Expected live checksum');
  const task = 'Rehearse the rollback with the engineer on call';

  const user = userEvent.setup();
  render(
    <ReceiptInspector
      transfer={transfer}
      readable={[VAULT]}
      expectedTask={task}
      expectedRevision={handoffRevision}
    />,
  );
  await user.click(screen.getByRole('button', { name: /Inspect reviewed receipt/ }));
  const inspector = screen.getByRole('region', { name: 'Reviewed receipt inspection' });
  const jsonField = within(inspector).getByLabelText('Reviewed receipt JSON');
  const inspectBtn = within(inspector).getByRole('button', { name: 'Inspect receipt' });

  // 1. Mismatched revision checksum.
  const stale = receiptFor('sha256:' + '0'.repeat(64), { task });
  await user.click(jsonField);
  await user.paste(JSON.stringify(stale));
  await user.click(inspectBtn);
  expect(inspector).toHaveTextContent(
    'Not corroborated · Receipt does not match this visible transfer',
  );
  expect(inspector).toHaveTextContent('Source revision mismatch');

  // 2. Self-attestation (receiver checking its own action).
  await user.clear(jsonField);
  await user.click(jsonField);
  await user.paste(
    JSON.stringify(
      receiptFor(expected.checksum, {
        task,
        independent_check: {
          checker: SECOND_AGENT.actor,
          criterion: 'Staging restore completed',
          outcome: 'passed',
          at: '2026-12-03T10:40:00Z',
        },
      }),
    ),
  );
  await user.click(inspectBtn);
  expect(inspector).toHaveTextContent('Unverified · Self-attestation cannot corroborate');
  expect(inspector).toHaveTextContent('Rejected as independent check (self-attestation)');

  // 3. Self-report only (missing independent check vs negative result).
  const selfOnly = receiptFor(expected.checksum, { task });
  delete selfOnly.independent_check;
  await user.clear(jsonField);
  await user.click(jsonField);
  await user.paste(JSON.stringify(selfOnly));
  await user.click(inspectBtn);
  expect(inspector).toHaveTextContent(
    'Unverified · Missing independent check (not a negative result)',
  );

  // 4. Hidden source reference is rejected without echoing hidden vault details.
  const hidden = receiptFor(expected.checksum, {
    task,
    references: [{ vault: 'team/secret', note: 'private.md', line_id: 'ffffffffffff' }],
  });
  await user.clear(jsonField);
  await user.click(jsonField);
  await user.paste(JSON.stringify(hidden));
  await user.click(inspectBtn);
  const alert = within(inspector).getByRole('alert');
  expect(alert).toHaveTextContent('Rejected · Hidden or inaccessible source reference');
  expect(alert).not.toHaveTextContent('team/secret');
  expect(alert).not.toHaveTextContent('private.md');
  expect(within(inspector).queryByRole('region', { name: 'Receipt inspection result' })).toBeNull();
});

it('clears a mounted inspector when the revision basis or only the viewer changes', async () => {
  const data = story([source, { ...citation, served: [LAUNCH] }]);
  const [transfer] = classifyTransfers(data).transfers;
  const sourceLine = data.reads
    ?.flatMap((r) => r.lines ?? [])
    .find((l) => l.loc.line_id === source.id)?.loc;
  if (!transfer || !sourceLine) throw new Error('Expected citation and line');
  const currentOnly = {
    ...transfer,
    support: transfer.support.filter((s) => s.kind !== 'read-set'),
  };
  const view = (row: typeof transfer, actor = 'person:alice') =>
    signedIn(<ReceiptInspector transfer={row} expectedRevision={{ sourceLine }} />, {
      session: {
        ...ALICE,
        caller: { ...ALICE.caller, actor, chain: [actor] },
        vaults: { read: [VAULT], write: [] },
      },
    });
  const { rerender } = render(view(transfer));
  const user = userEvent.setup();
  const openEmpty = async () => {
    await user.click(screen.getByRole('button', { name: /Inspect reviewed receipt/ }));
    expect(screen.getByLabelText('Expected task')).toHaveValue('');
    expect(screen.getByLabelText('Reviewed receipt JSON')).toHaveValue('');
    expect(screen.queryByRole('region', { name: 'Receipt inspection result' })).toBeNull();
  };
  const inspect = async () => {
    const receipt = receiptFor(sourceLine.checksum);
    if (receipt.independent_check) {
      receipt.independent_check.outcome = 'passed';
      delete receipt.independent_check.summary;
    }
    await user.type(screen.getByLabelText('Expected task'), source.text);
    await user.click(screen.getByLabelText('Reviewed receipt JSON'));
    await user.paste(JSON.stringify(receipt));
    await user.click(screen.getByRole('button', { name: 'Inspect receipt' }));
    return screen.getByRole('region', { name: 'Receipt inspection result' });
  };
  await openEmpty();
  expect(await inspect()).toHaveTextContent('Corroborated locally');
  rerender(view(currentOnly));
  await openEmpty();
  expect(await inspect()).toHaveTextContent('missing historical revision');
  rerender(view(transfer));
  await openEmpty();
  expect(await inspect()).toHaveTextContent('Corroborated locally');
  rerender(view(transfer, 'person:bob'));
  await openEmpty();
});

it('clears local receipt state on switched viewers and context changes', async () => {
  const data = story([source, { ...citation, served: [LAUNCH] }]);
  const checksum = sourceChecksumOf(data);

  // 1. Live viewer switch in Knowledge reuse clears and withdraws the inspected receipt.
  const { user, setViewer } = renderKnowledgeReuse(data);
  await user.click(await screen.findByRole('button', { name: /Show handoff/ }));
  await user.click(screen.getByRole('button', { name: /Inspect reviewed receipt/ }));
  const inspector = screen.getByRole('region', { name: 'Reviewed receipt inspection' });
  await user.type(within(inspector).getByLabelText('Expected task'), source.text);
  const jsonField = within(inspector).getByLabelText('Reviewed receipt JSON');
  await user.click(jsonField);
  await user.paste(JSON.stringify(receiptFor(checksum)));
  await user.click(within(inspector).getByRole('button', { name: 'Inspect receipt' }));
  expect(document.body).toHaveTextContent('Staging restore failed on a migration lock.');

  setViewer({
    ...ALICE,
    caller: { ...ALICE.caller, actor: 'person:bob', chain: ['person:bob'] },
    vaults: { read: ['org'], write: [] },
  });
  publishMemoryChange('look');
  await screen.findByRole('alert', {}, { timeout: 3000 });
  expect(document.body).not.toHaveTextContent('Staging restore failed on a migration lock.');
  expect(screen.queryByRole('region', { name: 'Reviewed receipt inspection' })).toBeNull();

  // 2. Switching transfer or readable scope on a mounted ReceiptInspector clears state immediately.
  const transfers = classifyTransfers(HANDOFF).transfers;
  const first = transfers.find((t) => t.destination?.line_id === IDS.rehearsed);
  const second = transfers.find((t) => t.destination?.line_id === IDS.endorsed);
  if (!first || !second) throw new Error('Expected two handoff transfers');
  const firstChecksum = liveSourceChecksum(first)?.checksum;
  if (!firstChecksum) throw new Error('Expected first checksum');

  const standalone = render(
    <ReceiptInspector
      transfer={first}
      readable={[VAULT, 'org']}
      expectedTask={source.text}
      expectedRevision={handoffRevision}
    />,
  );
  await user.click(standalone.getByRole('button', { name: /Inspect reviewed receipt/ }));
  const standaloneJson = standalone.getByLabelText('Reviewed receipt JSON');
  await user.click(standaloneJson);
  await user.paste(JSON.stringify(receiptFor(firstChecksum)));
  await user.click(standalone.getByRole('button', { name: 'Inspect receipt' }));
  expect(standalone.container).toHaveTextContent('Staging restore failed on a migration lock.');

  standalone.rerender(
    <ReceiptInspector
      transfer={second}
      readable={[VAULT, 'org']}
      expectedTask={source.text}
      expectedRevision={handoffRevision}
    />,
  );
  expect(standalone.container).not.toHaveTextContent('Staging restore failed on a migration lock.');
  expect(standalone.queryByRole('region', { name: 'Reviewed receipt inspection' })).toBeNull();

  // Unauthorized viewer or omitted standalone scope fails closed without exposing transfer metadata.
  standalone.rerender(
    <ReceiptInspector transfer={first} readable={['org']} expectedTask={source.text} />,
  );
  expect(within(standalone.container).getByRole('alert')).toHaveTextContent(
    'Receipt inspection unavailable: this transfer is outside your current readable vaults.',
  );
  expect(standalone.container).not.toHaveTextContent(LAUNCH);
  expect(standalone.container).not.toHaveTextContent(first.source.line_id);
  expect(standalone.container).not.toHaveTextContent('second-assistant');
  expect(standalone.queryByRole('button', { name: /Inspect reviewed receipt/ })).toBeNull();

  standalone.rerender(<ReceiptInspector transfer={first} expectedTask={source.text} />);
  expect(within(standalone.container).getByRole('alert')).toHaveTextContent(
    'Receipt inspection unavailable',
  );
  expect(standalone.container).not.toHaveTextContent(LAUNCH);

  // Same transfer ID transitioning from confirmed to opaque receiver clears prior evaluation.
  standalone.rerender(
    <ReceiptInspector
      transfer={first}
      readable={[VAULT, 'org']}
      expectedTask={source.text}
      expectedRevision={handoffRevision}
    />,
  );
  await user.click(standalone.getByRole('button', { name: /Inspect reviewed receipt/ }));
  const confirmedJson = standalone.getByLabelText('Reviewed receipt JSON');
  await user.click(confirmedJson);
  await user.paste(
    JSON.stringify(
      receiptFor(firstChecksum, {
        independent_check: {
          checker: 'person:oncall-reviewer',
          criterion: 'Staging restore completed within five minutes',
          outcome: 'passed',
          at: '2025-12-02T10:40:00Z',
        },
      }),
    ),
  );
  await user.click(standalone.getByRole('button', { name: 'Inspect receipt' }));
  expect(standalone.container).toHaveTextContent('Corroborated locally');

  const opaqueSameId = {
    ...first,
    receiver: { actor: first.receiver.actor, chain: first.receiver.chain },
  };
  standalone.rerender(
    <ReceiptInspector
      transfer={opaqueSameId}
      expectedRevision={handoffRevision}
      readable={[VAULT, 'org']}
      expectedTask={source.text}
    />,
  );
  expect(standalone.container).not.toHaveTextContent('Corroborated locally');
  expect(standalone.queryByRole('region', { name: 'Reviewed receipt inspection' })).toBeNull();
});
