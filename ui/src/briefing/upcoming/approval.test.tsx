import { act, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import { ApiError } from '../../api/client';
import type { ObsLine } from '../../api/generated';
import { quietCanvas, renderApp } from '../../atlas/test-helpers';
import { readSeen, viewerOf } from '../../recap/morning/seen';
import { compare } from '../effective-changes/compare';
import { loadProject } from '../load';
import { STORAGE_KEY, resetMemory } from '../memory';
import { briefingHref } from '../scope';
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
      loc: { ...loc, line_id: id, lines: [number, number] },
      pointers: [{ type: withdraw ? 'supersedes' : 'endorses', target, line_id, resolved: true }],
    };
    if (withdraw) withdraw.superseded_by = [line.loc];
    lines.push(line);
    return line;
  }
  const approval = append('aaaaaaaaaaaa', { from: '2026-03-10', to: start });
  const api = harborClient({
    override: ({ route, args }) => {
      if (route === 'read' && (args as { note: string }).note === REFUNDS) return reviews;
      if (route === 'review' && !(args as { kind?: string }).kind)
        return { total: 0, items: [], more: false };
      if (route === 'links') return { more: false, edges: [] };
      return undefined;
    },
  });
  const open = () => renderApp(api, briefingHref(PROJECT, TODAY));
  return { approval, append, api, open, reviews };
}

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
  await userEvent.click(within(panel).getByRole('link', { name: /aaaaaaaaaaaa/ }));
  expect(router.state.location.search).toContain('line=aaaaaaaaaaaa');
  expect(await screen.findByRole('option', { selected: true })).toHaveTextContent('Quay review');
  expect(localStorage.getItem(STORAGE_KEY)).toBe(before);
  expect(readSeen(viewerOf(HARBOR.session))).toBeNull();
  expect(api.calls.some(({ route }) => route === 'note_append')).toBe(false);
});

it('uses an explicit renewal starting on the same day', async () => {
  const { append, open } = fixture();
  append('bbbbbbbbbbbb', { from: start });
  open();
  const panel = await preview();
  expect(panel).not.toHaveTextContent(/Approval gap|Confirmation needed/);
  expect(panel).toHaveTextContent('Recorded approval on 2026-04-01');
  expect(within(panel).getByRole('link', { name: /bbbbbbbbbbbb/ })).toHaveAttribute(
    'href',
    expect.stringContaining('line=bbbbbbbbbbbb'),
  );
});

it('does not borrow a renewal for an identical line in another note', async () => {
  const { append, api } = fixture();
  const other = append('bbbbbbbbbbbb', { from: start });
  other.pointers = other.pointers.map((p) => ({ ...p, target: 'Harbor refunds' }));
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
  const { approval, open } = fixture();
  approval.pointers = approval.pointers.map((p) => ({ ...p, target: 'Harbor shipping#Quay' }));
  open();
  expect(await preview()).toHaveTextContent('Approval gap');
});

it('withholds a gap when a shortened reading could hide a renewal', async () => {
  const { reviews, open } = fixture();
  reviews.cut = true;
  open();
  const panel = await preview();
  expect(panel).toHaveTextContent('Approval coverage unknown');
  expect(panel).not.toHaveTextContent('Approval gap');
  expect(within(panel).getByRole('link', { name: /aaaaaaaaaaaa/ })).toBeVisible();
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
    expect(within(panel).getByRole('link', { name: /aaaaaaaaaaaa/ })).toBeVisible();
  },
);

it('never assigns a mistyped note to an unrelated start by id alone', async () => {
  const { approval, open } = fixture();
  approval.pointers = approval.pointers.map((p) => ({ ...p, resolved: false, target: 'Other' }));
  open();
  expect(await preview()).not.toHaveTextContent(/approval|aaaaaaaaaaaa/i);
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
  expect(panel).toHaveTextContent('aaaaaaaaaaaa');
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
