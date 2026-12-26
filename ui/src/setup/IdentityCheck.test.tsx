import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Activity, Author, IdentityTrust, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { fakeClient, SESSION } from '../test/fixtures';
import '../test/views';
import { ThemeProvider } from '../theme/theme';
import {
  compareIdentities,
  distinctObservedWriters,
  IDENTITY_PROMPT,
  parseCallerObservation,
} from './identity';

const localSession: Session = {
  ...SESSION,
  mode: 'local',
  caller: { actor: 'person:alice', chain: ['person:alice'], identity_trust: 'local' },
  vaults: {
    read: ['person/alice', 'org', 'team/blue'],
    write: ['person/alice', 'org', 'team/blue'],
  },
};

const hostedSession: Session = {
  ...SESSION,
  mode: 'hosted',
  caller: { actor: 'person:alice', chain: ['person:alice'], identity_trust: 'credential' },
  vaults: { read: ['person/alice', 'org'], write: ['person/alice', 'org'] },
};

function makeStatusReport(opts: {
  chain: string[];
  identity_trust: IdentityTrust;
  owners?: Record<string, string>;
  kind?: Author['kind'];
  agent?: string;
  principal?: string;
  includeAuthor?: boolean;
}) {
  const actor = opts.chain[opts.chain.length - 1] ?? '';
  const server = {
    version: '0.2.0',
    schema: 2,
    role: 'reader',
    principal: opts.principal ?? 'acme',
    agent: opts.agent ?? actor.slice(actor.indexOf(':') + 1),
    chain: opts.chain,
    identity_trust: opts.identity_trust,
    vaults: ['org'],
    write_vaults: ['org'],
  };
  if (opts.includeAuthor === false) {
    return JSON.stringify({ server });
  }
  return JSON.stringify({
    server,
    author: {
      id: '12345678',
      kind: opts.kind ?? (actor.startsWith('person:') ? 'human' : 'ai'),
      actor,
      chain: opts.chain,
      owners: opts.owners ?? {},
      identity_trust: opts.identity_trust,
      origin: 'record',
    },
  });
}

function makeAuthor(opts: {
  actor: string;
  chain: string[];
  owners: Record<string, string>;
  identity_trust?: IdentityTrust;
}): Author {
  return {
    id: 'abcdef12',
    kind: opts.actor.startsWith('person:') ? 'human' : 'ai',
    actor: opts.actor,
    chain: opts.chain,
    owners: opts.owners,
    identity_trust: opts.identity_trust ?? 'local',
    origin: 'record',
  };
}

async function openSetup(
  session: Session = localSession,
  answers: { activity?: Activity } = {},
  initialEntry = '/setup?os=Linux&client=codex',
) {
  const api = fakeClient(answers, session);
  const router = createMemoryRouter(ROUTES, { initialEntries: [initialEntry] });
  render(
    <ThemeProvider>
      <SessionProvider client={api}>
        <RouterProvider router={router} />
      </SessionProvider>
    </ThemeProvider>,
  );
  const user = userEvent.setup();
  if (session.mode === 'local' && session.vaults.read.includes('person/alice')) {
    await user.selectOptions(await screen.findByLabelText('What did you find?'), 'matches');
  } else {
    await screen.findByRole('button', { name: 'Compare two assistant identities' });
  }
  return { user, api, answers };
}

async function pasteInto(user: ReturnType<typeof userEvent.setup>, label: string, value: string) {
  const field = screen.getByLabelText(label);
  await user.clear(field);
  await user.click(field);
  await user.paste(value);
}

describe('identity helper', () => {
  it('classifies copied configurations as same actor and distinguishes trust modes', () => {
    const localA = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const localB = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const localCmp = compareIdentities(localA, localB);
    expect(localCmp.verdict).toBe('same_actor');
    expect(localCmp.summary).toContain('copied configuration');
    expect(localCmp.guidance).toContain('Intentional shared setups are allowed');
    expect(localCmp.trustExplanation).toContain('Local trust (local)');

    const credA = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const credB = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const credCmp = compareIdentities(credA, credB);
    expect(credCmp.verdict).toBe('same_actor');
    expect(credCmp.trustExplanation).toContain('Credential-backed trust (credential)');

    const mixedCmp = compareIdentities(localA, credB);
    expect(mixedCmp.verdict).toBe('same_actor');
    expect(mixedCmp.trustExplanation).toContain('Mixed trust (credential and local)');
  });

  it('distinguishes a shared team actor acting through different chains as same actor', () => {
    const a = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:review-bot'],
        identity_trust: 'credential',
        owners: { 'agent:review-bot': 'team:platform' },
      }),
    );
    const b = parseCallerObservation(
      makeStatusReport({
        chain: ['person:bob', 'agent:review-bot'],
        identity_trust: 'credential',
        owners: { 'agent:review-bot': 'team:platform' },
      }),
    );
    const result = compareIdentities(a, b);
    expect(result.verdict).toBe('same_actor');
    expect(result.summary).toContain('different chains');
    expect(result.summary).toContain('agent:review-bot');
  });

  it('distinguishes two agents for one owner (person or team)', () => {
    const codex = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const cursor = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:cursor'],
        identity_trust: 'local',
        owners: { 'agent:cursor': 'person:alice' },
      }),
    );
    const result = compareIdentities(codex, cursor);
    expect(result.verdict).toBe('shared_owner_distinct_agents');
    expect(result.summary).toContain('person:alice');
    expect(result.summary).toContain('agent:codex');
    expect(result.summary).toContain('agent:cursor');

    const teamBotA = parseCallerObservation(
      makeStatusReport({
        chain: ['agent:bot-a'],
        identity_trust: 'credential',
        owners: { 'agent:bot-a': 'team:platform' },
      }),
    );
    const teamBotB = parseCallerObservation(
      makeStatusReport({
        chain: ['agent:bot-b'],
        identity_trust: 'credential',
        owners: { 'agent:bot-b': 'team:platform' },
      }),
    );
    const teamResult = compareIdentities(teamBotA, teamBotB);
    expect(teamResult.verdict).toBe('shared_owner_distinct_agents');
    expect(teamResult.summary).toContain('team:platform');
  });

  it('distinguishes independent principals', () => {
    const alice = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const bob = parseCallerObservation(
      makeStatusReport({
        chain: ['person:bob', 'agent:cursor'],
        identity_trust: 'credential',
        owners: { 'agent:cursor': 'person:bob' },
      }),
    );
    const result = compareIdentities(alice, bob);
    expect(result.verdict).toBe('independent_principals');
    expect(result.summary).toContain('person:alice');
    expect(result.summary).toContain('person:bob');
  });

  it('flags conflicting self-reports and rejects pasted credentials without echoing them', () => {
    const chainMismatch = parseCallerObservation(
      JSON.stringify({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        author: {
          actor: 'agent:cursor',
          chain: ['person:alice', 'agent:cursor'],
          owners: { 'agent:cursor': 'person:alice' },
          identity_trust: 'local',
          kind: 'ai',
        },
      }),
    );
    expect(chainMismatch.status).toBe('unverified');

    const trustMismatch = parseCallerObservation(
      JSON.stringify({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        author: {
          actor: 'agent:codex',
          chain: ['person:alice', 'agent:codex'],
          owners: { 'agent:codex': 'person:alice' },
          identity_trust: 'local',
          kind: 'ai',
        },
      }),
    );
    expect(trustMismatch.status).toBe('unverified');

    const ownerConflict = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:bob' },
      }),
    );
    expect(ownerConflict.status).toBe('unverified');

    const duplicateChain = parseCallerObservation(
      JSON.stringify({
        chain: ['person:alice', 'agent:codex', 'agent:codex'],
        identity_trust: 'local',
      }),
    );
    expect(duplicateChain.status).toBe('unverified');

    const secretToken = 'exg_0123456789ab_' + 'f'.repeat(64);
    const credPaste = parseCallerObservation(`Authorization: Bearer ${secretToken}`);
    expect(credPaste.status).toBe('unverified');
    if (credPaste.status === 'unverified') {
      expect(credPaste.reason).toBe('credential_pasted');
      expect(credPaste.message).not.toContain(secretToken);
      expect(credPaste.conflicts.join(' ')).not.toContain(secretToken);
    }

    // Cross-report owner conflict
    const reportA = parseCallerObservation(
      makeStatusReport({
        chain: ['agent:shared-bot'],
        identity_trust: 'credential',
        owners: { 'agent:shared-bot': 'team:alpha' },
      }),
    );
    const reportB = parseCallerObservation(
      makeStatusReport({
        chain: ['agent:shared-bot'],
        identity_trust: 'credential',
        owners: { 'agent:shared-bot': 'team:beta' },
      }),
    );
    expect(compareIdentities(reportA, reportB).verdict).toBe('unverified');

    // Cross-report organisation conflict
    const orgA = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
        principal: 'org-one',
      }),
    );
    const orgB = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:cursor'],
        identity_trust: 'local',
        owners: { 'agent:cursor': 'person:alice' },
        principal: 'org-two',
      }),
    );
    expect(compareIdentities(orgA, orgB).verdict).toBe('unverified');
  });

  it('distinguishes missing identity evidence from a negative result', () => {
    const valid = parseCallerObservation(
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    for (const missingInput of [
      '',
      'UNKNOWN',
      'NO_ACCESS',
      JSON.stringify({ chain: ['person:alice', 'agent:codex'] }),
      JSON.stringify({ server: { version: '0.2.0' } }),
      JSON.stringify({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        cut: true,
      }),
    ]) {
      const parsed = parseCallerObservation(missingInput);
      expect(parsed.status).toBe('missing');
      const cmp = compareIdentities(valid, parsed);
      expect(cmp.verdict).toBe('missing');
      expect(cmp.summary).toContain('Missing data is not a negative result');
    }

    // Two standalone agents without author.owners cannot tell shared owner vs independent principals
    const botA = parseCallerObservation(
      makeStatusReport({
        chain: ['agent:bot-a'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const botB = parseCallerObservation(
      makeStatusReport({
        chain: ['agent:bot-b'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const standaloneCmp = compareIdentities(botA, botB);
    expect(standaloneCmp.verdict).toBe('missing');
    expect(standaloneCmp.summary).toContain('author.owners was omitted');
  });

  it('deduplicates server-observed writers cleanly', () => {
    const codex = makeAuthor({
      actor: 'agent:codex',
      chain: ['person:alice', 'agent:codex'],
      owners: { 'agent:codex': 'person:alice' },
    });
    const cursor = makeAuthor({
      actor: 'agent:cursor',
      chain: ['person:alice', 'agent:cursor'],
      owners: { 'agent:cursor': 'person:alice' },
    });
    const options = distinctObservedWriters([
      {
        t: '2026-12-26T08:00:00Z',
        write_id: 's1.1',
        author: codex,
        vault: 'org',
        note: 'a.md',
        lines: [],
      },
      {
        t: '2026-12-26T08:01:00Z',
        write_id: 's1.2',
        author: codex,
        vault: 'org',
        note: 'b.md',
        lines: [],
      },
      {
        t: '2026-12-26T08:02:00Z',
        write_id: 's2.1',
        author: cursor,
        vault: 'team/blue',
        note: 'c.md',
        lines: [],
      },
    ]);
    expect(options).toHaveLength(2);
    expect(options[0]?.label).toContain('person:alice → agent:codex');
    expect(options[1]?.label).toContain('person:alice → agent:cursor');
  });
});

describe('IdentityCheck workflow in Setup', () => {
  it('compares copied config, two agents for one owner, conflicting self-reports and missing evidence while preserving both existing setup paths', async () => {
    const { user, api } = await openSetup();
    const personalPrompt = screen.getByRole<HTMLTextAreaElement>('textbox', {
      name: 'Test prompt',
    }).value;
    expect(screen.getByRole('button', { name: 'Check two assistants' })).toBeVisible();

    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    const idPrompt = screen.getByRole<HTMLTextAreaElement>('textbox', {
      name: 'Identity check prompt',
    }).value;
    expect(idPrompt).toBe(IDENTITY_PROMPT);
    await user.click(screen.getByRole('button', { name: 'Copy identity prompt' }));
    expect(await navigator.clipboard.readText()).toBe(IDENTITY_PROMPT);

    // 1. Copied configuration
    const codexReport = makeStatusReport({
      chain: ['person:alice', 'agent:codex'],
      identity_trust: 'local',
      owners: { 'agent:codex': 'person:alice' },
    });
    await pasteInto(user, 'First assistant’s identity report', codexReport);
    await pasteInto(user, 'Second assistant’s identity report', codexReport);
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Same actor');
    expect(region).toHaveTextContent('Intentional shared setups are allowed');
    expect(region).toHaveTextContent('Local trust (local)');

    // 2. Two agents for one owner
    const cursorReport = makeStatusReport({
      chain: ['person:alice', 'agent:cursor'],
      identity_trust: 'local',
      owners: { 'agent:cursor': 'person:alice' },
    });
    await pasteInto(user, 'Second assistant’s identity report', cursorReport);
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    expect(screen.getByRole('region', { name: 'Identity comparison result' })).toHaveTextContent(
      'Shared owner with distinct agents',
    );

    // 3. Conflicting self-report
    const conflicting = JSON.stringify({
      chain: ['person:alice', 'agent:codex'],
      identity_trust: 'credential',
      author: {
        actor: 'agent:cursor',
        chain: ['person:alice', 'agent:cursor'],
        owners: { 'agent:cursor': 'person:alice' },
        identity_trust: 'local',
        kind: 'ai',
      },
    });
    await pasteInto(user, 'Second assistant’s identity report', conflicting);
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    expect(screen.getByRole('region', { name: 'Identity comparison result' })).toHaveTextContent(
      'Unverified caller report',
    );

    // 4. Missing identity evidence
    await pasteInto(user, 'Second assistant’s identity report', 'UNKNOWN');
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const missingRegion = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(missingRegion).toHaveTextContent('Missing identity evidence');
    expect(missingRegion).toHaveTextContent('Missing data is not a negative result');

    // Existing personal prompt and shared check path stay undisturbed, and no unsolicited calls were made
    expect(screen.getByRole<HTMLTextAreaElement>('textbox', { name: 'Test prompt' }).value).toBe(
      personalPrompt,
    );
    expect(screen.getByRole('button', { name: 'Check two assistants' })).toBeVisible();
    expect(api.calls.filter((call) => call.tool !== 'review')).toEqual([]);
  });

  it('works on hosted servers with credential-backed trust while keeping local commands hidden', async () => {
    const { user } = await openSetup(hostedSession, {}, '/setup');
    expect(screen.getByText(/shared server/)).toBeVisible();
    expect(screen.queryByLabelText('Operating system')).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    await pasteInto(
      user,
      'First assistant’s identity report',
      makeStatusReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    await pasteInto(
      user,
      'Second assistant’s identity report',
      makeStatusReport({
        chain: ['person:bob', 'agent:cursor'],
        identity_trust: 'credential',
        owners: { 'agent:cursor': 'person:bob' },
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Independent principals');
    expect(region).toHaveTextContent('Credential-backed trust (credential)');
  });

  it('loads server-observed writers within read access, handles empty/error states, and cancels cleanly', async () => {
    const codex = makeAuthor({
      actor: 'agent:codex',
      chain: ['person:alice', 'agent:codex'],
      owners: { 'agent:codex': 'person:alice' },
      identity_trust: 'credential',
    });
    const cursor = makeAuthor({
      actor: 'agent:cursor',
      chain: ['person:alice', 'agent:cursor'],
      owners: { 'agent:cursor': 'person:alice' },
      identity_trust: 'credential',
    });
    const { user, api, answers } = await openSetup(
      hostedSession,
      { activity: { writes: [], more: false } },
      '/setup',
    );
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));

    // Empty activity is missing data, not a negative result
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    expect(await screen.findByText(/No recorded assistant writes found/)).toBeVisible();

    // Error state stays outside aria-live
    vi.spyOn(api, 'get').mockRejectedValueOnce(
      new ApiError(500, 'internal', 'Activity unavailable'),
    );
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Activity unavailable');
    expect(alert.closest('[aria-live]')).toBeNull();

    // Load two observed writers and compare them as server-observed
    answers.activity = {
      writes: [
        {
          t: '2026-12-26T08:00:00Z',
          write_id: 's1.1',
          author: codex,
          vault: 'org',
          note: 'a.md',
          lines: [],
        },
        {
          t: '2026-12-26T08:01:00Z',
          write_id: 's2.1',
          author: cursor,
          vault: 'org',
          note: 'b.md',
          lines: [],
        },
      ],
      more: false,
    };
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    const firstSelect = await screen.findByLabelText<HTMLSelectElement>(
      'Use observed writer for first assistant',
    );
    const secondSelect = screen.getByLabelText<HTMLSelectElement>(
      'Use observed writer for second assistant',
    );
    await user.selectOptions(firstSelect, firstSelect.options[1]?.value ?? '');
    await user.selectOptions(secondSelect, secondSelect.options[2]?.value ?? '');
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Shared owner with distinct agents');
    expect(region).toHaveTextContent('read directly from this server');

    // Editing a populated slot reverts it to self-reported paste
    await user.type(screen.getByLabelText('First assistant’s identity report'), ' ');
    expect(firstSelect).toHaveValue('');
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    expect(screen.getByRole('region', { name: 'Identity comparison result' })).toHaveTextContent(
      'One observation was read directly from this server',
    );

    // Pending load is aborted on Cancel comparison
    const pending = vi.spyOn(api, 'get');
    pending.mockClear();
    pending.mockImplementationOnce(() => new Promise(() => {}));
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    const signal = pending.mock.calls[0]?.[2]?.signal;
    expect(signal).toBeDefined();
    expect(signal?.aborted).toBe(false);
    await user.click(screen.getByRole('button', { name: 'Cancel comparison' }));
    expect(signal?.aborted).toBe(true);
    expect(screen.queryByLabelText('Identity check prompt')).toBeNull();
  });

  it('handles not_indexed when loading observed writers without treating it as a negative result', async () => {
    const { user, api } = await openSetup(hostedSession, {}, '/setup');
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    vi.spyOn(api, 'get').mockRejectedValueOnce(
      new ApiError(409, 'not_indexed', 'Index still building'),
    );
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    expect(await screen.findByText(/vault index is not ready/i)).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});
