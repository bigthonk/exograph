import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';

import { ROUTES } from '../app/router';
import '../test/views';
import type { ReadResult } from '../api/generated';
import { SessionProvider } from '../app/session';
import { buildNote } from '../provenance';
import { NOTE, NOTE_READ, VAULT, noteLoc, obsLine, scriptedClient } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { bytes, complete, handoff } from './resume-draft';
import { Resume } from './Resume';

function inspect(read: ReadResult) {
  const client = scriptedClient(() => read);
  client.session = () => Promise.resolve({ ...SESSION, vaults: { read: [VAULT], write: [] } });
  const router = createMemoryRouter(ROUTES, {
    initialEntries: [`/inspect?vault=${VAULT}&note=${NOTE}&as_of=2026-12-10`],
  });
  render(
    <ThemeProvider>
      <SessionProvider client={client}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return client;
}

it('lets a read-only client edit and copy just the displayed handoff', async () => {
  const user = userEvent.setup();
  const client = inspect(NOTE_READ);
  await screen.findByRole('listbox');
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  const editor = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Handoff Markdown' });
  expect(editor.value).toContain('45 days');
  expect(editor.value).not.toContain('30 days');
  expect(editor.value).toContain('a1b2c3d4e5f6');
  const edited = editor.value + '✍️';
  fireEvent.change(editor, { target: { value: edited } });
  const toggle = screen.getByRole('button', { name: 'Resume' });
  await user.click(toggle);
  await user.click(toggle);
  expect(
    screen.getByText(new RegExp(`${new TextEncoder().encode(edited).length} / 4096 bytes`)),
  ).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Copy Markdown' }));
  expect(await navigator.clipboard.readText()).toBe(edited);
  expect(document.querySelector('[aria-keyshortcuts="Shift+?"]')).toBeVisible();
  await user.type(editor, 'jkcsen');
  expect(editor.value).toContain('jkcsen');
  const limit = screen.getByLabelText('Budget in bytes');
  fireEvent.change(limit, { target: { value: '-1' } });
  expect(screen.getByRole('button', { name: 'Copy Markdown' })).toBeDisabled();
  fireEvent.change(limit, { target: { value: '4096' } });
  vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error('Denied'));
  await user.click(screen.getByRole('button', { name: 'Copy Markdown' }));
  expect(await screen.findByText(/Clipboard unavailable/)).toBeVisible();
  expect(client.calls).toEqual([
    { tool: 'read', args: { vault: VAULT, note: NOTE, verbosity: 'detailed' } },
  ]);
  fireEvent.change(screen.getByLabelText('As of date'), { target: { value: '2026-11-10' } });
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  const past = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Handoff Markdown' });
  expect(past.value).toContain('30 days');
  expect(past.value).not.toMatch(/45 days|✍/);
});

const note = buildNote([NOTE_READ]);
if (!note) throw new Error('Missing fixture note');

it('does not offer a draft on an incomplete read', async () => {
  const user = userEvent.setup();
  inspect({ ...NOTE_READ, truncated: true });
  const button = await screen.findByRole('button', { name: 'Resume' });
  expect(button).toHaveAttribute('aria-disabled', 'true');
  await user.click(button);
  expect(screen.queryByLabelText('Handoff Markdown')).toBeNull();
});

it('preserves edits through a same-revision retry without showing them while unavailable', async () => {
  const user = userEvent.setup();
  const props = { note, day: '2026-12-01', historical: false };
  const { rerender } = render(<Resume {...props} ready />);
  await user.click(screen.getByRole('button', { name: 'Resume' }));
  fireEvent.change(screen.getByLabelText('Handoff Markdown'), { target: { value: 'edited' } });
  rerender(<Resume {...props} ready={false} />);
  expect(screen.getByRole('button', { name: 'Resume' })).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByLabelText('Handoff Markdown')).toBeNull();
  rerender(<Resume {...props} ready />);
  expect(screen.getByLabelText('Handoff Markdown')).toHaveValue('edited');
});

it('keeps a filtered objection open across corrections and ignores project names in pointers', () => {
  const valid = { from: '2026-01-01' };
  const project = buildNote([
    {
      ...NOTE_READ,
      text: [
        '- [decision] Release on Friday #stated',
        '- [contradiction] The venue is closed #stated',
        '- [supersedes] Release on Saturday [[Release#^a]] #stated',
        '- [supersedes] Spruce budget [[Release#^z]] #stated',
        '- [supersedes] Release on Sunday with ``x`` [text](link) [[Release#^c]] #stated',
      ].join('\n'),
      lines: [
        obsLine({
          loc: noteLoc(1, 'a'),
          category: 'decision',
          valid,
          superseded_by: [noteLoc(3, 'c')],
        }),
        obsLine({
          loc: noteLoc(2, 'b'),
          category: 'contradiction',
          valid,
          pointers: [{ type: 'contradicts', target: NOTE, line_id: 'a', resolved: true }],
        }),
        obsLine({
          loc: noteLoc(3, 'c'),
          category: 'supersedes',
          valid,
          superseded_by: [noteLoc(5, 'e')],
          pointers: [{ type: 'supersedes', target: NOTE, line_id: 'a', resolved: true }],
        }),
        obsLine({ loc: noteLoc(4, 'd'), category: 'supersedes', valid }),
        obsLine({
          loc: noteLoc(5, 'e'),
          category: 'supersedes',
          valid,
          pointers: [{ type: 'supersedes', target: NOTE, line_id: 'c', resolved: true }],
        }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  const { markdown } = handoff(project, '2026-03-01', 'release', 4096);
  expect(markdown).not.toMatch(/Spruce|Friday|Saturday|venue/);
  expect(markdown).toMatch(/Disputed.*Sunday/);
  expect(markdown).toContain('``` Release on Sunday with ``x`` [text](link) [[Release#^c]] ```');
  expect(markdown).toContain('Unresolved: 1');
});

it('distinguishes a decision record’s question from an open follow-up after correction', () => {
  const valid = { from: '2026-01-01' };
  const project = buildNote([
    {
      ...NOTE_READ,
      text: [
        '# Launch',
        '- [question] Which day? #stated',
        '- [question] Which venue? #stated',
        '- [decision] Thursday [[Launch#^a]] [[Other#^b]] #stated',
        '- [supersedes] Friday [[Launch#^c]] #stated',
      ].join('\n'),
      lines: [
        obsLine({ loc: noteLoc(2, 'a'), category: 'question', valid }),
        obsLine({ loc: noteLoc(3, 'b'), category: 'question', valid }),
        obsLine({
          loc: noteLoc(4, 'c'),
          category: 'decision',
          valid: { from: '2026-02-01', to: '2026-03-01' },
          superseded_by: [noteLoc(5, 'd')],
        }),
        obsLine({
          loc: noteLoc(5, 'd'),
          category: 'supersedes',
          valid: { from: '2026-03-01' },
          pointers: [{ type: 'supersedes', target: 'Launch', line_id: 'c', resolved: true }],
        }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  expect(handoff(project, '2026-01-01', '', 4096).markdown).toMatch(/Open question.*day/);
  const { markdown } = handoff(project, '2026-03-01', '', 4096);
  expect(markdown).toMatch(/Question cited by a decision.*day/);
  expect(markdown).toMatch(/Open question.*venue/);
  expect(markdown).toContain('Unresolved: 2');
  expect(markdown).toContain('Friday');
  expect(markdown).not.toContain('Thursday');
});

it('retires a stated decision only once its correction starts in Now', () => {
  const before = handoff(note, '2026-11-27', '', 4096);
  expect(before.markdown).toContain('30 days');
  expect(before.markdown).not.toMatch(/45 days|Replacement unverified/);
  const after = handoff(note, '2026-11-28', '', 4096);
  expect(after.markdown).toMatch(/Correction.*45 days/);
  expect(after.markdown).not.toMatch(/30 days|Replacement unverified/);
});

it('requires complete reads in one vault, note and revision', () => {
  expect(complete(note, [NOTE_READ])).toBe(true);
  expect(complete(note, [{ ...NOTE_READ, truncated: true }, NOTE_READ])).toBe(true);
  expect(complete(note, [{ ...NOTE_READ, truncated: true }])).toBe(false);
  expect(complete(note, [{ ...NOTE_READ, cut: true }])).toBe(false);
  for (const loc of [
    { ...noteLoc(1, 'abc'), checksum: 'stale' },
    noteLoc(1, 'abc', 'other'),
    noteLoc(1, 'abc', VAULT, 'other.md'),
  ]) {
    expect(complete(note, [{ ...NOTE_READ, loc, truncated: true }, NOTE_READ])).toBe(false);
    expect(complete(note, [{ ...NOTE_READ, lines: [obsLine({ loc })] }])).toBe(false);
  }
});

it('preserves a rejection when an agent guesses it was reversed', () => {
  const project = buildNote([
    {
      ...NOTE_READ,
      text: [
        '- [rejected] Roll out [[Juniper]] region by region #stated',
        '- [supersedes] It might work now #hunch',
      ].join('\n'),
      lines: [
        obsLine({
          loc: noteLoc(1, 'r'),
          category: 'rejected',
          valid: { from: '2026-01-01', to: '2026-02-01' },
          superseded_by: [noteLoc(2, 'h')],
        }),
        obsLine({
          loc: noteLoc(2, 'h'),
          category: 'supersedes',
          provenance: 'hunch',
          valid: { from: '2026-02-01' },
          pointers: [{ type: 'supersedes', target: NOTE, line_id: 'r', resolved: true }],
        }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  const { markdown } = handoff(project, '2026-03-01', 'Juniper', 4096);
  expect(markdown).toMatch(/Rejected · Replacement unverified.*region by region/);
  expect(markdown).toContain('[rejected]');
  expect(markdown).toMatch(/Limited to text .*Juniper/);
  expect(markdown).not.toContain('might work');
});

it('never matches a replacement by two missing ids', () => {
  const loc = {
    vault: VAULT,
    note: NOTE,
    checksum: note.checksum,
    lines: [2, 2] as [number, number],
  };
  const project = buildNote([
    {
      ...NOTE_READ,
      text: '- [decision] Use the hall #stated\n- [supersedes] Use the park #stated',
      lines: [
        obsLine({
          loc: noteLoc(1, 'a'),
          category: 'decision',
          valid: { from: '2026-01-01' },
          superseded_by: [loc],
        }),
        obsLine({ loc, category: 'supersedes', valid: { from: '2026-02-01' } }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  expect(handoff(project, '2026-03-01', '', 4096).markdown).toMatch(
    /Decision · Replacement unverified.*hall/,
  );
});

it('does not let a guessed replacement settle a dispute or silently hide a statement', async () => {
  const valid = { from: '2026-01-01', to: '2026-02-01' };
  const superseded_by = [noteLoc(4, 'd')];
  const read: ReadResult = {
    ...NOTE_READ,
    text: [
      '- [decision] Release on Friday #stated',
      '- [contradiction] Venue closed #stated',
      '- [decision] Use the annex #stated',
      '- [supersedes] Venue reopened #hunch',
    ].join('\n'),
    lines: [
      obsLine({ loc: noteLoc(1, 'a'), category: 'decision', valid: { from: valid.from } }),
      obsLine({
        loc: noteLoc(2, 'b'),
        category: 'contradiction',
        valid,
        superseded_by,
        pointers: [{ type: 'contradicts', target: NOTE, line_id: 'a', resolved: true }],
      }),
      obsLine({ loc: noteLoc(3, 'c'), category: 'decision', valid, superseded_by }),
      obsLine({
        loc: noteLoc(4, 'd'),
        category: 'supersedes',
        provenance: 'hunch',
        valid: { from: valid.to },
        pointers: ['b', 'c'].map((line_id) => ({
          type: 'supersedes',
          target: NOTE,
          line_id,
          resolved: true,
        })),
      }),
    ],
  };
  const project = buildNote([read]);
  if (!project) throw new Error('Missing project');
  const { markdown } = handoff(project, '2026-03-01', '', 4096);
  expect(markdown).toMatch(/Disputed.*Friday/);
  expect(markdown).toMatch(/Replacement unverified.*annex/);
  expect(markdown).toMatch(/Disputed · Replacement unverified.*Venue closed/);
  expect(markdown).toMatch(/Unconfirmed.*hunch.*reopened/);
  expect(markdown).not.toContain('**Decision**');
  const past = handoff(project, '2026-12-10', '', 4096, true);
  expect(past.markdown).toMatch(/Disputed.*Friday/);
  expect(past.markdown).not.toMatch(/annex|Venue closed/);
  expect(past.report).toContain('2 replaced or outside date');
  const user = userEvent.setup();
  inspect(read);
  await user.click(await screen.findByRole('button', { name: 'Resume' }));
  expect(screen.getByLabelText('Handoff Markdown')).toHaveValue(past.markdown);
});

it('respects explicit ends and never imports a replacement from another note', () => {
  const project = buildNote([
    {
      ...NOTE_READ,
      text: '- [decision] @effective[2026-01-01,2026-03-01) Use the hall #stated',
      lines: [
        obsLine({
          loc: noteLoc(1, 'a'),
          category: 'decision',
          valid: { from: '2026-01-01', to: '2026-03-01' },
          superseded_by: [noteLoc(4, 'd', VAULT, 'outside.md')],
        }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  const draft = handoff(project, '2026-02-01', '', 4096);
  expect(draft.markdown).toContain('Replacement unverified');
  expect(draft.markdown).not.toContain('outside.md');
  expect(handoff(project, '2026-03-01', '', 4096).markdown).toBe('');
  const future = {
    ...project,
    rows: project.rows.map((row) => ({ ...row, raw: '- [decision] Use the hall #stated' })),
  };
  expect(handoff(future, '2026-02-01', '', 4096).markdown).toContain('**Decision**');
});

it('keeps objections even when their wording is filtered, and never acts on a guess', () => {
  const valid = { from: '2026-01-01' };
  const project = buildNote([
    {
      ...NOTE_READ,
      text: [
        '- [decision] Release on Friday #stated',
        '- [contradiction] The venue is closed #inferred',
        '- [todo] Force a release #inferred src:[[Private minutes]]',
        '- [next] Call the venue #stated',
      ].join('\n'),
      lines: [
        obsLine({ loc: noteLoc(1, 'a'), category: 'decision', valid }),
        obsLine({
          loc: noteLoc(2, 'b'),
          category: 'contradiction',
          provenance: 'inferred',
          valid,
          pointers: [{ type: 'contradicts', target: NOTE, line_id: 'a', resolved: true }],
        }),
        obsLine({
          loc: noteLoc(3, 'c'),
          category: 'todo',
          provenance: 'inferred',
          valid,
          sources: [{ target: 'Private minutes', resolved: false }],
        }),
        obsLine({ loc: noteLoc(4, 'd'), category: 'next' }),
      ],
    },
  ]);
  if (!project) throw new Error('Missing project');
  const { markdown } = handoff(project, '2026-12-10', 'release', 4096);
  expect(markdown).toMatch(/Disputed.*Friday/);
  expect(markdown).toMatch(/Unconfirmed.*inferred.*Force/);
  expect(markdown).toContain('source unavailable');
  expect(markdown).not.toMatch(/Next action|Private minutes|closed/);
  const all = handoff(project, '2026-12-10', '', 4096);
  expect(all.markdown).toMatch(/Needs review.*Call the venue/);
  expect(all.markdown).not.toContain('Next action');
});

it('fits whole citations including the report, or returns an empty draft with a reason', () => {
  const full = handoff(note, '2026-12-10', '45 days', 4096);
  const exact = bytes(full.markdown);
  expect(exact).toBeGreaterThan(0);
  expect(handoff(note, '2026-12-10', '45 days', exact)).toEqual(full);
  const short = handoff(note, '2026-12-10', '45 days', exact - 1);
  expect(short.markdown).toBe('');
  expect(short.report).toContain('1 over budget');
  expect(handoff(note, '2026-12-10', 'unknown subject', 4096).markdown).toBe('');
});
