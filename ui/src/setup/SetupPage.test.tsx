import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { ReadResult, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { fakeClient, SESSION } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';

const local = { ...SESSION, vaults: { read: ['person/alice'], write: ['person/alice'] } };

function open(session: Session = local) {
  const answers: { read?: ReadResult } = {};
  const api = fakeClient(answers, session);
  const router = createMemoryRouter(ROUTES, { initialEntries: ['/setup'] });
  render(
    <ThemeProvider>
      <SessionProvider client={api}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  return { user: userEvent.setup(), api, answers };
}

it('offers one client and keeps missing clients and other roots out of registration', async () => {
  const { user } = open();
  await user.selectOptions(await screen.findByLabelText('Operating system'), 'Linux');
  await user.click(screen.getByRole('radio', { name: /Codex/ }));
  expect(screen.getByText('codex mcp get exograph')).toBeVisible();
  const registration = screen.getByLabelText('What did you find?');
  for (const state of ['missing', 'different']) {
    await user.selectOptions(registration, state);
    expect(screen.queryByText(/exograph init/)).toBeNull();
    expect(screen.queryByText(/mcp remove/)).toBeNull();
    expect(screen.queryByLabelText('Test prompt')).toBeNull();
  }
  await user.selectOptions(registration, 'new');
  expect(screen.getByText(/exograph init/)).toHaveTextContent('--name alice --client codex');
  expect(screen.getByText('codex mcp remove exograph')).toBeInTheDocument();
  expect(screen.queryByText(/--client claude-code/)).toBeNull();
  await user.selectOptions(registration, 'matches');
  expect(screen.queryByText(/exograph init/)).toBeNull();
  await user.click(screen.getByText('Undo this registration'));
  expect(screen.getByText('codex mcp remove exograph')).toBeVisible();
});

it('distinguishes tested, manual, unverified and unavailable combinations', async () => {
  const { user } = open();
  const os = await screen.findByLabelText('Operating system');
  await user.selectOptions(os, 'Linux');
  await user.click(screen.getByRole('radio', { name: /Claude Code.*Tested/ }));
  await user.selectOptions(screen.getByLabelText('What did you find?'), 'new');
  expect(screen.getByText(/exograph init/)).toHaveTextContent('--client claude-code');
  expect(screen.getByText('claude mcp remove --scope user exograph')).toBeInTheDocument();
  await user.click(screen.getByRole('radio', { name: /Claude Desktop.*Unverified/ }));
  expect(screen.queryByLabelText('Test prompt')).toBeNull();
  await user.selectOptions(os, 'macOS');
  expect(screen.getByRole('radio', { name: /Codex.*Unverified/ })).toBeVisible();
  expect(screen.getByText(/claude_desktop_config.json/)).toBeVisible();
  await user.click(screen.getByRole('radio', { name: /Cursor.*Manual/ }));
  expect(screen.getByText(/project directory/)).toBeVisible();
  await user.selectOptions(screen.getByLabelText('What did you find?'), 'new');
  expect(screen.getByText(/back up the file in your home directory/)).toBeVisible();
  expect(screen.getByText(/"command"/)).toHaveTextContent(
    '"--as","agent:cursor","--for","person:alice"',
  );
  expect(screen.queryByText(/exograph init/)).toBeNull();
  await user.selectOptions(os, 'Windows');
  expect(screen.getAllByText('Unverified · setup unavailable')).toHaveLength(4);
  expect(screen.getByText(/supports Linux and macOS only/)).toBeVisible();
  expect(screen.queryByLabelText('Test prompt')).toBeNull();
});

it.each(['read', 'write'])('requires %s access to the personal vault', async (access) => {
  open({ ...local, vaults: { ...local.vaults, [access]: ['org'] } });
  expect(await screen.findByText(/personal vault to test/)).toBeVisible();
  expect(screen.queryByLabelText('Operating system')).toBeNull();
});

it('keeps local commands off shared servers', async () => {
  open({ ...local, mode: 'hosted' });
  expect(await screen.findByText(/shared server/)).toBeVisible();
  expect(screen.queryByLabelText('Operating system')).toBeNull();
});

it('checks the copied decision against the real writer and destination, with no UI write', async () => {
  const { user, api, answers } = open();
  await user.selectOptions(await screen.findByLabelText('Operating system'), 'Linux');
  await user.click(screen.getByRole('radio', { name: /Codex/ }));
  await user.selectOptions(screen.getByLabelText('What did you find?'), 'matches');
  const prompt = screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Test prompt' }).value;
  const test = JSON.parse(prompt.slice(prompt.indexOf('{'), prompt.lastIndexOf('}') + 1)) as {
    vault: string;
    note: string;
    observations: [{ text: string }];
  };
  await user.click(screen.getByRole('button', { name: 'Copy prompt' }));
  expect(await navigator.clipboard.readText()).toBe(prompt);
  vi.spyOn(navigator.clipboard, 'writeText').mockRejectedValueOnce(new Error('denied'));
  await user.click(screen.getByRole('button', { name: 'Copy prompt' }));
  expect(await screen.findByText(/copy it by hand/)).toBeVisible();

  const check = screen.getByRole('button', { name: 'Check saved note' });
  const loc = { vault: 'person/alice', note: test.note, checksum: 'sum', line_id: 'abc' };
  const text = `- [decision] ${test.observations[0].text} #stated (by:codex@12345678 2026-12-23) (unsourced - owner fiat, setup chat) (2026-12-23)`;
  const author = {
    id: '12345678',
    kind: 'ai',
    origin: 'record',
    identity_trust: 'local',
    owners: {},
  } as const;
  function answer(actor = 'agent:codex', person = 'person:alice', vault = test.vault, body = text) {
    answers.read = {
      loc: { ...loc, vault },
      text: body,
      truncated: false,
      lines: [
        {
          loc: { ...loc, vault, lines: [1, 1] },
          author: { ...author, actor, chain: [person, actor] },
          category: 'decision',
          provenance: 'stated',
          write_id: 'session.1',
          sources: [],
          anchors: [],
          pointers: [],
        },
      ],
    };
    const line = answers.read.lines?.[0];
    if (!line) throw new Error('missing observation fixture');
    return line;
  }
  vi.spyOn(api, 'call')
    .mockRejectedValueOnce(new ApiError(500, 'internal', 'Read failed'))
    .mockRejectedValueOnce(new ApiError(409, 'not_indexed', 'No catalog'));
  await user.click(check);
  expect(await screen.findByRole('alert')).toHaveTextContent('Read failed');
  expect(screen.getByRole('alert')).toHaveTextContent('internal');
  expect(screen.getByRole('alert').closest('[aria-live]')).toBeNull();
  expect(screen.getByRole('button', { name: 'Try again' })).toBe(check);
  await user.keyboard('{Enter}');
  expect(await screen.findByText(/index is not ready/)).toBeVisible();
  expect(check).toHaveFocus();
  answer('agent:cursor');
  await user.click(check);
  expect(await screen.findByText(/Unverified.*agent:codex/)).toBeVisible();
  expect(screen.getByRole('region', { name: 'Saved note' })).toHaveTextContent('agent:cursor');
  answer('agent:codex', 'person:bob');
  await user.click(check);
  expect(await screen.findByText(/person:bob/)).toBeVisible();
  expect(screen.queryByText('Connection verified')).toBeNull();
  answer('agent:codex', 'person:alice', 'org');
  await user.click(check);
  expect(await screen.findByText(/No matching line/)).toBeVisible();
  answer(
    'agent:codex',
    'person:alice',
    test.vault,
    text.replace(test.observations[0].text, 'stale'),
  );
  await user.click(check);
  expect(await screen.findByText(/No matching line/)).toBeVisible();
  answer().author.kind = 'human';
  await user.click(check);
  expect(await screen.findByText(/Unverified.*agent:codex/)).toBeVisible();
  answer().author.chain.push('agent:cursor');
  await user.click(check);
  expect(await screen.findByText(/agent:codex → agent:cursor/)).toBeVisible();
  expect(screen.queryByText('Connection verified')).toBeNull();
  delete answer().write_id;
  await user.click(check);
  expect(await screen.findByText(/Waiting for the index/)).toBeVisible();
  expect(screen.queryByText('Connection verified')).toBeNull();
  expect(screen.queryByText('Open in Inspector')).toBeNull();
  answer();
  await user.click(check);
  expect(await screen.findByText('Connection verified')).toBeVisible();
  expect(api.calls.filter((call) => call.tool !== 'review')).toEqual(
    Array.from({ length: 8 }, () => ({
      tool: 'read',
      args: { vault: test.vault, note: test.note, verbosity: 'detailed' },
    })),
  );
  await user.click(screen.getByRole('radio', { name: /Claude Code/ }));
  expect(screen.queryByText('Connection verified')).toBeNull();
  expect(screen.queryByLabelText('Test prompt')).toBeNull();
});
