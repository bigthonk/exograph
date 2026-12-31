// Decision review from Correction Impact (issue #1079):
// Exercises real portable service capture, GET /api/cases, GET /api/cases/reviews,
// POST /api/cases/review, independent review visibility, personal inspection
// separation, skip, idempotent retry, conflicting judgments, attributed amendment,
// stale candidate, revoked access, fresh client recovery, keyboard navigation,
// narrow screen layout and WCAG 2.2 AA accessibility.

import { execFileSync } from 'node:child_process';
import { closeSync, openSync, mkdirSync, renameSync, rmSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

import type { Locator } from '@playwright/test';

import { vaultDigest } from './support/disk.ts';
import {
  StdioAgent,
  answered,
  binary,
  call,
  identityTrust,
  issue,
  removeRoot,
  startUis,
  sync,
  tempRoot,
  type UiServer,
} from './support/exograph.ts';
import { expect, expectAccessible, newContext, open, test } from './support/test.ts';

function writePolicy(
  root: string,
  readers: string[],
  reviewers: string[],
  retentionSeconds = 604800,
) {
  const tmp = join(root, 'revision-cases.json.tmp');
  writeFileSync(
    tmp,
    JSON.stringify({
      project: 'fair',
      scope: 'org',
      retention_seconds: retentionSeconds,
      readers,
      reviewers,
    }),
  );
  renameSync(tmp, join(root, 'revision-cases.json'));
}

async function makeHallRoot(name: string): Promise<{
  root: string;
  vault: string;
  note: string;
  priorLineId: string;
  correctionLineId: string;
  eventId: string;
  correctionHandle: string;
  seatingHandle: string;
  ticketsHandle: string;
  lunchHandle: string;
  musicHandle: string;
  seatingLineId: string;
  seatingChecksum: string;
  ticketsLineId: string;
  planChecksum: string;
}> {
  const root = tempRoot(name);
  try {
    mkdirSync(join(root, 'vaults', 'org', 'sources'), { recursive: true });
    writeFileSync(
      join(root, 'exograph.toml'),
      [
        'schema = 2',
        'organisation = "fair"',
        '',
        '[people.alice]',
        'teams = ["ops"]',
        '',
        '[people.bob]',
        'teams = ["ops"]',
        '',
        '[agents.helper]',
        'owner = "team:ops"',
        '',
      ].join('\n'),
    );
    writeFileSync(
      join(root, 'vaults', 'org', 'sources', 'plan.md'),
      '---\ntitle: Plan\n---\n# Plan\n\nHall venue plan.\n',
    );
    writePolicy(
      root,
      ['person:alice', 'person:bob', 'person:bob > agent:helper'],
      ['person:alice', 'person:bob', 'person:bob > agent:helper'],
    );
    sync(root);

    const append = (args: object) => {
      const res = call(root, ['--as', 'person:alice'], 'note_append', args) as {
        checksum: string;
        written: Array<{ line_id: string }>;
      };
      return { checksum: res.checksum, lineId: res.written[0]?.line_id ?? '' };
    };

    const planRead = call(root, ['--as', 'person:alice'], 'read', {
      vault: 'org',
      note: 'sources/plan.md',
    }) as { loc: { checksum: string } };

    const cap = append({
      vault: 'org',
      note: 'capacity.md',
      title: 'Capacity',
      observations: [
        {
          category: 'fact',
          provenance: 'stated',
          text: 'The hall seats 80 people.',
          date: '2026-06-01',
          sources: [{ title: 'Plan' }],
        },
      ],
    });
    const seating = append({
      vault: 'org',
      note: 'seating.md',
      title: 'Seating',
      observations: [
        {
          category: 'decision',
          provenance: 'stated',
          text: 'Set out 80 chairs for [[Capacity]].',
          date: '2026-06-01',
          sources: [{ title: 'Plan' }],
        },
      ],
    });
    const tickets = append({
      vault: 'org',
      note: 'tickets.md',
      title: 'Tickets',
      observations: [
        {
          category: 'decision',
          provenance: 'stated',
          text: 'Sell 80 tickets based on [[Seating]].',
          date: '2026-06-01',
          sources: [{ title: 'Plan' }],
        },
      ],
    });

    // Lunch reads Capacity in the same MCP session so `served` evidence is captured.
    const lunchAgent = await StdioAgent.launch(binary(), [
      'serve',
      '--root',
      root,
      '--as',
      'person:alice',
    ]);
    try {
      const readAns = await lunchAgent.call('read', { vault: 'org', note: 'capacity.md' });
      expect(answered(readAns)).toBe(true);
      const lunchAns = await lunchAgent.call('note_append', {
        vault: 'org',
        note: 'lunch.md',
        title: 'Lunch',
        observations: [
          {
            category: 'decision',
            provenance: 'stated',
            text: 'Serve lentil soup.',
            date: '2026-06-01',
            sources: [{ title: 'Plan' }],
          },
        ],
      });
      expect(answered(lunchAns)).toBe(true);
    } finally {
      await lunchAgent.stop();
    }

    append({
      vault: 'org',
      note: 'music.md',
      title: 'Music',
      observations: [
        {
          category: 'decision',
          provenance: 'stated',
          text: 'Book a string quartet.',
          date: '2026-06-01',
          sources: [{ title: 'Plan' }],
        },
      ],
    });

    const corr = append({
      vault: 'org',
      note: 'capacity.md',
      expected_checksum: cap.checksum,
      observations: [
        {
          category: 'supersedes',
          provenance: 'stated',
          text: `The hall seats 40 people. Replaces [[Capacity#^${cap.lineId}]]`,
          date: '2026-06-04',
          sources: [{ title: 'Plan' }],
        },
      ],
    });

    sync(root);

    // Inspect captured case metadata using a short-lived server call in the test fixture setup.
    const [probe] = await startUis(root, ['person:alice']);
    if (!probe) throw new Error('probe server failed');
    let eventId = '';
    let correctionHandle = '';
    let seatingHandle = '';
    let ticketsHandle = '';
    let lunchHandle = '';
    let musicHandle = '';
    try {
      const list = await probe.get('cases');
      expect(list.status).toBe(200);
      const cases = (list.body as { cases: Array<{ event: string }> }).cases;
      eventId = cases[0]?.event ?? '';
      expect(eventId).toMatch(/^[0-9a-f]{64}$/);
      const detail = await probe.get('cases', { event: eventId });
      expect(detail.status).toBe(200);
      const detailBody = detail.body as {
        correction: { revision: { handle: string } };
        items: Array<{ candidate: { revision: { note: string; handle: string } } }>;
      };
      correctionHandle = detailBody.correction.revision.handle;
      const items = detailBody.items;
      seatingHandle =
        items.find((i) => i.candidate.revision.note === 'seating.md')?.candidate.revision.handle ??
        '';
      ticketsHandle =
        items.find((i) => i.candidate.revision.note === 'tickets.md')?.candidate.revision.handle ??
        '';
      lunchHandle =
        items.find((i) => i.candidate.revision.note === 'lunch.md')?.candidate.revision.handle ??
        '';
      musicHandle =
        items.find((i) => i.candidate.revision.note === 'music.md')?.candidate.revision.handle ??
        '';
    } finally {
      await probe.stop();
    }

    return {
      root,
      vault: 'org',
      note: 'capacity.md',
      priorLineId: cap.lineId,
      correctionLineId: corr.lineId,
      eventId,
      correctionHandle,
      seatingHandle,
      ticketsHandle,
      lunchHandle,
      musicHandle,
      seatingLineId: seating.lineId,
      seatingChecksum: seating.checksum,
      ticketsLineId: tickets.lineId,
      planChecksum: planRead.loc.checksum,
    };
  } catch (error) {
    removeRoot(root);
    throw error;
  }
}

const hall = test.extend<{
  desk: Awaited<ReturnType<typeof makeHallRoot>> & { alice: UiServer; bob: UiServer };
}>({
  // eslint-disable-next-line no-empty-pattern -- Playwright requires the object pattern.
  desk: async ({}, use, testInfo) => {
    const seeded = await makeHallRoot(`hall${String(testInfo.workerIndex)}`);
    let servers: UiServer[] = [];
    try {
      servers = await startUis(seeded.root, ['person:alice', 'person:bob']);
      const [alice, bob] = servers;
      if (!alice || !bob) throw new Error('expected alice and bob servers');
      await use({ ...seeded, alice, bob });
    } finally {
      await Promise.all(servers.map((s) => s.stop()));
      removeRoot(seeded.root);
    }
  },
});

async function expectNoHorizontalOverflow(page: import('@playwright/test').Page) {
  const { scrollWidth, clientWidth } = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  expect(scrollWidth, 'no horizontal overflow').toBeLessThanOrEqual(clientWidth + 1);
}

test.describe('Decision review from Correction Impact', () => {
  hall(
    'judges a decision in the corrected note and amends it after an unrelated append',
    async ({ page, desk }) => {
      const append = (checksum: string, category: string, text: string) => {
        const result = call(desk.root, ['--as', 'person:alice'], 'note_append', {
          vault: 'org',
          note: 'seating.md',
          expected_checksum: checksum,
          observations: [
            {
              category,
              text,
              provenance: 'stated',
              date: '2026-06-05',
              sources: [{ title: 'Plan' }],
            },
          ],
        }) as { checksum: string; written: Array<{ line_id: string }> };
        expect(result.checksum).toBeTruthy();
        return result;
      };
      const fact = append(desk.seatingChecksum, 'fact', 'There are 80 chairs.');
      const correction = append(
        fact.checksum,
        'supersedes',
        `There are 40 chairs. Replaces [[Seating#^${fact.written[0]?.line_id}]]`,
      );
      const list = await desk.alice.get('cases');
      const event = (list.body as { cases: Array<{ event: string }> }).cases.find(
        (c) => c.event !== desk.eventId,
      )?.event;
      expect(event).toBeTruthy();
      await open(page, desk.alice, `/review?event=${event}`);
      const panel = page.getByRole('region', { name: 'What needs review?' });
      const card = panel.locator('[data-case-candidate]').filter({ hasText: 'Set out 80 chairs' });
      await expect(card).toContainText(`#^${desk.seatingLineId}`);
      const judge = async (action: RegExp, verdict: string) => {
        await card.getByRole('button', { name: action }).click();
        await card.getByRole('radio', { name: verdict }).check();
        await card.getByRole('radio', { name: /Correction line/ }).check();
        await card.getByRole('button', { name: 'Review and confirm' }).click();
        await card.getByRole('button', { name: 'Confirm and save judgment' }).click();
        await expect(card).toContainText(`Verdict: ${verdict}`);
      };
      await judge(/^Record judgment:/, 'Revise');
      append(correction.checksum, 'fact', 'The chairs are blue.');
      await panel.getByRole('button', { name: 'Refresh case' }).click();
      await judge(/^Amend judgment:/, 'Uncertain');
      await expect(card).toContainText('Amended (2 versions)');
    },
  );

  hall(
    'records, retries, amends, isolates independent reviews, handles stale candidates and revoked access, and recovers on a fresh client',
    async ({ page, browser, desk }) => {
      const impactUrl = `/review?vault=${desk.vault}&note=${desk.note}&line=${desk.priorLineId}&correction=${desk.correctionLineId}`;
      const digestBefore = vaultDigest(desk.root);

      // 1. Bob submits an independent Retain verdict on seating.md before Alice opens the case.
      //    In hosted mode (credentialed trust), Bob also submits Uncertain on lunch.md (eligible
      //    for independent verification by Alice) and a shared team agent acting for Bob submits
      //    Uncertain on music.md (agent-reported, ineligible for verification by Alice because
      //    agent:helper may act for Alice via team:ops).
      const bobSubmit = await desk.bob.api('cases/review', {
        event: desk.eventId,
        candidate: desk.seatingHandle,
        verdict: 'retain',
        evidence: {
          project: 'fair',
          vault: 'org',
          note: 'sources/plan.md',
          checksum: desk.planChecksum,
        },
        request_id: 'b'.repeat(32),
      });
      expect(bobSubmit.status).toBe(200);

      let bobLunchReviewId: string | undefined;
      let helperMusicReviewId: string | undefined;
      if (identityTrust() === 'credential') {
        const bobLunch = await desk.bob.api('cases/review', {
          event: desk.eventId,
          candidate: desk.lunchHandle,
          verdict: 'uncertain',
          evidence: desk.correctionHandle,
          request_id: 'c'.repeat(32),
        });
        expect(bobLunch.status).toBe(200);
        bobLunchReviewId = (bobLunch.body as { id: string }).id;

        const helperToken = issue(desk.root, 'agent:helper', 'person:bob');
        const helperMusic = await page.request.post(`${desk.bob.origin}/api/cases/review`, {
          headers: {
            authorization: `Bearer ${helperToken}`,
            'content-type': 'application/json',
          },
          data: {
            event: desk.eventId,
            candidate: desk.musicHandle,
            verdict: 'uncertain',
            evidence: desk.correctionHandle,
            request_id: 'd'.repeat(32),
          },
        });
        expect(helperMusic.status()).toBe(200);
        const helperBody = (await helperMusic.json()) as { id: string; provenance: string };
        expect(helperBody.provenance).toBe('agent_reported');
        helperMusicReviewId = helperBody.id;
      }

      // 2. Alice opens Correction Impact on desktop: viewing, inspecting, and skipping NEVER submit verdicts.
      await page.setViewportSize({ width: 1440, height: 900 });
      await open(page, desk.alice, impactUrl);
      const panel = page.getByRole('region', { name: 'What needs review?' });
      await expect(panel).toContainText('The hall seats 80 people.');
      await expect(panel).toContainText('The hall seats 40 people.');
      await expect(panel).toContainText('Set out 80 chairs');
      await expect(panel).toContainText('Sell 80 tickets');
      await expect(panel).toContainText('Serve lentil soup');
      await expect(panel).toContainText('Book a string quartet');
      expect(await page.evaluate(() => document.documentElement.scrollHeight - innerHeight)).toBe(
        0,
      );

      // Independent review: Bob's Retain verdict on seating.md MUST stay hidden before Alice submits!
      const seatsCard: Locator = panel.locator(`[data-case-candidate="${desk.seatingHandle}"]`);
      await expect(seatsCard).toContainText("Independent review: other reviewers' judgments");
      await expect(seatsCard).not.toContainText('person:bob');
      await expect(seatsCard).not.toContainText('Conflicting judgments');

      // Accessibility scan on desktop before interacting.
      await expectAccessible(page, 'Correction Impact decision review (desktop)');

      // Mark tickets inspected (personal browser progress) and skip music: ZERO verdicts submitted!
      const ticketsCard = panel.locator(`[data-case-candidate="${desk.ticketsHandle}"]`);
      await ticketsCard.getByRole('button', { name: /^Mark inspected:/ }).click();
      await expect(ticketsCard).toContainText('Inspected');
      await expect(ticketsCard).toContainText('Unreviewed');

      const musicCard = panel.locator(`[data-case-candidate="${desk.musicHandle}"]`);
      // Agent-reported verdicts from other chains also remain hidden until Alice submits.
      await expect(musicCard).not.toContainText('agent:helper');
      await musicCard.getByRole('button', { name: /^Skip:/ }).click();
      await expect(musicCard).toContainText('Skipped');
      await expect(musicCard).toContainText('Unreviewed');

      // Confirm on server that Alice has submitted ZERO verdicts and vault files are untouched.
      const beforeReviews = await desk.alice.get('cases/reviews', { event: desk.eventId });
      expect(beforeReviews.status).toBe(200);
      expect(
        (beforeReviews.body as { reviews: Array<{ reviewer: string }> }).reviews.filter(
          (r) => r.reviewer === 'person:alice',
        ),
      ).toHaveLength(0);
      expect(vaultDigest(desk.root)).toEqual(digestBefore);

      // 3. Alice records Revise on seating.md with explicit confirmation -> Bob's conflict reveals!
      await seatsCard.getByRole('button', { name: /^Record judgment:/ }).click();
      await seatsCard.getByRole('radio', { name: 'Revise' }).check();
      await seatsCard.getByRole('radio', { name: /Correction line/ }).check();
      await seatsCard.getByRole('button', { name: 'Review and confirm' }).click();
      await expect(seatsCard).toContainText('Confirm judgment before saving');
      await seatsCard.getByRole('button', { name: 'Confirm and save judgment' }).click();

      await expect(seatsCard).toContainText('Verdict: Revise');
      await expect(seatsCard).toContainText('Conflicting judgments');
      await expect(seatsCard).toContainText('person:bob');
      await expect(seatsCard).toContainText('Judgment history (2)');

      // 4. Lost-acknowledgment idempotent retry: forward the first POST to the real Rust service
      //    so it commits, withhold its 200 response with a synthetic 503, then retry with the
      //    identical request_id and verify the service returns the original review ID with no duplicate.
      const lunchCard = panel.locator(`[data-case-candidate="${desk.lunchHandle}"]`);
      const seenRequestIds: string[] = [];
      let committedReviewId: string | undefined;
      let retryReviewId: string | undefined;
      let dropFirstAck = true;
      await page.route('**/api/cases/review', async (route) => {
        const post = route.request().postDataJSON() as { request_id?: string };
        if (post.request_id) seenRequestIds.push(post.request_id);
        const upstream = await route.fetch();
        const bodyText = await upstream.text();
        if (dropFirstAck) {
          dropFirstAck = false;
          expect(upstream.status()).toBe(200);
          committedReviewId = (JSON.parse(bodyText) as { id: string }).id;
          await route.fulfill({
            status: 503,
            contentType: 'application/json',
            headers: { 'Retry-After': '1' },
            body: JSON.stringify({
              error: { code: 'case_unavailable', message: 'temporary lock busy' },
            }),
          });
          return;
        }
        expect(upstream.status()).toBe(200);
        retryReviewId = (JSON.parse(bodyText) as { id: string }).id;
        await route.fulfill({ response: upstream, body: bodyText });
      });
      try {
        await lunchCard.getByRole('button', { name: /^Record judgment:/ }).click();
        await lunchCard.getByRole('radio', { name: 'Retain' }).check();
        await lunchCard.getByRole('radio', { name: /Another pre-change note in org/ }).check();
        await lunchCard.getByLabel('Note path in org').fill('sources/plan.md');
        await lunchCard.getByRole('button', { name: 'Look up revision' }).click();
        await expect(lunchCard.getByLabel(/Note checksum/)).toHaveValue(desk.planChecksum);
        await lunchCard.getByRole('button', { name: 'Review and confirm' }).click();
        await lunchCard.getByRole('button', { name: 'Confirm and save judgment' }).click();

        await expect(lunchCard.getByRole('alert')).toContainText('temporary lock busy');
        await lunchCard.getByRole('button', { name: 'Retry submission' }).click();
        await expect(lunchCard).toContainText('Verdict: Retain');
        expect(seenRequestIds).toHaveLength(2);
        expect(seenRequestIds[1]).toBe(seenRequestIds[0]);
        expect(committedReviewId).toBeDefined();
        expect(retryReviewId).toBe(committedReviewId);

        // Confirm on server that retrying an already-committed request created exactly one record.
        const afterRetry = await desk.alice.get('cases/reviews', { event: desk.eventId });
        expect(afterRetry.status).toBe(200);
        const aliceLunchReviews = (
          afterRetry.body as {
            reviews: Array<{ id: string; candidate: string; reviewer: string }>;
          }
        ).reviews.filter((r) => r.candidate === desk.lunchHandle && r.reviewer === 'person:alice');
        expect(aliceLunchReviews).toHaveLength(1);
        expect(aliceLunchReviews[0]?.id).toBe(committedReviewId);
      } finally {
        await page.unroute('**/api/cases/review');
      }

      // Amend Lunch from Retain to Uncertain. In hosted mode, explicitly verify Bob's matching
      // credentialed Uncertain judgment so the real Rust service records `independently_verified`.
      await lunchCard.getByRole('button', { name: /^Amend judgment:/ }).click();
      await lunchCard.getByRole('radio', { name: 'Uncertain' }).check();
      await lunchCard.getByRole('radio', { name: /Correction line/ }).check();
      if (bobLunchReviewId) {
        await lunchCard
          .getByLabel('Optional independent verification')
          .selectOption(bobLunchReviewId);
      }
      await lunchCard.getByRole('button', { name: 'Review and confirm' }).click();
      await lunchCard.getByRole('button', { name: 'Confirm and save judgment' }).click();
      await expect(lunchCard).toContainText('Verdict: Uncertain');
      await expect(lunchCard).toContainText('Amended (2 versions)');
      if (bobLunchReviewId) {
        await expect(lunchCard).toContainText('Independently verified');
        await expect(lunchCard).toContainText('Judgment history (3)');
      } else {
        await expect(lunchCard).toContainText('Judgment history (2)');
      }

      // No graph notes were modified by any review judgment!
      expect(vaultDigest(desk.root)).toEqual(digestBefore);

      // 5. Interrupted review (reload) preserves assigned presentation order and skip state.
      const orderBeforeReload = await panel
        .locator('[data-case-candidate]')
        .evaluateAll((els) => els.map((el) => el.getAttribute('data-case-candidate')));
      await page.reload();
      await expect(panel).toContainText('Verdict: Revise');
      const orderAfterReload = await panel
        .locator('[data-case-candidate]')
        .evaluateAll((els) => els.map((el) => el.getAttribute('data-case-candidate')));
      expect(orderAfterReload).toEqual(orderBeforeReload);
      await expect(panel.locator(`[data-case-candidate="${desk.musicHandle}"]`)).toContainText(
        'Skipped',
      );

      // 6. Narrow screen (360x740) + keyboard-only entry, Escape cancel, focus restoration,
      //    confirmation and accessibility scan WITH the judgment form open!
      await page.setViewportSize({ width: 360, height: 740 });
      await expectNoHorizontalOverflow(page);
      await expectAccessible(page, 'Correction Impact decision review (360px mobile)');

      // Keyboard-only flow on music.md at 360px: open -> Escape restores focus -> reopen ->
      // select Uncertain + Correction line -> confirm -> verify 360px open form has no overflow
      // and passes axe-core -> submit via keyboard!
      const musicCardNarrow = panel.locator(`[data-case-candidate="${desk.musicHandle}"]`);
      const musicRecordBtn = musicCardNarrow.getByRole('button', { name: /^Record judgment:/ });
      await musicRecordBtn.scrollIntoViewIfNeeded();
      await musicRecordBtn.focus();
      await page.keyboard.press('Enter');
      await expect(musicCardNarrow.getByRole('radio', { name: 'Revise' })).toBeFocused();
      await expect(
        musicCardNarrow.getByRole('button', { name: /^Close judgment form:/ }),
      ).toBeVisible();
      await expectNoHorizontalOverflow(page);
      await expectAccessible(page, 'Correction Impact judgment form open (360px mobile)');
      await page.keyboard.press('Escape');
      await expect(musicRecordBtn).toBeFocused();

      // Reopen via keyboard, pick Uncertain + Correction line, review & confirm, save!
      await page.keyboard.press('Enter');
      await page.keyboard.press('ArrowRight');
      await page.keyboard.press('ArrowRight');
      await expect(musicCardNarrow.getByRole('radio', { name: 'Uncertain' })).toBeChecked();
      await musicCardNarrow.getByRole('radio', { name: /Correction line/ }).focus();
      await page.keyboard.press('Space');
      await musicCardNarrow.getByRole('button', { name: 'Review and confirm' }).focus();
      await page.keyboard.press('Enter');
      await expect(
        musicCardNarrow.getByRole('button', { name: 'Confirm and save judgment' }),
      ).toBeFocused();
      await expectNoHorizontalOverflow(page);
      await page.keyboard.press('Enter');
      await expect(musicCardNarrow).toContainText('Verdict: Uncertain');

      await page.setViewportSize({ width: 1440, height: 900 });

      // 6b. In hosted mode, verify that the real Rust service rejects verification against a
      //     shared team agent authorized to act for Alice with 409 review_conflict and the UI
      //     explains delegation eligibility accurately.
      if (helperMusicReviewId) {
        await expect(musicCard).toContainText('person:bob > agent:helper');
        await musicCard.getByRole('button', { name: /^Amend judgment:/ }).click();
        await musicCard.getByRole('radio', { name: 'Uncertain' }).check();
        await musicCard.getByRole('radio', { name: /Correction line/ }).check();
        await expect(musicCard).toContainText(
          'Verification eligibility (including agent delegation rules) is enforced by the server on submission.',
        );
        await musicCard
          .getByLabel('Optional independent verification')
          .selectOption(helperMusicReviewId);
        await musicCard.getByRole('button', { name: 'Review and confirm' }).click();
        await musicCard.getByRole('button', { name: 'Confirm and save judgment' }).click();
        await expect(musicCard.getByRole('alert')).toContainText('Conflict (409)');
        await expect(musicCard.getByRole('alert')).toContainText(
          'not eligible for independent verification',
        );
        await musicCard.getByRole('button', { name: /^Close judgment form:/ }).click();
      }

      // 7. Superseding the decision from another note leaves tickets.md unchanged.
      call(desk.root, ['--as', 'person:alice'], 'note_append', {
        vault: 'org',
        note: 'seating.md',
        expected_checksum: desk.seatingChecksum,
        observations: [
          {
            category: 'supersedes',
            provenance: 'stated',
            text: `Sell 40 tickets. Replaces [[Tickets#^${desk.ticketsLineId}]]`,
            date: '2026-06-05',
            sources: [{ title: 'Plan' }],
          },
        ],
      });
      const refused = await desk.alice.api('cases/review', {
        event: desk.eventId,
        candidate: desk.ticketsHandle,
        verdict: 'revise',
        evidence: desk.correctionHandle,
        request_id: '7'.repeat(32),
      });
      expect(refused.status).toBe(409);
      await panel.getByRole('button', { name: 'Refresh case' }).click();
      await expect(ticketsCard).toContainText('Stale candidate');
      await expect(ticketsCard).not.toContainText('Sell 40 tickets');
      await expect(ticketsCard.getByRole('button', { name: /^Record judgment:/ })).toBeDisabled();
      await expect(panel).toContainText('3 judged · 0 unreviewed · 1 unavailable');

      // 8. Full hall-before-v1 browser recovery: stop the running UI servers, delete and rebuild
      //    the index after the later ticket supersession, restart a fresh server, and recover the exact
      //    pre-change candidates and explicit verdicts in a fresh authorized browser context with
      //    0 personal browser inspection progress.
      await Promise.all([desk.alice.stop(), desk.bob.stop()]);
      rmSync(join(desk.root, 'index'), { recursive: true, force: true });
      sync(desk.root);

      const restarted = await startUis(desk.root, ['person:alice']);
      const restartedAlice = restarted[0];
      if (!restartedAlice) throw new Error('expected restarted alice server');
      const freshCtx = await newContext(browser, { viewport: { width: 1440, height: 900 } });
      try {
        const freshPage = await freshCtx.newPage();
        await open(freshPage, restartedAlice, '/review');
        // The ticket supersession creates a second case; open the original capacity.md case.
        await freshPage.locator(`a[href*="event=${desk.eventId}"]`).click();
        const freshPanel = freshPage.getByRole('region', { name: 'What needs review?' });
        await expect(
          freshPanel.locator(`[data-case-candidate="${desk.seatingHandle}"]`),
        ).toContainText('Verdict: Revise');
        await expect(
          freshPanel.locator(`[data-case-candidate="${desk.lunchHandle}"]`),
        ).toContainText('Verdict: Uncertain');
        await expect(
          freshPanel.locator(`[data-case-candidate="${desk.musicHandle}"]`),
        ).toContainText('Verdict: Uncertain');
        const freshTickets = freshPanel.locator(`[data-case-candidate="${desk.ticketsHandle}"]`);
        await expect(freshTickets).not.toContainText('Unreviewed');
        await expect(freshTickets).toContainText('Stale candidate');
        await expect(freshTickets).not.toContainText('Sell 40 tickets');
        await expect(freshPanel).toContainText('0 of 4 loaded inspected');

        // 9. Revoked access clears restricted case data immediately.
        writePolicy(desk.root, ['person:bob'], ['person:bob']);
        await freshPanel.getByRole('button', { name: 'Refresh case' }).click();
        await expect(freshPanel.getByRole('alert')).toContainText(
          'unavailable with your current access',
        );
        await expect(freshPanel).not.toContainText('Set out 80 chairs');
      } finally {
        await freshCtx.close();
        await Promise.all(restarted.map((s) => s.stop()));
      }
    },
  );

  hall(
    'preserves a confirmed judgment through write contention and a failed cursor restart',
    async ({ page, desk }) => {
      // The child locks the inherited open file description. Closing our copy releases it.
      const holdWriter = () => {
        const fd = openSync(join(desk.root, '.lock'), 'a');
        try {
          execFileSync('python3', ['-c', 'import fcntl; fcntl.flock(3, fcntl.LOCK_EX)'], {
            stdio: ['ignore', 'ignore', 'pipe', fd],
            timeout: 5000,
          });
          return fd;
        } catch (err) {
          closeSync(fd);
          throw err;
        }
      };
      const readers = ['person:alice', 'person:bob'];
      const statuses: number[] = [];
      await page.route('**/api/cases?*', async (route) => {
        const url = new URL(route.request().url());
        if (!url.searchParams.has('event')) return route.continue();
        url.searchParams.set('limit', '1');
        // Shorten retention again on the automatic restart so the read needs the lock.
        const failedRestart = statuses.at(-1) === 410;
        const lock = failedRestart ? holdWriter() : null;
        try {
          if (failedRestart) writePolicy(desk.root, readers, readers, 3600);
          const response = await route.fetch({ url: url.href });
          statuses.push(response.status());
          await route.fulfill({ response });
        } finally {
          if (lock !== null) closeSync(lock);
        }
      });
      await open(page, desk.alice, '/review');
      await page.locator(`a[href*="event=${desk.eventId}"]`).click();
      const panel = page.getByRole('region', { name: 'What needs review?' });
      const card = panel.locator('[data-case-candidate]');
      await card.getByRole('button', { name: /^Record judgment:/ }).click();
      await card.getByRole('radio', { name: 'Revise' }).check();
      await card.getByRole('radio', { name: /Correction line/ }).check();
      await card.getByRole('button', { name: 'Review and confirm' }).click();
      const posts: string[] = [];
      let release!: () => void;
      const gate = new Promise<void>((resolve) => {
        release = resolve;
      });
      await page.route('**/api/cases/review', async (route) => {
        posts.push(route.request().postData() ?? '');
        const response = await route.fetch();
        if (response.status() === 200) await gate;
        await route.fulfill({ response });
      });
      const writer = holdWriter();
      try {
        const first = page.waitForResponse('**/api/cases/review');
        await card.getByRole('button', { name: 'Confirm and save judgment' }).click();
        await panel.getByRole('button', { name: 'Close', exact: true }).click();
        await expect(panel).toBeVisible();
        expect((await first).status()).toBe(503);
        await expect(card).toContainText('Verdict: Unconfirmed');
      } finally {
        closeSync(writer);
      }
      const history = async () => {
        const response = await desk.bob.get('cases/reviews', { event: desk.eventId });
        expect(response.status).toBe(200);
        return (response.body as { reviews: unknown[] }).reviews;
      };
      expect(await history()).toHaveLength(0);
      await card.getByRole('button', { name: /^Close judgment form:/ }).click();
      writePolicy(desk.root, readers, readers, 7200);
      await panel.getByRole('button', { name: 'Load more candidates' }).click();
      await panel.getByRole('button', { name: 'Try again' }).click();
      await expect(card).toContainText('Verdict: Unconfirmed');
      expect(statuses).toEqual([200, 410, 503, 200]);
      try {
        await card.getByRole('button', { name: 'Retry submission' }).click();
        await expect.poll(history).toHaveLength(1);
        expect(posts).toHaveLength(2);
        expect(posts[1]).toBe(posts[0]);
        await panel.getByRole('button', { name: 'Close', exact: true }).click();
        await page.evaluate(() => {
          window.history.back();
        });
        await expect(panel).toBeVisible();
        await page.evaluate(() => {
          location.hash = 'token=unused';
        });
        await expect.poll(() => new URL(page.url()).hash).toBe('');
        await expect(panel).toBeVisible();
      } finally {
        release();
      }
      await expect(card).toContainText('Verdict: Revise');
      expect(await history()).toHaveLength(1);
    },
  );

  hall(
    'clears prior judgments on sign-out during a stalled save and explains a refused token',
    async ({ page, desk }) => {
      const saved = await desk.alice.api('cases/review', {
        event: desk.eventId,
        candidate: desk.seatingHandle,
        verdict: 'retain',
        evidence: desk.correctionHandle,
        request_id: 'a'.repeat(32),
      });
      expect(saved.status).toBe(200);
      const card = page.locator(`[data-case-candidate="${desk.seatingHandle}"]`);
      const amend = async () => {
        await open(page, desk.alice, `/review?event=${desk.eventId}`);
        await expect(card).toContainText('Verdict: Retain');
        await card.getByRole('button', { name: /^Amend judgment:/ }).click();
        await card.getByRole('radio', { name: 'Revise' }).check();
        await card.getByRole('radio', { name: /Correction line/ }).check();
        await card.getByRole('button', { name: 'Review and confirm' }).click();
        await card.getByRole('button', { name: 'Confirm and save judgment' }).click();
      };
      const signedOut = async () => {
        await expect(page.getByRole('heading', { name: 'Sign in to the inspector' })).toBeVisible();
        await expect(page.locator('body')).not.toContainText('Set out 80 chairs');
        await expect(page.locator('body')).not.toContainText('Retain');
        await expect(card).toHaveCount(0);
      };
      if (identityTrust() === 'credential') {
        let release!: () => void;
        const gate = new Promise<void>((resolve) => {
          release = resolve;
        });
        await page.route(
          '**/api/cases/review',
          async (route) => {
            await gate;
            await route.abort();
          },
          { times: 1 },
        );
        try {
          const pending = page.waitForRequest('**/api/cases/review');
          await amend();
          await pending;
          writePolicy(desk.root, ['person:bob'], ['person:bob']);
          expect((await desk.alice.get('cases/reviews', { event: desk.eventId })).status).toBe(404);
          await page.getByRole('button', { name: 'Sign out', exact: true }).click();
          await signedOut();
          await expect(page.getByText(/We do not know whether this was saved/)).toBeVisible();
        } finally {
          release();
        }
        writePolicy(desk.root, ['person:alice', 'person:bob'], ['person:alice', 'person:bob']);
      }
      await page.route('**/api/cases/review', (route) =>
        route.fulfill({
          status: 401,
          json: { error: { code: 'refused', message: 'restricted detail' } },
        }),
      );
      await amend();
      await signedOut();
      await expect(page.getByText(/Judgment not saved/)).toBeVisible();
      await expect(page.locator('body')).not.toContainText('restricted detail');
    },
  );

  hall(
    'passes the faithful hall-before-v1 browser evaluation across backdated seating supersession, index rebuild, and page-size-1 cursor recovery',
    async ({ page, browser, desk }) => {
      const impactUrl = `/review?vault=${desk.vault}&note=${desk.note}&line=${desk.priorLineId}&correction=${desk.correctionLineId}`;

      // 1. Alice inspects Tickets (browser-only progress; zero service verdicts) and submits the
      //    exact hall-before-v1 explicit verdicts: Seating -> Revise (correction line),
      //    Lunch -> Retain (sources/plan.md), leaving Tickets and Music unreviewed.
      await page.setViewportSize({ width: 1440, height: 900 });
      await open(page, desk.alice, impactUrl);
      const panel = page.getByRole('region', { name: 'What needs review?' });
      await expect(panel).toContainText('The hall seats 80 people.');
      await expect(panel).toContainText('The hall seats 40 people.');

      const ticketsCard = panel.locator(`[data-case-candidate="${desk.ticketsHandle}"]`);
      await ticketsCard.getByRole('button', { name: /^Mark inspected:/ }).click();
      await expect(ticketsCard).toContainText('Inspected');
      await expect(ticketsCard).toContainText('Unreviewed');

      const beforeReviews = await desk.alice.get('cases/reviews', { event: desk.eventId });
      expect(beforeReviews.status).toBe(200);
      expect((beforeReviews.body as { reviews: unknown[] }).reviews).toHaveLength(0);

      const seatsCard = panel.locator(`[data-case-candidate="${desk.seatingHandle}"]`);
      await seatsCard.getByRole('button', { name: /^Record judgment:/ }).click();
      await seatsCard.getByRole('radio', { name: 'Revise' }).check();
      await seatsCard.getByRole('radio', { name: /Correction line/ }).check();
      await seatsCard.getByRole('button', { name: 'Review and confirm' }).click();
      await seatsCard.getByRole('button', { name: 'Confirm and save judgment' }).click();
      await expect(seatsCard).toContainText('Verdict: Revise');

      const lunchCard = panel.locator(`[data-case-candidate="${desk.lunchHandle}"]`);
      await lunchCard.getByRole('button', { name: /^Record judgment:/ }).click();
      await lunchCard.getByRole('radio', { name: 'Retain' }).check();
      await lunchCard.getByRole('radio', { name: /Another pre-change note in org/ }).check();
      await lunchCard.getByLabel('Note path in org').fill('sources/plan.md');
      await lunchCard.getByRole('button', { name: 'Look up revision' }).click();
      await expect(lunchCard.getByLabel(/Note checksum/)).toHaveValue(desk.planChecksum);
      await lunchCard.getByRole('button', { name: 'Review and confirm' }).click();
      await lunchCard.getByRole('button', { name: 'Confirm and save judgment' }).click();
      await expect(lunchCard).toContainText('Verdict: Retain');

      // 2. Apply the exact hall-before-v1 later edit: backdated supersession of Seating (2026-06-03),
      //    stop running servers, delete and rebuild the index, and start a fresh server.
      const laterEdit = call(desk.root, ['--as', 'person:alice'], 'note_append', {
        vault: 'org',
        note: 'seating.md',
        expected_checksum: desk.seatingChecksum,
        observations: [
          {
            category: 'supersedes',
            provenance: 'stated',
            text: `Set out 40 chairs for [[Capacity]]. Replaces [[Seating#^${desk.seatingLineId}]]`,
            date: '2026-06-03',
            sources: [{ title: 'Plan' }],
          },
        ],
      }) as { written: Array<{ line_id: string }> };
      const postEditSeatingLineId = laterEdit.written[0]?.line_id ?? '';
      expect(postEditSeatingLineId).toBeTruthy();

      await Promise.all([desk.alice.stop(), desk.bob.stop()]);
      rmSync(join(desk.root, 'index'), { recursive: true, force: true });
      sync(desk.root);

      const restarted = await startUis(desk.root, ['person:alice']);
      const restartedAlice = restarted[0];
      if (!restartedAlice) throw new Error('expected restarted alice server');
      const freshCtx = await newContext(browser, { viewport: { width: 1440, height: 900 } });
      try {
        const freshPage = await freshCtx.newPage();
        // Force page size 1 on GET /api/cases?event=... so the fresh browser follows every cursor page.
        let pagedDetailCalls = 0;
        await freshPage.route('**/api/cases?*', async (route) => {
          const url = new URL(route.request().url());
          if (url.searchParams.has('event')) {
            pagedDetailCalls += 1;
            url.searchParams.set('limit', '1');
            await route.continue({ url: url.toString() });
            return;
          }
          await route.continue();
        });

        await open(freshPage, restartedAlice, '/review');
        // The backdated Seating supersession creates a second case; open the original capacity.md case.
        await freshPage.locator(`a[href*="event=${desk.eventId}"]`).click();
        const freshPanel = freshPage.getByRole('region', { name: 'What needs review?' });
        await expect(freshPanel.locator('[data-case-candidate]')).toHaveCount(1);
        for (let pageNo = 2; pageNo <= 4; pageNo++) {
          await freshPanel.getByRole('button', { name: 'Load more candidates' }).click();
          await expect(freshPanel.locator('[data-case-candidate]')).toHaveCount(pageNo);
        }
        await expect(freshPanel.getByRole('button', { name: 'Load more candidates' })).toHaveCount(
          0,
        );
        expect(pagedDetailCalls).toBe(4);

        // Verify all 4 pre-change candidates, intermediate pre-edit Seating revision on Tickets'
        // path (NOT the backdated supersession!), and exact hall-before-v1 verdicts.
        const freshSeating = freshPanel.locator(`[data-case-candidate="${desk.seatingHandle}"]`);
        await expect(freshSeating).toContainText('Verdict: Revise');
        await expect(freshSeating).toContainText('Stale candidate');
        await expect(freshSeating.getByRole('button', { name: /^Amend judgment:/ })).toBeDisabled();
        await expect(freshSeating).toContainText(`#^${desk.seatingLineId}`);
        await expect(freshSeating).not.toContainText('Set out 40 chairs');

        const freshTickets = freshPanel.locator(`[data-case-candidate="${desk.ticketsHandle}"]`);
        await expect(freshTickets).toContainText('Unreviewed');
        await expect(freshTickets).toContainText('Sell 80 tickets');
        await expect(freshTickets).toContainText(`seating.md`);
        await expect(freshTickets).toContainText(`#^${desk.seatingLineId}`);
        await expect(freshTickets).not.toContainText(`#^${postEditSeatingLineId}`);

        const freshLunch = freshPanel.locator(`[data-case-candidate="${desk.lunchHandle}"]`);
        await expect(freshLunch).toContainText('Verdict: Retain');
        await expect(freshLunch).toContainText('Serve lentil soup');
        await expect(freshLunch).toContainText('sources/plan.md');
        await expect(freshLunch).toContainText('served');

        const freshMusic = freshPanel.locator(`[data-case-candidate="${desk.musicHandle}"]`);
        await expect(freshMusic).toContainText('Unreviewed');
        await expect(freshMusic).toContainText('Book a string quartet');
        await expect(freshMusic).toContainText('No captured path to the corrected line.');

        await expect(freshPanel).toContainText('2 judged · 2 unreviewed');
        await expect(freshPanel).toContainText('0 of 4 loaded inspected');
      } finally {
        await freshCtx.close();
        await Promise.all(restarted.map((s) => s.stop()));
      }
    },
  );
});
