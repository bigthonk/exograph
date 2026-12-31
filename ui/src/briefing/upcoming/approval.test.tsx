import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import reviewCases from '../../../../examples/current-answer/review_cases.json';
import { ApiError, type ApiClient } from '../../api/client';
import type { ObsLine } from '../../api/generated';
import { quietCanvas, renderApp } from '../../atlas/test-helpers';
import { readSeen, viewerOf } from '../../recap/morning/seen';
import { compare } from '../effective-changes/compare';
import { refreshFollowups } from '../followups/refresh';
import { loadProject } from '../load';
import { STORAGE_KEY, resetMemory } from '../memory';
import { briefingHref, topFolder } from '../scope';
import {
  HARBOR,
  LINE,
  PROJECT,
  REFUNDS,
  SHIPPING,
  TODAY,
  harborClient,
  harborRead,
} from '../testing';
import { approvalChecks } from './approval';

const start = '2026-04-01';
const preview = () => screen.findByRole('region', { name: 'Upcoming decisions' });

const cryptoNode = await vi.importActual<{ hash(algorithm: string, text: string): string }>(
  'node:crypto',
);
const hash = (raw: string) => cryptoNode.hash('sha256', raw.slice(2)).slice(0, 12);

function fixture() {
  const reviews = structuredClone(harborRead(REFUNDS));
  const decision = harborRead(SHIPPING).lines?.find((l) => l.loc.line_id === LINE.scheduled);
  if (!decision || !reviews.lines || !('note' in reviews.loc))
    throw new Error('Missing Harbor observations');
  const loc = reviews.loc;
  const lines = reviews.lines;
  const original = decision;
  function append(id: string, valid: NonNullable<ObsLine['valid']>, withdraw?: ObsLine) {
    const category = withdraw ? 'supersedes' : 'endorsed';
    const target = withdraw ? 'Harbor refunds' : 'Harbor shipping';
    const line_id = withdraw?.loc.line_id ?? LINE.scheduled;
    const number = reviews.text.trimEnd().split('\n').length + 1;
    const effective = valid.to ? `[${valid.from},${valid.to})` : ':' + valid.from;
    reviews.text =
      reviews.text.trimEnd() +
      `\n- [${category}] @effective${effective} Quay review [[${target}#^${line_id}]] #stated (by:alice@8f5c015b 2026-03-10) src:[[Harbor sync 2026-03-02]] @m2 (2026-03-10)\n`;
    const line: ObsLine = {
      ...structuredClone(original),
      category,
      valid,
      loc: {
        ...loc,
        line_id: withdraw ? id : hash(reviews.text.trimEnd().split('\n').at(-1) ?? ''),
        lines: [number, number],
      },
      pointers: [{ type: withdraw ? 'supersedes' : 'endorses', target, line_id, resolved: true }],
    };
    if (withdraw) withdraw.superseded_by = [line.loc];
    lines.push(line);
    return line;
  }
  const approval = append('aaaaaaaaaaaa', { from: '2026-03-10', to: start });
  /** Replaces the text of a line already appended. */
  function rewrite(line: ObsLine, raw: string) {
    const number = line.loc.lines?.[0];
    if (number === undefined) throw new Error('Missing line number');
    const text = reviews.text.split('\n');
    line.loc.line_id = hash(raw);
    text[number - 1] = raw;
    reviews.text = text.join('\n');
  }
  /** Top folders of the vault outside the project, as the server's folder index counts them. */
  const elsewhere: Array<{ path: string; notes: number }> = [];
  function retarget(line: ObsLine, target: string) {
    const raw = reviews.text.split('\n')[(line.loc.lines?.[0] ?? 0) - 1];
    if (!raw) throw new Error('Missing review');
    rewrite(line, raw.replace('Harbor shipping#^', target + '#^'));
    line.pointers = line.pointers.map((p) => ({ ...p, target }));
  }
  const api = harborClient({
    override: ({ route, args }) => {
      if (route === 'graph' && (args as { folder?: string }).folder === PROJECT.folder) {
        const graph = structuredClone(HARBOR.folders[PROJECT.vault]?.[PROJECT.folder]?.[0]);
        graph?.vaults[0]?.folder_index?.push(...elsewhere);
        return graph;
      }
      if (route === 'read' && (args as { note: string }).note === REFUNDS) return reviews;
      if (route === 'review' && !(args as { kind?: string }).kind)
        return { total: 0, items: [], more: false };
      if (route === 'links') return { more: false, edges: [] };
      return undefined;
    },
  });
  const open = () => renderApp(api, briefingHref(PROJECT, TODAY));
  return { approval, append, api, elsewhere, open, reviews, rewrite, retarget };
}

function idOf(line: ObsLine) {
  if (!line.loc.line_id) throw new Error('Missing review id');
  return line.loc.line_id;
}
const baseId = idOf(fixture().approval);

beforeEach(() => {
  quietCanvas();
  vi.stubEnv('TZ', 'Europe/Paris');
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-03-11T09:00:00+01:00') });
  resetMemory();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllEnvs();
  resetMemory();
});

it('briefing-1 and endorsement-over: warns on the exclusive end and opens the exact approval without marking progress', async () => {
  const { api, open } = fixture();
  const router = open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval gap');
  expect(panel).toHaveTextContent('ends on 2026-04-01, the start day');
  expect(screen.getByRole('region', { name: 'Effective changes' })).not.toHaveTextContent('Quay');
  const before = localStorage.getItem(STORAGE_KEY);
  await userEvent.click(within(panel).getByRole('link', { name: new RegExp(baseId) }));
  expect(router.state.location.search).toContain('line=' + baseId);
  expect(await screen.findByRole('option', { selected: true })).toHaveTextContent('Quay review');
  expect(localStorage.getItem(STORAGE_KEY)).toBe(before);
  expect(readSeen(viewerOf(HARBOR.session))).toBeNull();
  expect(api.calls.some(({ route }) => route === 'note_append')).toBe(false);
});

it('uses an explicit renewal starting on the same day', async () => {
  const { append, open } = fixture();
  const renewal = append('bbbbbbbbbbbb', { from: start });
  open();
  const panel = await preview();
  expect(panel).not.toHaveTextContent(/Approval gap|Confirmation needed/);
  expect(panel).toHaveTextContent('Recorded approval on 2026-04-01');
  expect(within(panel).getByRole('link', { name: new RegExp(idOf(renewal)) })).toHaveAttribute(
    'href',
    expect.stringContaining('line=' + idOf(renewal)),
  );
});

it('does not borrow a renewal for an identical line in another note', async () => {
  const { retarget, append, api } = fixture();
  const other = append('bbbbbbbbbbbb', { from: start });
  retarget(other, 'Harbor refunds');
  const project = structuredClone(await loadProject(api, PROJECT));
  const shipping = project.notes.find((n) => n.path === SHIPPING);
  const refunds = project.notes.find((n) => n.path === REFUNDS);
  const copy = shipping?.lines.find((l) => l.loc.line_id === LINE.scheduled);
  const raw = copy?.loc.lines && shipping?.text.get(copy.loc.lines[0]);
  if (!refunds || !copy || !raw) throw new Error('Missing Harbor line');
  refunds.lines.push({ ...copy, loc: { ...copy.loc, note: REFUNDS, lines: [20, 20] } });
  refunds.text.set(20, raw);
  const { upcoming } = compare(project, TODAY, TODAY);
  const checks = approvalChecks(project, upcoming, TODAY);
  expect(Object.fromEntries(upcoming.map((c) => [c.note, checks.get(c)?.status]))).toEqual({
    [REFUNDS]: 'covered',
    [SHIPPING]: 'gap',
  });
});

it('distinguishes a failed read from a complete reading without endorsements', async () => {
  const api = harborClient({
    override: ({ route, args }) =>
      route === 'read' && (args as { note: string }).note === REFUNDS
        ? new ApiError(404, 'not_found', 'Note unavailable')
        : undefined,
  });
  renderApp(api, briefingHref(PROJECT, TODAY));
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval coverage unknown');
  expect(panel).not.toHaveTextContent(/Approval gap|Harbor refunds/);
  const complete = await loadProject(harborClient(), PROJECT);
  expect(approvalChecks(complete, compare(complete, TODAY, TODAY).upcoming, TODAY).size).toBe(0);
});

it('keeps a visible approval despite an unread note and a later withdrawal', async () => {
  const { api, approval, append } = fixture();
  approval.valid = { from: TODAY };
  append('bbbbbbbbbbbb', { from: '2026-04-02' }, approval);
  const project = await loadProject(api, PROJECT);
  project.gaps.push({ kind: 'unread', count: 1, watched: 0 });
  const { upcoming } = compare(project, TODAY, TODAY);
  const checks = approvalChecks(project, upcoming, TODAY);
  expect([...checks.values()]).toMatchObject([{ status: 'covered' }]);
  project.notes = project.notes.filter((n) => n.path === SHIPPING);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toEqual([{ status: 'unknown' }]);
});

it('matches the note before a heading if the full target is absent', async () => {
  const { retarget, approval, open } = fixture();
  retarget(approval, 'Harbor shipping#Quay');
  open();
  // The review is still found. Whether no note outside the folder has the whole name
  // for its title is not in the reading, so the name is not verified.
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval coverage unknown');
  expect(panel).not.toHaveTextContent('Approval gap');
  expect(within(panel).getByRole('link', { name: new RegExp(idOf(approval)) })).toBeVisible();
});

it('withholds a gap when a shortened reading could hide a renewal', async () => {
  const { reviews, open } = fixture();
  reviews.cut = true;
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval coverage unknown');
  expect(panel).not.toHaveTextContent('Approval gap');
  expect(within(panel).getByRole('link', { name: new RegExp(baseId) })).toBeVisible();
});

it.each(['unresolved pointer', 'cut pointer', 'empty period', 'reversed period'])(
  'keeps the visible endorsement link for unknown coverage (%s)',
  async (reason) => {
    const { approval, open } = fixture();
    const pointer = approval.pointers[0];
    if (!pointer) throw new Error('Missing endorsement pointer');
    if (reason === 'unresolved pointer') pointer.resolved = false;
    if (reason === 'cut pointer') pointer.cut = true;
    if (reason === 'empty period') approval.valid = { from: TODAY, to: TODAY };
    if (reason === 'reversed period') approval.valid = { from: TODAY, to: '2026-03-10' };
    open();
    const panel = await preview();
    expect(panel).toHaveTextContent('Approval coverage unknown');
    expect(within(panel).getByRole('link', { name: new RegExp(baseId) })).toBeVisible();
  },
);

it('never assigns a mistyped note to an unrelated start by id alone', async () => {
  const { retarget, approval, open } = fixture();
  retarget(approval, 'Other');
  approval.pointers = approval.pointers.map((p) => ({ ...p, resolved: false }));
  open();
  expect(await preview()).not.toHaveTextContent(new RegExp('approval|' + idOf(approval), 'i'));
});

it.each(['2026-03-10', start])(
  'shows the exact withdrawal on %s even when it cancels the approval',
  async (from) => {
    const { approval, append, open } = fixture();
    append('bbbbbbbbbbbb', { from }, approval);
    open();
    const panel = await preview();
    expect(panel).toHaveTextContent('Approval gap');
    expect(panel).toHaveTextContent('withdrawn on ' + from);
    expect(within(panel).getByRole('link', { name: /bbbbbbbbbbbb/ })).toBeVisible();
  },
);

it('shows when the only approval starts too late', async () => {
  const { approval, open } = fixture();
  approval.valid = { from: '2026-04-02' };
  open();
  expect(await preview()).toHaveTextContent('starts on 2026-04-02, 1 day after the start');
});

it('still shows the late start when a withdrawal cancels it after activation', async () => {
  const { approval, append, open } = fixture();
  approval.valid = { from: '2026-04-10', to: '2026-04-05' };
  append('bbbbbbbbbbbb', { from: '2026-04-05' }, approval);
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval gap');
  expect(panel).toHaveTextContent('2026-04-10, 9 days after the start');
});

it('links an unconfirmed withdrawal only when it could affect activation', async () => {
  const { approval, append, api, open } = fixture();
  approval.valid = { from: TODAY };
  const withdrawal = append('bbbbbbbbbbbb', { from: '2026-04-02' }, approval);
  withdrawal.author.kind = 'ai';
  const project = await loadProject(api, PROJECT);
  const { upcoming } = compare(project, TODAY, TODAY);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([
    { status: 'covered' },
  ]);
  withdrawal.valid = { from: start };
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Confirmation needed');
  expect(within(panel).getByRole('link', { name: /bbbbbbbbbbbb/ })).toBeVisible();
});

it('selects the same covering link when the reading order changes', async () => {
  const { api, append, approval } = fixture();
  approval.valid = { from: TODAY };
  append('bbbbbbbbbbbb', { from: start });
  const project = await loadProject(api, PROJECT);
  const { upcoming } = compare(project, TODAY, TODAY);
  const selected = () =>
    [...approvalChecks(project, upcoming, TODAY).values()].map((c) => c.approval?.line);
  const before = selected();
  expect(before).toHaveLength(1);
  project.notes.find((n) => n.path === REFUNDS)?.lines.reverse();
  expect(selected()).toEqual(before);
});

it('does not rely on a future stamp or an unresolved citation', async () => {
  const { approval, append, open } = fixture();
  approval.written = start;
  approval.valid = { from: TODAY };
  const renewal = append('bbbbbbbbbbbb', { from: start });
  renewal.sources = [{ target: 'Missing', resolved: false }];
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval coverage unknown');
  expect(panel).not.toHaveTextContent(/Recorded approval|Approval gap|Missing/);
});

it('links an earlier withdrawal and counts calendar days across the clock change', async () => {
  const { approval, append, open } = fixture();
  append('bbbbbbbbbbbb', { from: '2026-03-28' }, approval);
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('withdrawn on 2026-03-28, 4 days before the start');
  expect(within(panel).getByRole('link', { name: /bbbbbbbbbbbb/ })).toHaveAttribute(
    'href',
    expect.stringContaining('line=bbbbbbbbbbbb'),
  );
  expect(panel).toHaveTextContent(baseId);
});

it('briefing-3: withholds the result and never fetches or names a hidden withdrawal', async () => {
  const { approval, open, api } = fixture();
  approval.superseded_by = [
    { ...approval.loc, vault: 'private', note: 'secret.md', line_id: 'cccccccccccc' },
  ];
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval coverage unknown');
  expect(panel).not.toHaveTextContent(/Approval gap|private|secret|cccccccccccc/);
  expect(api.calls.some(({ args }) => (args as { vault?: string }).vault === 'private')).toBe(
    false,
  );
});

it.each(['inference', 'future stamp', 'AI', 'mixed', 'unknown author', 'changed code'])(
  'requests confirmation for %s',
  async (reason) => {
    const { approval, open } = fixture();
    if (reason === 'inference') approval.provenance = 'inferred';
    if (reason === 'future stamp') approval.written = start;
    if (reason === 'AI') approval.author.kind = 'ai';
    if (reason === 'mixed') approval.author.kind = 'mixed';
    if (reason === 'unknown author') approval.author.kind = 'unknown';
    if (reason === 'changed code')
      approval.anchors = [{ anchor: 'code://demo', line: 1, basis: 'lines', drift: 'changed' }];
    approval.valid = { from: TODAY };
    open();
    const panel = await preview();
    expect(panel).toHaveTextContent('Confirmation needed');
    expect(panel).not.toHaveTextContent(/Approval gap|Recorded approval/);
  },
);

it('removes the warning when the decision starts at local midnight', async () => {
  vi.setSystemTime(new Date('2026-03-31T23:59:00+02:00'));
  fixture().open();
  expect(await preview()).toHaveTextContent('Approval gap');
  vi.setSystemTime(new Date('2026-04-01T00:01:00+02:00'));
  act(() => {
    document.dispatchEvent(new Event('visibilitychange'));
  });
  expect(await preview()).not.toHaveTextContent(/Approval gap|Quay/);
  expect(screen.getByRole('region', { name: 'Effective changes' })).toHaveTextContent('Quay');
});

// What the review routes append for the decision: an `[endorsed]` line that points at it
// and has no period of its own, so it is valid from its day. `review/dismiss` starts the
// text with Dismissed, `review/accept` with Accepted.
const reviewed = (verb: string) =>
  `- [endorsed] ${verb} [[Harbor shipping#^${LINE.scheduled}]] #stated (by:alice@8f5c015b ${TODAY}) (unsourced - owner fiat, review inbox) (${TODAY})`;

function dismissal(line: ObsLine, rewrite: (line: ObsLine, raw: string) => void) {
  rewrite(line, reviewed('Dismissed'));
  line.valid = { from: TODAY };
  line.written = TODAY;
  line.date = TODAY;
  line.sources = [];
  line.unsourced = 'review inbox';
}

// Both readers must see the original review through the same verification at load.
it.each(reviewCases)(
  'shared review $name',
  async ({ target, raw, badDigest, result, extraTarget }) => {
    const vault = PROJECT.vault;
    const note = target.endsWith('.md') ? target : SHIPPING;
    const renamed = <T,>(value: T): T =>
      JSON.parse(JSON.stringify(value).replaceAll(SHIPPING, note)) as T;
    async function load(line: string) {
      const { approval, rewrite, reviews } = fixture();
      dismissal(approval, rewrite);
      const text = raw.replaceAll('{id}', line);
      rewrite(approval, text);
      if (badDigest) approval.loc.line_id = hash(text + ' changed');
      approval.pointers = [{ type: 'endorses', target, line_id: line, resolved: true }];
      if (extraTarget)
        approval.pointers.push({
          type: 'endorses',
          target: extraTarget,
          line_id: line,
          resolved: true,
        });
      const api = harborClient({
        override: ({ route, args }) => {
          if (route === 'graph') return renamed(HARBOR.vaults[vault]?.[0]);
          if (route === 'read') {
            const path = (args as { note: string }).note;
            if (path === REFUNDS) return reviews;
            if (path === note) return renamed(harborRead(SHIPPING));
          }
          return undefined;
        },
      });
      return loadProject(api, { vault, folder: null });
    }

    const project = await load(LINE.scheduled);
    const { upcoming } = compare(project, TODAY, TODAY);
    const checks = approvalChecks(project, upcoming, TODAY);
    const change = upcoming.find((entry) => entry.line === LINE.scheduled);
    if (!change) throw new Error('Missing upcoming decision');
    const status = {
      approved: 'covered',
      dismissal: undefined,
      ambiguous: 'confirm',
      invalid: 'unknown',
    };
    expect.soft(checks.get(change)?.status).toBe(status[result as keyof typeof status]);

    const [answer] = refreshFollowups({
      project: await load(LINE.inference),
      asOf: TODAY,
      kept: [
        {
          kind: 'question',
          original: { vault, note, line: LINE.question },
          answer: { vault, note, line: LINE.inference },
          approvals: [],
          disposition: 'deferred',
        },
      ],
    });
    expect([answer?.status, answer?.reason]).toEqual(
      result === 'approved'
        ? ['answered', 'endorsed']
        : result === 'dismissal'
          ? ['unresolved', 'no-approval']
          : ['inaccessible', 'approval'],
    );
  },
);

it.each(['words', 'note'])('does not approve with mismatched review %s', async (fault) => {
  const { approval, rewrite, reviews, open } = fixture();
  dismissal(approval, rewrite);
  if (fault === 'words') reviews.text = reviews.text.replace('Dismissed', 'Accepted');
  else rewrite(approval, reviewed('Accepted').replace('Harbor shipping', 'Harbor refunds'));
  open();
  expect(await preview()).toHaveTextContent('Approval coverage unknown');
});

it('cannot verify coverage from a review fragment missing its pointer', async () => {
  const { approval, rewrite, open } = fixture();
  rewrite(approval, '- [endorsed] Dis');
  open();
  expect(await preview()).toHaveTextContent('Approval coverage unknown');
});

it('takes no approval from a dismissal written by review/dismiss', async () => {
  const { approval, api, rewrite, open } = fixture();
  dismissal(approval, rewrite);
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Starts on 2026-04-01');
  expect(panel).not.toHaveTextContent(new RegExp('approval|' + idOf(approval), 'i'));
  // The same record as `review/accept` writes it does count.
  rewrite(approval, reviewed('Accepted'));
  const project = await loadProject(api, PROJECT);
  const { upcoming } = compare(project, TODAY, TODAY);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([
    { status: 'covered' },
  ]);
});

it('keeps the gap of an expiring approval when the decision is also dismissed', async () => {
  const { append, rewrite, open } = fixture();
  const renewal = append('bbbbbbbbbbbb', { from: TODAY });
  dismissal(renewal, rewrite);
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('ends on 2026-04-01, the start day');
  expect(panel).not.toHaveTextContent(new RegExp('Recorded approval|' + idOf(renewal)));
});

// The service puts Dismissed in front of every text of `review/dismiss`, and `review/accept`
// takes any text. These are lines the two routes appended for a scheduled decision, with
// this fixture's names: the word alone does not say which of the two a line is.
const POINTER = `[[Harbor shipping#^${LINE.scheduled}]]`;
const UNCLEAR = [
  [
    'review/accept in its own words',
    `Dismissed concerns about the schedule and approved ${POINTER}`,
  ],
  ['review/dismiss with a comment', `Dismissed ${POINTER} as a duplicate finding`],
  ['review/dismiss with other words', `Dismissed Not a finding, the owner confirmed it ${POINTER}`],
] as const;
const stamped = (text: string) =>
  `${text} #stated (by:alice@8f5c015b ${TODAY}) (unsourced - owner fiat, review inbox) (${TODAY})`;

/** Makes `line` what a review route appended with `text`. */
function review(line: ObsLine, rewrite: (line: ObsLine, raw: string) => void, text: string) {
  dismissal(line, rewrite);
  rewrite(line, `- [endorsed] ${stamped(text)}`);
}

it.each(UNCLEAR)(
  'keeps a line that starts with Dismissed and asks which it is: %s',
  async (_, text) => {
    const { approval, rewrite, open } = fixture();
    review(approval, rewrite, text);
    open();
    const panel = await preview();
    expect(panel).toHaveTextContent('Confirmation needed');
    expect(panel).toHaveTextContent('starts with “Dismissed”');
    // Open from today, it would cover the start if it counted, and say nothing if dropped.
    expect(panel).not.toHaveTextContent(/Approval gap|Recorded approval|coverage unknown/);
    expect(within(panel).getByRole('link', { name: new RegExp(idOf(approval)) })).toHaveAttribute(
      'href',
      expect.stringContaining('line=' + idOf(approval)),
    );
  },
);

it.each(UNCLEAR)('reports no gap beside an approval that ends on the day: %s', async (_, text) => {
  const { append, rewrite, open } = fixture();
  const renewal = append('bbbbbbbbbbbb', { from: TODAY });
  review(renewal, rewrite, text);
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Confirmation needed');
  expect(panel).not.toHaveTextContent(/Approval gap|Recorded approval|coverage unknown/);
  expect(within(panel).getByRole('link', { name: new RegExp(idOf(renewal)) })).toHaveAttribute(
    'href',
    expect.stringContaining('line=' + idOf(renewal)),
  );
});

it('counts the line review/accept writes beside an approval that ends on the day', async () => {
  const { append, rewrite, open } = fixture();
  const renewal = append('bbbbbbbbbbbb', { from: TODAY });
  review(renewal, rewrite, `Accepted ${POINTER}`);
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Recorded approval on 2026-04-01');
  expect(panel).not.toHaveTextContent(/Approval gap|Confirmation needed/);
  expect(within(panel).getByRole('link', { name: new RegExp(idOf(renewal)) })).toBeVisible();
});

it('rests a recorded approval on a renewal and never on a line that starts with Dismissed', async () => {
  const { approval, append, rewrite, api } = fixture();
  // Both are open on the start day, and of two that cover the first in order is shown.
  review(approval, rewrite, UNCLEAR[0][1]);
  const renewal = append('bbbbbbbbbbbb', { from: start });
  const project = await loadProject(api, PROJECT);
  const { upcoming } = compare(project, TODAY, TODAY);
  const checks = [...approvalChecks(project, upcoming, TODAY).values()];
  expect(checks).toMatchObject([{ status: 'covered', approval: { line: idOf(renewal) } }]);
  expect(checks).toHaveLength(1);
});

const ANCHOR =
  'code://example.test/harbor/src/quay.rs#L1-L4@0123456789abcdef0123456789abcdef01234567';
const OTHER =
  'code://example.test/harbor/src/dock.rs#L1-L4@0123456789abcdef0123456789abcdef01234567';

it.each([
  // Without a text `review/dismiss` writes the word, the pointer by the note's title and
  // each anchor of the line: `default_review_text` in the service. Only that is a dismissal.
  ['the default text', [], `Dismissed ${POINTER}`, undefined],
  [
    'the default text with the anchors of the line',
    [ANCHOR, OTHER],
    `Dismissed ${POINTER} ${ANCHOR} ${OTHER}`,
    undefined,
  ],
  ['an anchor the line does not have', [], `Dismissed ${POINTER} ${ANCHOR}`, 'confirm'],
  ['an anchor of the line left out', [ANCHOR, OTHER], `Dismissed ${POINTER} ${ANCHOR}`, 'confirm'],
  [
    'the anchors in another order',
    [ANCHOR, OTHER],
    `Dismissed ${POINTER} ${OTHER} ${ANCHOR}`,
    'confirm',
  ],
  ['no anchor where the line has one', [ANCHOR], `Dismissed ${POINTER}`, 'confirm'],
  [
    'a pointer by path',
    [],
    `Dismissed [[decisions/harbor-shipping#^${LINE.scheduled}]]`,
    'confirm',
  ],
  ['a word that goes on', [], `Dismissedly ${POINTER}`, 'confirm'],
  ['words after the pointer', [], `Dismissed ${POINTER} and approved`, 'confirm'],
  [
    'words between the marks',
    [],
    `Dismissed ${POINTER} #stated (by:alice@8f5c015b ${TODAY}) and approved`,
    'confirm',
  ],
  ['a citation in the text', [], `Dismissed ${POINTER} src:[[Harbor sync 2026-03-02]]`, 'confirm'],
  ['a period of its own', [], `@effective[2026-03-10,${start}) Dismissed ${POINTER}`, 'confirm'],
  [
    'a period of its own and more words',
    [],
    `@effective[2026-03-10,${start}) Dismissed concerns, approved ${POINTER}`,
    'confirm',
  ],
  // The word later in the text says nothing: an approval as before, here one that ends on the day.
  [
    'the word not at the start',
    [],
    `@effective[2026-03-10,${start}) Not Dismissed ${POINTER}`,
    'gap',
  ],
] as const)('reads %s as the service would have written it', async (_, anchors, text, status) => {
  const { approval, rewrite, api } = fixture();
  review(approval, rewrite, text);
  if (text.includes('[[decisions/harbor-shipping#^')) {
    approval.pointers = approval.pointers.map((p) => ({
      ...p,
      target: 'decisions/harbor-shipping',
    }));
  }
  approval.valid = { from: '2026-03-10', to: start };
  const project = structuredClone(await loadProject(api, PROJECT));
  const shipping = project.notes.find((n) => n.path === SHIPPING);
  const decision = shipping?.lines.find((l) => l.loc.line_id === LINE.scheduled);
  const number = decision?.loc.lines?.[0];
  const raw = number === undefined ? undefined : shipping?.text.get(number);
  if (!shipping || number === undefined || !raw?.includes(' #stated'))
    throw new Error('Missing decision');
  shipping.text.set(
    number,
    raw.replace(' #stated', [...anchors, '#stated'].map((a) => ' ' + a).join('')),
  );
  const { upcoming } = compare(project, TODAY, TODAY);
  const checks = [...approvalChecks(project, upcoming, TODAY).values()];
  expect(checks).toMatchObject(status ? [{ status, approval: { line: idOf(approval) } }] : []);
  expect(checks).toHaveLength(status ? 1 : 0);
});

it('asks about the word after a tab too, where the line reader finds no category', async () => {
  const { approval, rewrite, api } = fixture();
  review(approval, rewrite, UNCLEAR[0][1]);
  rewrite(approval, `- [endorsed]\t${stamped(UNCLEAR[0][1])}`);
  approval.valid = { from: '2026-03-10', to: start };
  const project = await loadProject(api, PROJECT);
  const { upcoming } = compare(project, TODAY, TODAY);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([
    { status: 'confirm', approval: { line: idOf(approval) } },
  ]);
});

it('keeps unknown coverage ahead of the question when the name is not verified', async () => {
  const { approval, elsewhere, rewrite, api } = fixture();
  elsewhere.push({ path: '', notes: 1 });
  review(approval, rewrite, UNCLEAR[0][1]);
  const checks = async () => {
    const project = await loadProject(api, PROJECT);
    const { upcoming } = compare(project, TODAY, TODAY);
    return [...approvalChecks(project, upcoming, TODAY).values()];
  };
  expect(await checks()).toMatchObject([{ status: 'unknown', approval: { line: idOf(approval) } }]);
  // The default text is a dismissal whatever its name may mean, and stays out as before.
  dismissal(approval, rewrite);
  expect(await checks()).toEqual([]);
});

it('withholds a renewal by title that a copy at the vault top would take', async () => {
  // The decision copied to `Harbor shipping.md` at the top of the vault: the server
  // resolves the title to that path first. The folder's reading has only its count.
  const { retarget, approval, append, elsewhere, open } = fixture();
  elsewhere.push({ path: '', notes: 1 });
  retarget(approval, 'decisions/harbor-shipping');
  const renewal = append('bbbbbbbbbbbb', { from: start });
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval coverage unknown');
  expect(panel).not.toHaveTextContent(/Recorded approval|Approval gap/);
  expect(within(panel).getByRole('link', { name: new RegExp(idOf(renewal)) })).toBeVisible();
});

it('keeps the gap of an approval by path beside that copy, and a renewal by path', async () => {
  const { retarget, approval, append, elsewhere, api, open } = fixture();
  elsewhere.push({ path: '', notes: 1 });
  retarget(approval, 'decisions/harbor-shipping');
  open();
  expect(await preview()).toHaveTextContent('ends on 2026-04-01, the start day');
  const renewal = append('bbbbbbbbbbbb', { from: start });
  retarget(renewal, SHIPPING);
  const project = await loadProject(api, PROJECT);
  const { upcoming } = compare(project, TODAY, TODAY);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([
    { status: 'covered', approval: { line: idOf(renewal) } },
  ]);
});

it.each([
  ['a note at the vault top', [{ path: '', notes: 1 }], 'unknown'],
  ['a folder that sorts before the note', [{ path: 'archive', notes: 1 }], 'unknown'],
  ['a folder whose name the note path continues', [{ path: 'dec', notes: 1 }], 'unknown'],
  ['an empty folder that sorts before', [{ path: 'archive', notes: 0 }], 'gap'],
  ['a folder that sorts after', [{ path: 'zebra', notes: 4 }], 'gap'],
  ['a folder index the server did not send', null, 'unknown'],
] as const)('verifies a title against %s', async (_, outside, status) => {
  const { api } = fixture();
  const project = structuredClone(await loadProject(api, PROJECT));
  project.folders = outside && [...(project.folders ?? []), ...outside];
  const { upcoming } = compare(project, TODAY, TODAY);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([{ status }]);
});

it.each([
  ['its path', SHIPPING, 'gap'],
  ['its path without .md', 'decisions/harbor-shipping', 'gap'],
  ['its title', 'Harbor shipping', 'gap'],
  // A title anywhere in the vault comes before a file name, and is not in the reading.
  ['its file name', 'harbor-shipping', 'unknown'],
] as const)('verifies a pointer that names the note by %s', async (_, target, status) => {
  const { approval, api, retarget } = fixture();
  retarget(approval, target);
  const project = await loadProject(api, PROJECT);
  const { upcoming } = compare(project, TODAY, TODAY);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([{ status }]);
});

it('verifies a path, and no title, when the listing stopped early', async () => {
  const { approval, api } = fixture();
  const project = structuredClone(await loadProject(api, PROJECT));
  project.gaps.push({ kind: 'cut', what: 'drift' });
  const { upcoming } = compare(project, TODAY, TODAY);
  const statuses = () => [...approvalChecks(project, upcoming, TODAY).values()];
  expect(statuses()).toMatchObject([{ status: 'gap' }]);
  // A shortened listing can lack the note a name means, and counts of the folder index.
  // Every gap of the reading withholds a gap of approval, so look at an approval that covers.
  const read = project.notes.flatMap((n) => n.lines).find((l) => l.loc.line_id === baseId);
  if (!read) throw new Error('Missing approval');
  read.valid = { from: TODAY };
  project.gaps = [{ kind: 'cut', what: 'listing' }];
  expect(statuses()).toMatchObject([{ status: 'unknown' }]);
  read.pointers = approval.pointers.map((p) => ({ ...p, target: SHIPPING }));
  expect(statuses()).toMatchObject([{ status: 'covered' }]);
});

/** The loaded project with its notes at other paths, and its folder under another name. */
async function relocated(api: ApiClient, folder: string, moved: (path: string) => string) {
  const project = structuredClone(await loadProject(api, PROJECT));
  project.scope = { ...project.scope, folder };
  project.folders = (project.folders ?? []).map((f) =>
    f.path === PROJECT.folder ? { ...f, path: topFolder(folder + '/') } : f,
  );
  for (const note of project.listed) note.path = moved(note.path);
  for (const note of project.notes) {
    note.path = moved(note.path);
    for (const line of note.lines) {
      line.loc.note = moved(line.loc.note);
      for (const by of line.superseded_by ?? []) by.note = moved(by.note);
    }
  }
  const { upcoming } = compare(project, TODAY, TODAY);
  const read = project.notes.flatMap((n) => n.lines).find((l) => l.loc.line_id === baseId);
  if (!read) throw new Error('Missing approval');
  const point = (target: string) => {
    read.pointers = read.pointers.map((p) => ({ ...p, target }));
  };
  const statuses = () => [...approvalChecks(project, upcoming, TODAY).values()];
  return { project, point, statuses };
}

it('does not verify a title in a folder that source notes sort before', async () => {
  // Source notes are in no listing and no count. Under `sources/` they come before a
  // note of `work/`, so one of them with this title and line would be the one meant.
  const { project, point, statuses } = await relocated(fixture().api, 'work', (path) =>
    path.replace(/^decisions\//, 'work/'),
  );
  project.folders = [{ path: 'work', notes: 2 }];
  expect(statuses()).toMatchObject([{ status: 'unknown', approval: { line: baseId } }]);
  point('work/harbor-shipping');
  expect(statuses()).toMatchObject([
    { status: 'gap', approval: { note: 'work/harbor-refunds.md' } },
  ]);
});

it('does not verify a title while its top folder holds notes outside the project', async () => {
  const { project, statuses } = await relocated(fixture().api, 'decisions/2026', (path) =>
    path.replace(/^decisions\//, 'decisions/2026/'),
  );
  expect(statuses()).toMatchObject([{ status: 'gap' }]);
  project.folders = [{ path: 'decisions', notes: 3 }];
  expect(statuses()).toMatchObject([{ status: 'unknown' }]);
});

it('counts a note at the vault top as one that can sort before any folder', async () => {
  // `!now/` sorts before `/`, and a title can hold a slash: the top's notes are still
  // not behind it. `!first.md` would come before every note of the folder.
  const { project, point, statuses } = await relocated(fixture().api, '!now', (path) =>
    path.replace(/^decisions\//, '!now/'),
  );
  for (const note of [...project.listed, ...project.notes])
    if (note.title === 'Harbor shipping') note.title = 'Quay/plan';
  point('Quay/plan');
  expect(statuses()).toMatchObject([{ status: 'gap' }]);
  project.folders = [...(project.folders ?? []), { path: '', notes: 1 }];
  expect(statuses()).toMatchObject([{ status: 'unknown' }]);
});

it('orders folders as the server does, by code point', async () => {
  // U+FB01 sorts before U+1F600, though its UTF-16 unit is the greater one.
  const { project, statuses } = await relocated(fixture().api, 'a\u{1f600}', (path) =>
    path.replace(/^decisions\//, 'a\u{1f600}/'),
  );
  expect(statuses()).toMatchObject([{ status: 'gap' }]);
  project.folders = [...(project.folders ?? []), { path: 'a\ufb01', notes: 1 }];
  expect(statuses()).toMatchObject([{ status: 'unknown' }]);
});

it('verifies a path without .md that itself ends in .md only when the listing is whole', async () => {
  const { project, point, statuses } = await relocated(fixture().api, PROJECT.folder, (path) =>
    path === SHIPPING ? SHIPPING + '.md' : path,
  );
  point(SHIPPING);
  expect(statuses()).toMatchObject([{ status: 'gap' }]);
  // A note at the path as written would come first, and may be what the listing lacks.
  // Any gap of the reading withholds a gap of approval, so look at an approval that covers.
  project.gaps.push({ kind: 'listing', listed: 2, total: 3 });
  point(SHIPPING + '.md');
  project.notes
    .flatMap((n) => n.lines)
    .forEach((l) => {
      if (l.loc.line_id === baseId) l.valid = { from: TODAY };
    });
  expect(statuses()).toMatchObject([{ status: 'covered' }]);
  point(SHIPPING);
  expect(statuses()).toMatchObject([{ status: 'unknown' }]);
});

it('does not verify a name that two notes of the project share', async () => {
  const { api } = fixture();
  const project = structuredClone(await loadProject(api, PROJECT));
  const refunds = project.listed.find((n) => n.path === REFUNDS);
  if (!refunds) throw new Error('Missing Harbor note');
  // Earlier in path order and titled alike: the reading must not rest on which one holds the line.
  refunds.title = 'Harbor shipping';
  const { upcoming } = compare(project, TODAY, TODAY);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([
    { status: 'unknown', approval: { line: baseId } },
  ]);
});

it.each(['approval', 'withdrawal'] as const)(
  'cannot tell when the %s gives no evidence, and keeps owner fiat apart',
  async (which) => {
    const { approval, append, api, open } = fixture();
    const withdrawal = append('bbbbbbbbbbbb', { from: '2026-03-28' }, approval);
    const record = which === 'approval' ? approval : withdrawal;
    // No src: citation, no code:// anchor and no unsourced marker: Review lists the line
    // as a defect for its missing evidence.
    record.sources = [];
    expect(record.anchors).toEqual([]);
    expect(record.unsourced).toBeUndefined();
    open();
    const panel = await preview();
    expect(panel).toHaveTextContent('Approval coverage unknown');
    expect(panel).not.toHaveTextContent(/Approval gap|Recorded approval|Confirmation needed/);
    expect(within(panel).getByRole('link', { name: new RegExp(baseId) })).toBeVisible();
    if (which === 'withdrawal')
      expect(within(panel).getByRole('link', { name: /bbbbbbbbbbbb/ })).toBeVisible();
    // The person said there is no source: that is evidence of its own kind.
    record.unsourced = 'chat';
    const project = await loadProject(api, PROJECT);
    const { upcoming } = compare(project, TODAY, TODAY);
    expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([
      { status: 'gap', end: '2026-03-28', withdrawal: { line: 'bbbbbbbbbbbb' } },
    ]);
  },
);

it('cannot tell from an approval ending at activation that gives no evidence', async () => {
  const { approval, api, open } = fixture();
  approval.sources = [];
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval coverage unknown');
  expect(panel).not.toHaveTextContent('Approval gap');
  approval.anchors = [{ anchor: 'code://demo', line: 1, basis: 'lines', drift: 'none' }];
  const project = await loadProject(api, PROJECT);
  const { upcoming } = compare(project, TODAY, TODAY);
  expect([...approvalChecks(project, upcoming, TODAY).values()]).toMatchObject([
    { status: 'gap', end: start },
  ]);
});
