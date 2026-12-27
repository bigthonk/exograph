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
  it('corroborates locally when exact citation revision, task, and independent check match', () => {
    const transfer = handoffCitation();
    const receipt = makeReceipt(transfer);
    const result = inspectReceipt(JSON.stringify(receipt), {
      transfer,
      readable: [VAULT, 'org'],
      expectedTask: TASK,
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

  it('keeps a valid reported action separate from a failing independent check and contradiction', () => {
    const transfer = handoffCitation();
    const receipt = makeReceipt(transfer, {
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
    const result = inspectReceipt(JSON.stringify(receipt), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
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
    expect(result.contradiction.state).toBe('present');
    if (result.contradiction.state === 'present') {
      expect(result.contradiction.derivedConflict).toMatch(/Contradicts self-report/);
      expect(result.contradiction.explicit).toMatchObject({
        observer: 'person:ops-lead',
        summary: 'Staging cluster remained on the new build with no rollback entry.',
      });
    }
  });

  it('distinguishes a negative independent check from missing check data', () => {
    const transfer = handoffCitation();
    const missingCheck = makeReceipt(transfer);
    delete missingCheck.independent_check;

    const missing = inspectReceipt(JSON.stringify(missingCheck), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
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
      });
      expect(result.status).toBe('evaluated');
      if (result.status !== 'evaluated') return;
      expect(result.verdict).toBe('self-attested');
      expect(result.independentCheck.state).toBe('self-attested');
    }

    const selfReviewed = makeReceipt(transfer, {
      provenance: {
        reviewed_by: SECOND_AGENT.actor,
        reviewed_at: '2026-12-03T11:00:00Z',
        source: 'self-export',
      },
    });
    const reviewedResult = inspectReceipt(JSON.stringify(selfReviewed), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
    });
    expect(reviewedResult.status).toBe('evaluated');
    if (reviewedResult.status !== 'evaluated') return;
    expect(reviewedResult.verdict).toBe('self-attested');
    expect(reviewedResult.provenance.selfReviewed).toBe(true);
  });

  it('flags mismatched line IDs, mismatched checksums, mismatched destinations, and mismatched tasks', () => {
    const transfer = handoffAction();

    const wrongLine = makeReceipt(transfer);
    wrongLine.citation.line_id = IDS.thursday;
    const rLine = inspectReceipt(JSON.stringify(wrongLine), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
    });
    expect(rLine.status).toBe('evaluated');
    if (rLine.status === 'evaluated') {
      expect(rLine.verdict).toBe('mismatch');
      expect(rLine.checks.sourceLine).toBe('mismatch');
    }

    const wrongChecksum = makeReceipt(transfer);
    wrongChecksum.citation.checksum = 'sha256:' + '0'.repeat(64);
    const rChecksum = inspectReceipt(JSON.stringify(wrongChecksum), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
    });
    expect(rChecksum.status).toBe('evaluated');
    if (rChecksum.status === 'evaluated') {
      expect(rChecksum.verdict).toBe('mismatch');
      expect(rChecksum.checks.sourceChecksum).toBe('mismatch');
    }

    const wrongDest = makeReceipt(transfer);
    if (wrongDest.citation.destination) wrongDest.citation.destination.line_id = IDS.rehearsed;
    const rDest = inspectReceipt(JSON.stringify(wrongDest), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
    });
    expect(rDest.status).toBe('evaluated');
    if (rDest.status === 'evaluated') {
      expect(rDest.verdict).toBe('mismatch');
      expect(rDest.checks.destination).toBe('mismatch');
    }

    const wrongTask = makeReceipt(transfer, { task: 'Announce Thursday launch' });
    const rTask = inspectReceipt(JSON.stringify(wrongTask), {
      transfer,
      readable: [VAULT],
      expectedTask: TASK,
    });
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
    const opaqueResult = inspectReceipt(JSON.stringify(receipt), {
      transfer: opaque,
      readable: [VAULT],
      expectedTask: TASK,
      expectedRevision: { sourceChecksum: receipt.citation.checksum },
    });
    expect(opaqueResult.status).toBe('evaluated');
    if (opaqueResult.status === 'evaluated') {
      expect(opaqueResult.verdict).toBe('unverified-missing-context');
      expect(opaqueResult.checks.receiverOpaque).toBe(true);
      expect(JSON.stringify(opaqueResult)).not.toContain('unconfirmed-reader');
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

    for (const candidate of [hiddenVaultCitation, hiddenRef, hiddenPath, traversalPath]) {
      const result = inspectReceipt(JSON.stringify(candidate), {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
      });
      expect(result.status).toBe('rejected');
      if (result.status === 'rejected') {
        expect(result.reason).toBe('hidden-reference');
        expect(result.message).not.toContain('team/secret');
        expect(result.message).not.toContain('private.md');
      }
    }

    // Viewer who cannot read the transfer's vault is rejected even on a matching receipt.
    const outOfScopeViewer = inspectReceipt(JSON.stringify(base), {
      transfer,
      readable: ['org'],
      expectedTask: TASK,
    });
    expect(outOfScopeViewer.status).toBe('rejected');
  });

  it('rejects arbitrary JSON and unknown fields without throwing', () => {
    const transfer = handoffCitation();
    const samples = [
      '{not json',
      '[]',
      JSON.stringify({ stage: 'Independently checked outcome', passed: true }),
      JSON.stringify({ ...makeReceipt(transfer), verified: true }),
      JSON.stringify({
        ...makeReceipt(transfer),
        provenance: { reviewed_by: 'person:alice', reviewed_at: '1', source: 'audit' },
      }),
    ];
    for (const sample of samples) {
      const result = inspectReceipt(sample, {
        transfer,
        readable: [VAULT],
        expectedTask: TASK,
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
      expectedRevision: { destinationChecksum: 'sha256:' + 'c'.repeat(64) },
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
      expectedRevision: { destinationChecksum: 'sha256:' + 'b'.repeat(64) },
    });
    expect(matched.status).toBe('evaluated');
    if (matched.status === 'evaluated') {
      expect(matched.verdict).toBe('corroborated');
      expect(matched.checks.destination).toBe('matched');
    }

    expect(LOG).toBe('work/log.md');
  });
});
