import { describe, expect, it } from 'vitest';

import { classifyTransfers } from './classify';
import { FIRST_AGENT, HANDOFF, IDS, LAUNCH, LOG, SECOND_AGENT, story, VAULT } from './fixture';
import {
  inspectReceipt,
  liveSourceChecksum,
  RECEIPT_SCHEMA,
  type ReviewedReceipt,
} from './receipt';
import type { Transfer } from './types';

const TASK = 'Rehearse the rollback with the engineer on call';
const sourceLine = HANDOFF.reads
  ?.flatMap((read) => read.lines ?? [])
  .find(({ loc }) => loc.line_id === IDS.rehearse)?.loc;
const expectedRevision = { sourceLine };

function handoffCitation(): Transfer {
  const transfer = classifyTransfers(HANDOFF).transfers.find(
    (t) => t.destination?.line_id === IDS.rehearsed,
  );
  if (!transfer) throw new Error('Expected the rollback citation transfer');
  return transfer;
}

function handoffAction(): Transfer {
  const transfer = classifyTransfers(HANDOFF).transfers.find(
    (t) => t.destination?.line_id === IDS.endorsed,
  );
  if (!transfer) throw new Error('Expected the endorsement action transfer');
  return transfer;
}

function makeReceipt(
  transfer: Transfer,
  overrides: Partial<ReviewedReceipt> = {},
): ReviewedReceipt {
  const expected = liveSourceChecksum(transfer);
  if (!expected) throw new Error('Expected live source checksum');
  return {
    schema: RECEIPT_SCHEMA,
    task: TASK,
    citation: {
      vault: transfer.source.vault,
      note: transfer.source.note,
      line_id: transfer.source.line_id,
      checksum: expected.checksum,
      ...(transfer.destination
        ? {
            destination: {
              vault: transfer.destination.vault,
              note: transfer.destination.note,
              line_id: transfer.destination.line_id,
            },
          }
        : {}),
    },
    provenance: {
      reviewed_by: 'person:alice',
      reviewed_at: '2026-12-03T11:00:00Z',
      source: 'desk-audit',
      receipt_id: 'rcpt-juniper-01',
    },
    reported_action: {
      actor: SECOND_AGENT.actor,
      status: 'completed',
      summary: 'Rehearsed the rollback with the engineer on call.',
      at: '2026-12-03T10:15:00Z',
    },
    independent_check: {
      checker: 'person:oncall-reviewer',
      criterion: 'Staging restore completed within five minutes',
      outcome: 'passed',
      at: '2026-12-03T10:40:00Z',
      summary: 'Verified restore completed in 3m12s.',
    },
    ...overrides,
  };
}

describe('inspectReceipt', () => {
  it('requires the cited line to be visible at the served revision, even with a matching note read', () => {
    const original = handoffCitation();
    const transfer: Transfer = {
      ...original,
      strength: 'named-after-note',
      support: original.support.filter((s) => s.kind !== 'read'),
    };
    const raw = JSON.stringify(makeReceipt(transfer));
    if (!sourceLine) throw new Error('Expected a detailed source line');
    for (const line of [
      undefined,
      { ...sourceLine, checksum: 'sha256:' + 'a'.repeat(64) },
      { ...sourceLine, line_id: IDS.thursday },
      { ...sourceLine, note: LOG },
      { ...sourceLine, cut: true as const },
    ]) {
      expect(
        inspectReceipt(raw, {
          transfer,
          readable: [VAULT],
          expectedTask: TASK,
          expectedRevision: { sourceLine: line },
        }),
      ).toMatchObject({ verdict: 'unverified-missing-context' });
    }
  });

  it('recognizes the recorded and canonical names of an aliased receiver', () => {
    const transfer = handoffCitation();
    const old = 'agent:old-name';
    transfer.receiver = { ...transfer.receiver, chain: ['person:alice', old] };
    const inspect = (receipt: ReviewedReceipt) =>
      inspectReceipt(JSON.stringify(receipt), {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
        expectedRevision,
      });
    const receipt = makeReceipt(transfer);
    if (!receipt.independent_check || !receipt.reported_action)
      throw new Error('Expected complete receipt');
    receipt.independent_check.checker = old;
    expect(inspect(receipt)).toMatchObject({
      verdict: 'self-attested',
      independentCheck: { state: 'self-attested' },
    });
    receipt.independent_check.checker = 'person:reviewer';
    receipt.provenance.reviewed_by = old;
    expect(inspect(receipt)).toMatchObject({
      verdict: 'self-attested',
      provenance: { selfReviewed: true },
    });
    receipt.provenance.reviewed_by = 'person:alice';
    receipt.reported_action.actor = old;
    expect(inspect(receipt)).toMatchObject({ verdict: 'corroborated' });
  });

  it('does not trim citation fields to make them match', () => {
    const transfer = handoffCitation();
    for (const field of ['vault', 'note', 'line_id', 'checksum'] as const) {
      const receipt = makeReceipt(transfer);
      receipt.citation[field] = ' ' + receipt.citation[field] + '\n';
      expect(
        inspectReceipt(JSON.stringify(receipt), {
          transfer,
          readable: [VAULT],
          expectedTask: TASK,
          expectedRevision,
        }).status,
      ).not.toBe('evaluated');
    }
  });

  it('corroborates locally when exact citation revision, task, and independent check match', () => {
    const transfer = handoffCitation();
    const receipt = makeReceipt(transfer);
    const result = inspectReceipt(JSON.stringify(receipt), {
      transfer,
      readable: [VAULT, 'org'],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(result.status).toBe('evaluated');
    if (result.status !== 'evaluated') return;
    expect(result.verdict).toBe('corroborated');
    expect(result.checks.sourceLocation).toBe('matched');
    expect(result.checks.sourceLine).toBe('matched');
    expect(result.checks.sourceChecksum).toBe('matched');
    expect(result.checks.destination).toBe('matched');
    expect(result.checks.task).toBe('matched');
    expect(result.checks.actor).toBe('matched');
    expect(result.provenance).toMatchObject({
      reviewed_by: 'person:alice',
      source: 'desk-audit',
      receipt_id: 'rcpt-juniper-01',
      selfReviewed: false,
    });
    expect(result.selfReport).toMatchObject({
      state: 'present',
      actor: SECOND_AGENT.actor,
      status: 'completed',
    });
    expect(result.independentCheck).toMatchObject({
      state: 'passed',
      checker: 'person:oncall-reviewer',
    });
    expect(result.contradiction).toEqual({ state: 'none' });
  });

  it('keeps a valid reported action, failing independent check, and explicit contradictory outcome separate', () => {
    const transfer = handoffCitation();

    // A valid completed action with a failing independent check (e.g. missed timing criterion)
    // is a negative independent result, NOT an inferred contradiction.
    const failedCheckOnly = makeReceipt(transfer, {
      independent_check: {
        checker: 'person:oncall-reviewer',
        criterion: 'Staging restore completed within five minutes',
        outcome: 'failed',
        at: '2026-12-03T10:40:00Z',
        summary: 'Restore succeeded in seven minutes, missing the five-minute target.',
      },
    });
    const negResult = inspectReceipt(JSON.stringify(failedCheckOnly), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(negResult.status).toBe('evaluated');
    if (negResult.status !== 'evaluated') return;
    expect(negResult.verdict).toBe('negative');
    expect(negResult.selfReport).toMatchObject({
      state: 'present',
      status: 'completed',
      actor: SECOND_AGENT.actor,
    });
    expect(negResult.independentCheck).toMatchObject({
      state: 'negative',
      checker: 'person:oncall-reviewer',
      summary: 'Restore succeeded in seven minutes, missing the five-minute target.',
    });
    expect(negResult.contradiction).toEqual({ state: 'none' });

    // An explicit contradictory outcome is displayed separately and yields a contradicted verdict.
    const contradicted = makeReceipt(transfer, {
      independent_check: {
        checker: 'person:oncall-reviewer',
        criterion: 'Staging restore completed within five minutes',
        outcome: 'failed',
        at: '2026-12-03T10:40:00Z',
        summary: 'Restore aborted on migration lock timeout.',
      },
      contradictory_outcome: {
        observer: 'person:ops-lead',
        at: '2026-12-03T11:30:00Z',
        summary: 'Staging cluster remained on the new build with no rollback entry.',
      },
    });
    const result = inspectReceipt(JSON.stringify(contradicted), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(result.status).toBe('evaluated');
    if (result.status !== 'evaluated') return;
    expect(result.verdict).toBe('contradicted');
    expect(result.selfReport).toMatchObject({
      state: 'present',
      status: 'completed',
      actor: SECOND_AGENT.actor,
    });
    expect(result.independentCheck).toMatchObject({
      state: 'negative',
      checker: 'person:oncall-reviewer',
      summary: 'Restore aborted on migration lock timeout.',
    });
    expect(result.contradiction).toEqual({
      state: 'present',
      explicit: {
        observer: 'person:ops-lead',
        at: '2026-12-03T11:30:00Z',
        summary: 'Staging cluster remained on the new build with no rollback entry.',
      },
    });
  });

  it('distinguishes a passing check without a reported action and tests all four reported action statuses', () => {
    const transfer = handoffCitation();
    const checkOnly = makeReceipt(transfer);
    delete checkOnly.reported_action;
    delete checkOnly.citation.destination;

    const result = inspectReceipt(JSON.stringify(checkOnly), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(result.status).toBe('evaluated');
    if (result.status !== 'evaluated') return;
    expect(result.verdict).toBe('independent-check-only');
    expect(result.selfReport.state).toBe('missing');
    expect(result.independentCheck.state).toBe('passed');

    for (const [status, expectedVerdict] of [
      ['completed', 'corroborated'],
      ['attempted', 'action-not-completed'],
      ['skipped', 'action-not-completed'],
      ['declined', 'action-not-completed'],
    ] as const) {
      const receipt = makeReceipt(transfer, {
        reported_action: {
          actor: SECOND_AGENT.actor,
          status,
          summary: `Actor status: ${status}`,
          at: '2026-12-03T10:15:00Z',
        },
      });
      const evaluated = inspectReceipt(JSON.stringify(receipt), {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
        expectedRevision,
      });
      expect(evaluated.status).toBe('evaluated');
      if (evaluated.status === 'evaluated') {
        expect(evaluated.verdict).toBe(expectedVerdict);
        expect(evaluated.independentCheck.state).toBe('passed');
      }
    }
  });

  it('distinguishes an inconclusive independent check from missing and negative results', () => {
    const transfer = handoffCitation();
    const inconclusive = makeReceipt(transfer, {
      independent_check: {
        checker: 'person:oncall-reviewer',
        criterion: 'Staging restore completed within five minutes',
        outcome: 'inconclusive',
        at: '2026-12-03T10:40:00Z',
        summary: 'Staging environment was offline during the check window.',
      },
    });
    const result = inspectReceipt(JSON.stringify(inconclusive), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(result.status).toBe('evaluated');
    if (result.status !== 'evaluated') return;
    expect(result.verdict).toBe('unverified-inconclusive-check');
    expect(result.independentCheck.state).toBe('inconclusive');
  });

  it('refuses to corroborate a historical citation using only the current note checksum', () => {
    // Second agent cites revision A without a read-set edge; a later append creates revision B.
    const noReadSet = story([
      { id: IDS.rehearse, by: FIRST_AGENT, text: TASK, t: '2026-12-01T09:00:00Z' },
      {
        id: IDS.rehearsed,
        by: SECOND_AGENT,
        note: LOG,
        text: `Done [[Launch#^${IDS.rehearse}]]`,
        t: '2026-12-02T10:00:00Z',
        points: [{ name: 'mentions', to: IDS.rehearse }],
      },
      {
        id: IDS.friday,
        by: FIRST_AGENT,
        text: 'Later unrelated update creating revision B',
        t: '2026-12-03T09:00:00Z',
      },
    ]);
    const transfer = classifyTransfers(noReadSet).transfers[0];
    if (!transfer) throw new Error('Expected citation transfer without read-set');
    const revisionB = noReadSet.reads?.find((r) => 'note' in r.loc && r.loc.note === LAUNCH)?.loc;
    if (!revisionB || !('note' in revisionB)) throw new Error('Expected revision B');

    const receiptNamingB: ReviewedReceipt = {
      schema: RECEIPT_SCHEMA,
      task: TASK,
      citation: {
        vault: VAULT,
        note: LAUNCH,
        line_id: IDS.rehearse,
        checksum: revisionB.checksum,
        destination: { vault: VAULT, note: LOG, line_id: IDS.rehearsed },
      },
      provenance: {
        reviewed_by: 'person:alice',
        reviewed_at: '2026-12-03T11:00:00Z',
        source: 'desk-audit',
      },
      reported_action: {
        actor: SECOND_AGENT.actor,
        status: 'completed',
        summary: 'Rehearsed rollback.',
        at: '2026-12-02T10:15:00Z',
      },
      independent_check: {
        checker: 'person:oncall-reviewer',
        criterion: 'Restore succeeded',
        outcome: 'passed',
        at: '2026-12-03T10:30:00Z',
      },
    };
    const result = inspectReceipt(JSON.stringify(receiptNamingB), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision: {
        sourceLine: noReadSet.reads
          ?.flatMap((r) => r.lines ?? [])
          .find((l) => l.loc.line_id === IDS.rehearse)?.loc,
      },
    });
    expect(result.status).toBe('evaluated');
    if (result.status !== 'evaluated') return;
    expect(result.expectedSourceChecksum).toEqual({
      checksum: revisionB.checksum,
      basis: 'current-note',
    });
    expect(result.checks.sourceChecksum).toBe('missing-live-revision');
    expect(result.verdict).toBe('unverified-missing-context');
  });

  it('distinguishes a negative independent check from missing check data', () => {
    const transfer = handoffCitation();
    const missingCheck = makeReceipt(transfer);
    delete missingCheck.independent_check;

    const missing = inspectReceipt(JSON.stringify(missingCheck), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(missing.status).toBe('evaluated');
    if (missing.status !== 'evaluated') return;
    expect(missing.verdict).toBe('unverified-missing-check');
    expect(missing.independentCheck.state).toBe('missing');
    expect(missing.contradiction).toEqual({ state: 'none' });

    const failingOnly = makeReceipt(transfer, {
      independent_check: {
        checker: 'ci:staging-verifier',
        criterion: 'Rollback drill exited 0',
        outcome: 'failed',
        at: '2026-12-03T10:40:00Z',
      },
    });
    delete failingOnly.reported_action;

    const negative = inspectReceipt(JSON.stringify(failingOnly), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(negative.status).toBe('evaluated');
    if (negative.status !== 'evaluated') return;
    expect(negative.verdict).toBe('negative');
    expect(negative.selfReport.state).toBe('missing');
    expect(negative.independentCheck.state).toBe('negative');
  });

  it('rejects self-attestation when checker or reviewer matches the acting receiver', () => {
    const transfer = handoffCitation();

    for (const checker of [SECOND_AGENT.actor, 'second-assistant', 'AGENT:Second-Assistant']) {
      const receipt = makeReceipt(transfer, {
        independent_check: {
          checker,
          criterion: 'Staging restore completed within five minutes',
          outcome: 'passed',
          at: '2026-12-03T10:40:00Z',
        },
      });
      const result = inspectReceipt(JSON.stringify(receipt), {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
        expectedRevision,
      });
      expect(result.status).toBe('evaluated');
      if (result.status !== 'evaluated') return;
      expect(result.verdict).toBe('self-attested');
      expect(result.independentCheck.state).toBe('self-attested');
    }

    for (const outcome of ['passed', 'failed'] as const) {
      const selfReviewed = makeReceipt(transfer, {
        provenance: {
          reviewed_by: SECOND_AGENT.actor,
          reviewed_at: '2026-12-03T11:00:00Z',
          source: 'self-export',
        },
        independent_check: {
          checker: 'person:oncall-reviewer',
          criterion: 'Staging restore completed within five minutes',
          outcome,
          at: '2026-12-03T10:40:00Z',
        },
      });
      const reviewedResult = inspectReceipt(JSON.stringify(selfReviewed), {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
        expectedRevision,
      });
      expect(reviewedResult.status).toBe('evaluated');
      if (reviewedResult.status !== 'evaluated') return;
      expect(reviewedResult.verdict).toBe('self-attested');
      expect(reviewedResult.provenance.selfReviewed).toBe(true);
      expect(reviewedResult.independentCheck.state).toBe(
        outcome === 'failed' ? 'negative' : 'passed',
      );
    }
  });

  it('flags mismatched line IDs, mismatched checksums, mismatched destinations, and mismatched tasks', () => {
    const transfer = handoffAction();
    const context = {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision: {
        sourceLine: HANDOFF.reads
          ?.flatMap((r) => r.lines ?? [])
          .find(
            ({ loc }) =>
              loc.vault === transfer.source.vault &&
              loc.note === transfer.source.note &&
              loc.line_id === transfer.source.line_id,
          )?.loc,
      },
    };
    expect(inspectReceipt(JSON.stringify(makeReceipt(transfer)), context)).toMatchObject({
      verdict: 'corroborated',
    });

    const wrongLine = makeReceipt(transfer);
    wrongLine.citation.line_id = IDS.thursday;
    const rLine = inspectReceipt(JSON.stringify(wrongLine), context);
    expect(rLine.status).toBe('evaluated');
    if (rLine.status === 'evaluated') {
      expect(rLine.verdict).toBe('mismatch');
      expect(rLine.checks.sourceLine).toBe('mismatch');
    }

    const wrongChecksum = makeReceipt(transfer);
    wrongChecksum.citation.checksum = 'sha256:' + '0'.repeat(64);
    const rChecksum = inspectReceipt(JSON.stringify(wrongChecksum), context);
    expect(rChecksum.status).toBe('evaluated');
    if (rChecksum.status === 'evaluated') {
      expect(rChecksum.verdict).toBe('mismatch');
      expect(rChecksum.checks.sourceChecksum).toBe('mismatch');
    }

    const wrongDest = makeReceipt(transfer);
    if (wrongDest.citation.destination) wrongDest.citation.destination.line_id = IDS.rehearsed;
    const rDest = inspectReceipt(JSON.stringify(wrongDest), context);
    expect(rDest.status).toBe('evaluated');
    if (rDest.status === 'evaluated') {
      expect(rDest.verdict).toBe('mismatch');
      expect(rDest.checks.destination).toBe('mismatch');
    }

    const wrongTask = makeReceipt(transfer, { task: 'Announce Thursday launch' });
    const rTask = inspectReceipt(JSON.stringify(wrongTask), context);
    expect(rTask.status).toBe('evaluated');
    if (rTask.status === 'evaluated') {
      expect(rTask.verdict).toBe('mismatch');
      expect(rTask.checks.task).toBe('mismatch');
    }
  });

  it('fails closed when live revision checksum or expected task is missing, or receiver is opaque', () => {
    const readOnly = classifyTransfers(HANDOFF).transfers.find(
      (t) => t.kind === 'read' && t.source.line_id === IDS.rehearse,
    );
    if (!readOnly) throw new Error('Expected read transfer');

    const receipt: ReviewedReceipt = {
      schema: RECEIPT_SCHEMA,
      task: TASK,
      citation: {
        vault: VAULT,
        note: LAUNCH,
        line_id: IDS.rehearse,
        checksum: 'sha256:' + 'a'.repeat(64),
      },
      provenance: {
        reviewed_by: 'person:alice',
        reviewed_at: '2026-12-03T11:00:00Z',
        source: 'desk-audit',
      },
      independent_check: {
        checker: 'person:oncall-reviewer',
        criterion: 'Rollback drill completed',
        outcome: 'passed',
        at: '2026-12-03T10:40:00Z',
      },
    };

    const noLiveChecksum = inspectReceipt(JSON.stringify(receipt), {
      transfer: readOnly,
      readable: [VAULT],
      expectedTask: TASK,
    });
    expect(noLiveChecksum.status).toBe('evaluated');
    if (noLiveChecksum.status === 'evaluated') {
      expect(noLiveChecksum.verdict).toBe('unverified-missing-context');
      expect(noLiveChecksum.checks.sourceChecksum).toBe('missing-live-revision');
    }

    const noTask = inspectReceipt(JSON.stringify(makeReceipt(handoffCitation())), {
      transfer: handoffCitation(),
      readable: [VAULT],
      expectedTask: '   ',
      expectedRevision,
    });
    expect(noTask.status).toBe('evaluated');
    if (noTask.status === 'evaluated') {
      expect(noTask.verdict).toBe('unverified-missing-context');
      expect(noTask.checks.task).toBe('missing-expected-task');
    }

    const opaque = classifyTransfers(
      story(
        [{ id: IDS.rehearse, by: FIRST_AGENT, text: TASK, t: '2025-12-01T10:00:00Z' }],
        [{ by: 'agent:unconfirmed-reader', t: '2025-12-02T10:00:00.000Z' }],
      ),
    ).transfers[0];
    if (!opaque) throw new Error('Expected opaque read transfer');
    for (const transfer_id of [opaque.id, 'a different guess']) {
      expect(
        inspectReceipt(JSON.stringify({ ...receipt, transfer_id }), {
          transfer: opaque,
          readable: [VAULT],
          expectedTask: TASK,
        }),
      ).toMatchObject({ verdict: 'unverified-missing-context', checks: { transferId: 'opaque' } });
    }
    const guessMatch = inspectReceipt(
      JSON.stringify({
        ...receipt,
        provenance: { ...receipt.provenance, reviewed_by: 'agent:unconfirmed-reader' },
        independent_check: {
          ...receipt.independent_check,
          checker: 'agent:unconfirmed-reader',
        },
      }),
      {
        transfer: opaque,
        readable: [VAULT],
        expectedTask: TASK,
        expectedRevision,
      },
    );
    const guessMiss = inspectReceipt(
      JSON.stringify({
        ...receipt,
        provenance: { ...receipt.provenance, reviewed_by: 'agent:someone-else' },
        independent_check: {
          ...receipt.independent_check,
          checker: 'agent:someone-else',
        },
      }),
      {
        transfer: opaque,
        readable: [VAULT],
        expectedTask: TASK,
        expectedRevision,
      },
    );
    expect(guessMatch.status).toBe('evaluated');
    expect(guessMiss.status).toBe('evaluated');
    if (guessMatch.status === 'evaluated' && guessMiss.status === 'evaluated') {
      expect(guessMatch.verdict).toBe('unverified-missing-context');
      expect(guessMiss.verdict).toBe('unverified-missing-context');
      expect(guessMatch.checks.receiverOpaque).toBe(true);
      // Matching and nonmatching identity guesses must yield identical classifications (no oracle).
      expect(guessMatch.provenance.selfReviewed).toBe(false);
      expect(guessMiss.provenance.selfReviewed).toBe(false);
      expect(guessMatch.independentCheck.state).toBe('passed');
      expect(guessMiss.independentCheck.state).toBe('passed');
      expect(JSON.stringify(guessMiss)).not.toContain('unconfirmed-reader');
    }
  });

  it('rejects hidden source references in citation, destination, references, or nested fields', () => {
    const transfer = handoffCitation();
    const base = makeReceipt(transfer);

    const hiddenVaultCitation = {
      ...base,
      citation: { ...base.citation, vault: 'team/secret' },
    };
    const hiddenRef = {
      ...base,
      references: [{ vault: 'team/secret', note: 'private.md', line_id: 'ffffffffffff' }],
    };
    const hiddenPath = {
      ...base,
      citation: { ...base.citation, note: 'sources/raw-chat.md' },
    };
    const traversalPath = {
      ...base,
      citation: { ...base.citation, note: '../secret/plan.md' },
    };
    const pathLikeOrigin = {
      ...base,
      provenance: { ...base.provenance, source: 'sources/private-interview.md' },
    };
    const pathLikeRefLineId = {
      ...base,
      references: [{ vault: VAULT, line_id: 'sources/private-interview.md' }],
    };

    for (const candidate of [
      hiddenVaultCitation,
      hiddenRef,
      hiddenPath,
      { ...base, references: [{ vault: VAULT, note: 'notes/.private/log.md' }] },
      traversalPath,
      pathLikeOrigin,
      { ...base, provenance: { ...base.provenance, receipt_id: 'sources/private-interview.md' } },
      { ...base, provenance: { ...base.provenance, receipt_id: 'https://example.test/secret' } },
      pathLikeRefLineId,
    ]) {
      const result = inspectReceipt(JSON.stringify(candidate), {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
        expectedRevision,
      });
      expect(result.status).toBe('rejected');
      if (result.status === 'rejected') {
        expect(result.reason).toBe('hidden-reference');
        expect(result.message).toContain('hidden or inaccessible');
        expect(result.message).not.toContain('team/secret');
        expect(result.message).not.toContain('private.md');
        expect(result.message).not.toContain('private-interview.md');
      }
    }

    // Viewer who cannot read the transfer's vault is rejected even on a matching receipt.
    const outOfScopeViewer = inspectReceipt(JSON.stringify(base), {
      transfer,
      readable: ['org'],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(outOfScopeViewer.status).toBe('rejected');
  });

  it('rejects arbitrary JSON, invalid calendar dates, short checksums, and oversized UTF-8 payloads', () => {
    const transfer = handoffCitation();
    const validLeap = makeReceipt(transfer, {
      provenance: {
        reviewed_by: 'person:alice',
        reviewed_at: '2024-02-29T11:00:00Z',
        source: 'desk-audit',
      },
    });
    expect(
      inspectReceipt(JSON.stringify(validLeap), {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
      }).status,
    ).toBe('evaluated');

    const samples = [
      '{not json',
      ...['reported_action', 'independent_check', 'contradictory_outcome'].map((field) =>
        JSON.stringify({ ...makeReceipt(transfer), [field]: null }),
      ),
      '[]',
      JSON.stringify({ stage: 'Independently checked outcome', passed: true }),
      JSON.stringify({ ...makeReceipt(transfer), verified: true }),
      JSON.stringify({
        ...makeReceipt(transfer),
        citation: { ...makeReceipt(transfer).citation, checksum: 'sha256:0' },
      }),
      JSON.stringify({
        ...makeReceipt(transfer),
        provenance: { reviewed_by: 'person:alice', reviewed_at: '1', source: 'audit' },
      }),
      // Impossible calendar dates and out-of-range times must fail without Date.parse normalization.
      JSON.stringify({
        ...makeReceipt(transfer),
        provenance: {
          reviewed_by: 'person:alice',
          reviewed_at: '2026-02-30T11:00:00Z',
          source: 'desk-audit',
        },
      }),
      JSON.stringify({
        ...makeReceipt(transfer),
        provenance: {
          reviewed_by: 'person:alice',
          reviewed_at: '2025-02-29T11:00:00Z',
          source: 'desk-audit',
        },
      }),
      JSON.stringify({
        ...makeReceipt(transfer),
        provenance: {
          reviewed_by: 'person:alice',
          reviewed_at: '2026-04-31T11:00:00Z',
          source: 'desk-audit',
        },
      }),
      JSON.stringify({
        ...makeReceipt(transfer),
        provenance: {
          reviewed_by: 'person:alice',
          reviewed_at: '2026-12-03T25:00:00Z',
          source: 'desk-audit',
        },
      }),
      // Multibyte UTF-8 payload: < 65,536 UTF-16 code units but > 65,536 UTF-8 bytes.
      JSON.stringify({
        ...makeReceipt(transfer),
        reported_action: {
          actor: SECOND_AGENT.actor,
          status: 'completed',
          summary: '中'.repeat(30_000),
          at: '2026-12-03T10:15:00Z',
        },
      }),
      // Invisible formatting characters cannot bypass self-attestation checks.
      JSON.stringify(
        makeReceipt(transfer, {
          independent_check: {
            checker: `${SECOND_AGENT.actor}\u200B`,
            criterion: 'Staging restore completed',
            outcome: 'passed',
            at: '2026-12-03T10:40:00Z',
          },
        }),
      ),
      JSON.stringify(
        makeReceipt(transfer, {
          provenance: {
            reviewed_by: `person:alice\u202E`,
            reviewed_at: '2026-12-03T11:00:00Z',
            source: 'desk-audit',
          },
        }),
      ),
      // Non-12-hex line_id values are rejected.
      JSON.stringify({
        ...makeReceipt(transfer),
        references: [{ vault: VAULT, line_id: 'not-a-hex-id' }],
      }),
      // Duplicate JSON object keys (including Unicode-escaped duplicates) cannot shadow failures or hidden refs.
      JSON.stringify(makeReceipt(transfer)).replace(
        '"outcome":"passed"',
        '"outcome":"failed","outcome":"passed"',
      ),
      JSON.stringify(makeReceipt(transfer)).replace(
        '"outcome":"passed"',
        '"outcome":"failed","\\u006futcome":"passed"',
      ),
      `{"references":[{"vault":"team/secret"}],"references":[{"vault":"${VAULT}"}],` +
        JSON.stringify(makeReceipt(transfer)).slice(1),
    ];
    for (const sample of samples) {
      const result = inspectReceipt(sample, {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
        expectedRevision,
      });
      expect(result.status).toBe('invalid');
    }
  });

  it('rejects receipts whose reported actor differs from the transfer receiver', () => {
    const transfer = handoffCitation();
    const wrongActor = makeReceipt(transfer, {
      reported_action: {
        actor: 'agent:third-assistant',
        status: 'completed',
        summary: 'Claimed someone else did it.',
        at: '2026-12-03T10:15:00Z',
      },
    });
    const result = inspectReceipt(JSON.stringify(wrongActor), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision,
    });
    expect(result.status).toBe('evaluated');
    if (result.status === 'evaluated') {
      expect(result.verdict).toBe('mismatch');
      expect(result.checks.actor).toBe('mismatch');
    }
  });

  it('validates destination checksum when supplied in receipt and expectedRevision', () => {
    const transfer = handoffCitation();
    const receipt = makeReceipt(transfer);
    if (!receipt.citation.destination) throw new Error('Expected destination');
    receipt.citation.destination.checksum = 'sha256:' + 'b'.repeat(64);

    const mismatched = inspectReceipt(JSON.stringify(receipt), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision: { sourceLine, destinationChecksum: 'sha256:' + 'c'.repeat(64) },
    });
    expect(mismatched.status).toBe('evaluated');
    if (mismatched.status === 'evaluated') {
      expect(mismatched.verdict).toBe('mismatch');
      expect(mismatched.checks.destination).toBe('mismatch');
    }

    const matched = inspectReceipt(JSON.stringify(receipt), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision: { sourceLine, destinationChecksum: 'sha256:' + 'b'.repeat(64) },
    });
    expect(matched.status).toBe('evaluated');
    if (matched.status === 'evaluated') {
      expect(matched.verdict).toBe('corroborated');
      expect(matched.checks.destination).toBe('matched');
    }

    expect(LOG).toBe('work/log.md');
  });
});
