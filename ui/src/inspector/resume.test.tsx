import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { expect, it } from 'vitest';

import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { buildNote } from '../provenance';
import { NOTE, NOTE_READ, VAULT, noteLoc, obsLine, scriptedClient } from '../provenance/testing';
import { SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { bytes, complete, handoff } from './resume';

it('lets a read-only client edit and copy just the displayed handoff', async () => {
  const user = userEvent.setup();
  const client = scriptedClient(() => NOTE_READ);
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

it('requires complete reads in one vault, note and revision', () => {
  expect(complete(note, [NOTE_READ])).toBe(true);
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
