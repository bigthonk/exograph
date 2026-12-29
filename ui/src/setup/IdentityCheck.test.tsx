import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import { ApiError } from '../api/client';
import type { Activity, ActivityWrite, Author, IdentityTrust, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import { SessionProvider } from '../app/session';
import { fakeClient, SESSION } from '../test/fixtures';
import '../test/views';
import { ThemeProvider } from '../theme/theme';
import {
  compareIdentities,
  describeOwners,
  distinctObservedWriters,
  IDENTITY_PROMPT,
  looksLikeCredential,
  parseCallerObservation,
  type ObservedWriterOption,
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
  vaults: {
    read: ['person/alice', 'org', 'team/blue'],
    write: ['person/alice', 'org', 'team/blue'],
  },
};

// Matches the exact projected JSON shape requested by IDENTITY_PROMPT.
function makePromptReport(opts: {
  chain: string[];
  identity_trust: IdentityTrust;
  owners?: Record<string, string>;
  kind?: Author['kind'];
  origin?: Author['origin'];
  agent?: string;
  principal?: string;
  includeAuthor?: boolean;
}) {
  const actor = opts.chain[opts.chain.length - 1] ?? '';
  const server = {
    principal: opts.principal ?? 'acme',
    agent: opts.agent ?? actor.slice(actor.indexOf(':') + 1),
    chain: opts.chain,
    identity_trust: opts.identity_trust,
  };
  if (opts.includeAuthor === false) {
    return JSON.stringify({ server });
  }
  return JSON.stringify({
    server,
    author: {
      actor,
      chain: opts.chain,
      owners: opts.owners ?? {},
      identity_trust: opts.identity_trust,
      kind: opts.kind ?? (actor.startsWith('person:') ? 'human' : 'ai'),
      origin: opts.origin ?? 'record',
    },
  });
}

function makeAuthor(opts: {
  actor: string;
  chain: string[];
  owners: Record<string, string>;
  identity_trust?: IdentityTrust;
  kind?: Author['kind'];
  origin?: Author['origin'];
  cut?: true;
}): Author {
  return {
    id: 'abcdef12',
    kind: opts.kind ?? (opts.actor.startsWith('person:') ? 'human' : 'ai'),
    actor: opts.actor,
    chain: opts.chain,
    owners: opts.owners,
    identity_trust: opts.identity_trust ?? 'local',
    origin: opts.origin ?? 'record',
    ...(opts.cut ? { cut: true as const } : {}),
  };
}

function makeWrite(author: Author, vault: string, write_id: string): ActivityWrite {
  return { t: '2026-12-26T08:00:00Z', write_id, author, vault, note: `${write_id}.md`, lines: [] };
}

function parseObserved(option: ObservedWriterOption) {
  return parseCallerObservation(
    option.payload,
    'observed',
    `Server-observed write in ${option.vault}`,
    option.key,
    option.identityKey,
  );
}

// A made-up token, and the ways JSON can spell it without the text containing it.
const MADE_UP_TOKEN = 'exg_0123456789ab_' + 'f'.repeat(64);
const ESCAPED_TOKENS = {
  'first underscore': MADE_UP_TOKEN.replace('_', '\\u005f'),
  'both underscores, upper-case hex': MADE_UP_TOKEN.replaceAll('_', '\\u005F'),
  'first letter': MADE_UP_TOKEN.replace('e', '\\u0065'),
  'every character': Array.from(
    MADE_UP_TOKEN,
    (ch) => `\\u${ch.charCodeAt(0).toString(16).padStart(4, '0')}`,
  ).join(''),
  'escaped twice, as JSON kept in a string': MADE_UP_TOKEN.replace('_', '\\\\u005f'),
};

function reportWithText(field: 'harness' | 'model', place: 'top' | 'author', text: string) {
  const chain = '["person:alice","agent:codex"]';
  return place === 'top'
    ? `{"chain":${chain},"identity_trust":"local","${field}":"${text}"}`
    : `{"server":{"chain":${chain},"identity_trust":"local"},"author":{"actor":"agent:codex","chain":${chain},"owners":{"agent:codex":"person:alice"},"identity_trust":"local","kind":"ai","origin":"record","${field}":"${text}"}}`;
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
  it('classifies copied configurations as same actor and distinguishes trust modes and hosted remediation', () => {
    const localA = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const localB = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const localCmp = compareIdentities(localA, localB, { hasSharedCheck: true });
    expect(localCmp.verdict).toBe('same_actor');
    expect(localCmp.summary).toContain('copied configuration');
    expect(localCmp.guidance).toContain('Intentional shared setups are allowed');
    expect(localCmp.guidance).toContain('--as agent identity');
    expect(localCmp.trustExplanation).toContain('Local trust (local)');

    const credA = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const credB = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const credCmp = compareIdentities(credA, credB, {
      hasSharedCheck: false,
      sessionMode: 'hosted',
    });
    expect(credCmp.verdict).toBe('same_actor');
    expect(credCmp.trustExplanation).toContain('Reported credential-backed trust (credential)');
    expect(credCmp.guidance).toContain('credential bound to a distinct agent identity');
    expect(credCmp.limitations).not.toContain('Check two assistants');

    // Mixed-trust remediation targets each side accurately in both orderings
    const mixedLocalFirst = compareIdentities(localA, credB);
    expect(mixedLocalFirst.verdict).toBe('same_actor');
    expect(mixedLocalFirst.trustExplanation).toContain('Mixed trust (credential and local)');
    expect(mixedLocalFirst.guidance).toContain('first assistant’s local MCP launch settings');
    expect(mixedLocalFirst.guidance).toContain('for the second assistant');

    const mixedCredFirst = compareIdentities(credA, localB);
    expect(mixedCredFirst.verdict).toBe('same_actor');
    expect(mixedCredFirst.guidance).toContain('second assistant’s local MCP launch settings');
    expect(mixedCredFirst.guidance).toContain('for the first assistant');
  });

  it('distinguishes a shared team actor acting through different chains as same actor', () => {
    const a = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:review-bot'],
        identity_trust: 'credential',
        owners: { 'agent:review-bot': 'team:platform' },
      }),
    );
    const b = parseCallerObservation(
      makePromptReport({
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

  it('distinguishes two agents for one owner (person or team) and separates shared principal from different recorded owners', () => {
    const codex = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const cursor = parseCallerObservation(
      makePromptReport({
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
      makePromptReport({
        chain: ['agent:bot-a'],
        identity_trust: 'credential',
        owners: { 'agent:bot-a': 'team:platform' },
      }),
    );
    const teamBotB = parseCallerObservation(
      makePromptReport({
        chain: ['agent:bot-b'],
        identity_trust: 'credential',
        owners: { 'agent:bot-b': 'team:platform' },
      }),
    );
    const teamResult = compareIdentities(teamBotA, teamBotB);
    expect(teamResult.verdict).toBe('shared_owner_distinct_agents');
    expect(teamResult.summary).toContain('team:platform');

    // Shared delegated principal (person:alice), but explicitly different recorded owners
    const review = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:review'],
        identity_trust: 'credential',
        owners: { 'agent:review': 'team:platform' },
      }),
    );
    const deploy = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:deploy'],
        identity_trust: 'credential',
        owners: { 'agent:deploy': 'team:operations' },
      }),
    );
    const diffOwners = compareIdentities(review, deploy);
    expect(diffOwners.verdict).toBe('shared_principal_distinct_owners');
    expect(diffOwners.summary).toContain('person:alice');
    expect(diffOwners.summary).toContain('team:platform');
    expect(diffOwners.summary).toContain('team:operations');
    expect(diffOwners.summary).not.toContain('same recorded owner');

    // Person direct vs person-owned agent (not two agents)
    const aliceDirect = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice'],
        identity_trust: 'credential',
        owners: {},
      }),
    );
    const personAndAgent = compareIdentities(aliceDirect, codex);
    expect(personAndAgent.verdict).toBe('shared_owner_distinct_agents');
    expect(personAndAgent.headline).toBe('Shared owner (person and owned agent)');
    expect(personAndAgent.summary).not.toContain('Distinct agents');

    // Person direct vs team-owned agent
    const personAndTeamAgent = compareIdentities(aliceDirect, review);
    expect(personAndTeamAgent.verdict).toBe('shared_principal_distinct_owners');
    expect(personAndTeamAgent.headline).toBe(
      'Shared principal (person direct and team-owned agent)',
    );
    expect(personAndTeamAgent.summary).toContain('team:platform');
  });

  it('qualifies write attribution when status.author is omitted (e.g. non-writing caller)', () => {
    const readOnlyA = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:observer'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const readOnlyB = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:observer'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const same = compareIdentities(readOnlyA, readOnlyB);
    expect(same.verdict).toBe('same_actor');
    expect(same.guidance).not.toContain('writes from both clients will share');
    expect(same.notes.join(' ')).toContain('not write permission or write attribution');

    const otherReadOnly = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:auditor'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const missingOwners = compareIdentities(readOnlyA, otherReadOnly);
    expect(missingOwners.verdict).toBe('missing');
    expect(missingOwners.guidance).toContain('exograph.toml');

    // Empty author: {} or author.owners: {} for an agent must not establish write attribution
    const emptyAuthorReport = JSON.stringify({
      server: {
        agent: 'observer',
        chain: ['person:alice', 'agent:observer'],
        identity_trust: 'credential',
      },
      author: {},
    });
    const emptyAuthorSame = compareIdentities(
      parseCallerObservation(emptyAuthorReport),
      parseCallerObservation(emptyAuthorReport),
    );
    expect(emptyAuthorSame.verdict).toBe('same_actor');
    expect(emptyAuthorSame.guidance).not.toContain('writes from both clients will share');
    expect(emptyAuthorSame.notes.join(' ')).toContain('not write permission or write attribution');

    const missingAgentOwnerAuthor = JSON.stringify({
      server: {
        agent: 'codex',
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
      },
      author: {
        actor: 'agent:codex',
        chain: ['person:alice', 'agent:codex'],
        owners: {},
        identity_trust: 'credential',
        kind: 'ai',
        origin: 'record',
      },
    });
    const missingOwnerSame = compareIdentities(
      parseCallerObservation(missingAgentOwnerAuthor),
      parseCallerObservation(missingAgentOwnerAuthor),
    );
    expect(missingOwnerSame.verdict).toBe('same_actor');
    expect(missingOwnerSame.guidance).not.toContain('writes from both clients will share');
    expect(missingOwnerSame.notes.join(' ')).toContain('not write permission or write attribution');

    // Partial author records (owners only, no kind/origin) in distinct-agent branches qualify write attribution
    const partialOwnerA = parseCallerObservation(
      JSON.stringify({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        author: { owners: { 'agent:codex': 'person:alice' } },
      }),
    );
    const partialOwnerB = parseCallerObservation(
      JSON.stringify({
        chain: ['person:alice', 'agent:cursor'],
        identity_trust: 'credential',
        author: { owners: { 'agent:cursor': 'person:alice' } },
      }),
    );
    const partialDistinct = compareIdentities(partialOwnerA, partialOwnerB);
    expect(partialDistinct.verdict).toBe('shared_owner_distinct_agents');
    expect(partialDistinct.guidance).toContain('write permission was not established');
    expect(partialDistinct.notes.join(' ')).toContain('not write permission or write attribution');

    // Missing ownership for person vs agent must not call them "the agents"
    const personOnly = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const personVsAgentMissing = compareIdentities(personOnly, readOnlyA);
    expect(personVsAgentMissing.verdict).toBe('missing');
    expect(personVsAgentMissing.summary).not.toContain('the agents');
    expect(personVsAgentMissing.summary).toContain('person:alice owns agent:observer');
  });

  it('distinguishes independent principals when recorded owners are established', () => {
    const alice = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    const bob = parseCallerObservation(
      makePromptReport({
        chain: ['person:bob', 'agent:cursor'],
        identity_trust: 'credential',
        owners: { 'agent:cursor': 'person:bob' },
      }),
    );
    const result = compareIdentities(alice, bob);
    expect(result.verdict).toBe('independent_principals');
    expect(result.summary).toContain('person:alice');
    expect(result.summary).toContain('person:bob');

    // Solo people have no agent owners to omit
    const personA = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const personB = parseCallerObservation(
      makePromptReport({
        chain: ['person:bob'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    expect(compareIdentities(personA, personB).verdict).toBe('independent_principals');
  });

  it('flags conflicting self-reports including top-level vs author owners, implicit origin, and server.principal mismatches', () => {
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

    const ownersMismatch = parseCallerObservation(
      JSON.stringify({
        chain: ['agent:bot'],
        identity_trust: 'credential',
        owners: { 'agent:bot': 'team:red' },
        author: {
          owners: { 'agent:bot': 'team:blue' },
        },
      }),
    );
    expect(ownersMismatch.status).toBe('unverified');

    const implicitAuthor = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
        origin: 'implicit',
      }),
    );
    expect(implicitAuthor.status).toBe('unverified');

    const ownerConflict = parseCallerObservation(
      makePromptReport({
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
      makePromptReport({
        chain: ['agent:shared-bot'],
        identity_trust: 'credential',
        owners: { 'agent:shared-bot': 'team:alpha' },
      }),
    );
    const reportB = parseCallerObservation(
      makePromptReport({
        chain: ['agent:shared-bot'],
        identity_trust: 'credential',
        owners: { 'agent:shared-bot': 'team:beta' },
      }),
    );
    expect(compareIdentities(reportA, reportB).verdict).toBe('unverified');

    // Cross-report Contract 7.3 contradiction: personally owned agent acting for another person (even if second omits owners)
    const aliceBot = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:bot'],
        identity_trust: 'credential',
        owners: { 'agent:bot': 'person:alice' },
      }),
    );
    const bobBotNoOwners = parseCallerObservation(
      makePromptReport({
        chain: ['person:bob', 'agent:bot'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const crossPersonConflict = compareIdentities(aliceBot, bobBotNoOwners);
    expect(crossPersonConflict.verdict).toBe('unverified');
    expect(crossPersonConflict.notes.join(' ')).toContain('cannot act for person:bob');

    // Credential pasted adjacent to alphanumeric text without word boundary is still rejected without echoing
    const adjacentCred = parseCallerObservation(
      `{"server":{"agent":"codex${secretToken}","chain":["person:alice","agent:codex"],"identity_trust":"credential"}}`,
    );
    expect(adjacentCred.status).toBe('unverified');
    if (adjacentCred.status === 'unverified') {
      expect(adjacentCred.reason).toBe('credential_pasted');
      expect(adjacentCred.message).not.toContain(secretToken);
      expect(adjacentCred.conflicts.join(' ')).not.toContain(secretToken);
    }

    // Raw JSON with duplicate property names is rejected before JSON.parse drops earlier keys
    const dupChainRaw =
      '{"server":{"chain":["person:bob"],"chain":["person:alice"],"identity_trust":"local"}}';
    expect(parseCallerObservation(dupChainRaw).status).toBe('unverified');
    const dupOwnerRaw =
      '{"chain":["person:alice","agent:codex"],"identity_trust":"local","author":{"actor":"agent:codex","chain":["person:alice","agent:codex"],"owners":{"agent:codex":"person:bob","agent:codex":"person:alice"},"identity_trust":"local","kind":"ai","origin":"record"}}';
    expect(parseCallerObservation(dupOwnerRaw).status).toBe('unverified');
    const dupEscapedRaw =
      '{"chain":["person:bob"],"\\u0063hain":["person:alice"],"identity_trust":"local"}';
    expect(parseCallerObservation(dupEscapedRaw).status).toBe('unverified');

    // Deeply nested valid JSON returns a controlled unverified result without stack overflow
    const deepJson = '{"extra":' + '['.repeat(50_000) + '0' + ']'.repeat(50_000) + '}';
    const deepResult = parseCallerObservation(deepJson);
    expect(deepResult.status).toBe('unverified');
    if (deepResult.status === 'unverified') {
      expect(deepResult.message).toContain('nested too deeply');
    }

    // Cross-report organisation conflict preserved by prompt shape
    const orgA = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
        principal: 'org-one',
      }),
    );
    const orgB = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
        principal: 'org-two',
      }),
    );
    expect(compareIdentities(orgA, orgB).verdict).toBe('unverified');
  });

  it('distinguishes missing identity and ownership evidence from negative or independence verdicts', () => {
    const valid = parseCallerObservation(
      makePromptReport({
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

    // Different principals with agents but missing author.owners cannot rule out shared team ownership
    const aliceAgentNoOwners = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:a'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const bobAgentNoOwners = parseCallerObservation(
      makePromptReport({
        chain: ['person:bob', 'agent:b'],
        identity_trust: 'credential',
        includeAuthor: false,
      }),
    );
    const missingOwnersCmp = compareIdentities(aliceAgentNoOwners, bobAgentNoOwners);
    expect(missingOwnersCmp.verdict).toBe('missing');
    expect(missingOwnersCmp.summary).toContain('different principals');
    expect(missingOwnersCmp.summary).toContain('author.owners was omitted');

    // One server-observed record + UNKNOWN must not claim both sides were observed
    const observedOne = parseCallerObservation(
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
      'observed',
      'Server-observed write in org',
      'obs-1',
    );
    const partialObserved = compareIdentities(observedOne, parseCallerObservation('UNKNOWN'));
    expect(partialObserved.verdict).toBe('missing');
    expect(partialObserved.evidenceExplanation).not.toContain('Both observations');
    expect(partialObserved.evidenceExplanation).toContain('Only one side');

    // Incomplete observations must never assert that the server authenticated each reported chain
    const trustOnly = parseCallerObservation('{"identity_trust":"credential"}');
    const chainOnly = parseCallerObservation('{"chain":["person:alice"]}');
    const incompletePair = compareIdentities(trustOnly, chainOnly);
    expect(incompletePair.verdict).toBe('missing');
    expect(incompletePair.trustExplanation).not.toContain('authenticated each reported chain');
  });

  it('filters human, truncated, and implicit writes and deduplicates assistant writers', () => {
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
    const human = makeAuthor({
      actor: 'person:alice',
      chain: ['person:alice'],
      owners: {},
      kind: 'human',
    });
    const truncated = makeAuthor({
      actor: 'agent:truncated',
      chain: ['person:alice', 'agent:truncated'],
      owners: { 'agent:truncated': 'person:alice' },
      cut: true,
    });
    const implicit = makeAuthor({
      actor: 'agent:legacy',
      chain: ['person:alice', 'agent:legacy'],
      owners: { 'agent:legacy': 'person:alice' },
      origin: 'implicit',
    });

    const summary = distinctObservedWriters([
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
      {
        t: '2026-12-26T08:03:00Z',
        write_id: 's3.1',
        author: human,
        vault: 'org',
        note: 'd.md',
        lines: [],
      },
      {
        t: '2026-12-26T08:04:00Z',
        write_id: 's4.1',
        author: truncated,
        vault: 'org',
        note: 'e.md',
        lines: [],
      },
      {
        t: '2026-12-26T08:05:00Z',
        write_id: 's5.1',
        author: implicit,
        vault: 'org',
        note: 'f.md',
        lines: [],
      },
    ]);
    expect(summary.inspected).toBe(6);
    expect(summary.skippedNonAssistant).toBe(1);
    expect(summary.skippedTruncated).toBe(1);
    expect(summary.skippedImplicit).toBe(1);
    expect(summary.options).toHaveLength(2);
    expect(summary.distinctIdentities).toBe(2);
    expect(summary.options[0]?.label).toContain('person:alice → agent:codex');
    expect(summary.options[1]?.label).toContain('person:alice → agent:cursor');

    // Same writer across two vaults and across local vs credential trust counts as 1 distinct
    // identity, and the entire retained option omits optional harness/model metadata
    const secretToken = 'exg_0123456789ab_' + 'f'.repeat(64);
    const codexWithHarness: Author = { ...codex, harness: secretToken };
    const codexCredential: Author = { ...codexWithHarness, identity_trust: 'credential' };
    const crossVault = distinctObservedWriters([
      {
        t: '2026-12-26T08:00:00Z',
        write_id: 's1.1',
        author: codexWithHarness,
        vault: 'org',
        note: 'a.md',
        lines: [],
      },
      {
        t: '2026-12-26T08:01:00Z',
        write_id: 's1.2',
        author: codexCredential,
        vault: 'team/blue',
        note: 'b.md',
        lines: [],
      },
    ]);
    expect(crossVault.options).toHaveLength(2);
    expect(crossVault.distinctIdentities).toBe(1);
    expect(JSON.stringify(crossVault.options)).not.toContain(secretToken);

    // Selecting both cross-trust historical entries for the same writer identity returns missing
    const optA = crossVault.options[0];
    const optB = crossVault.options[1];
    expect(optA).toBeDefined();
    expect(optB).toBeDefined();
    if (optA && optB) {
      const crossTrustHistorical = compareIdentities(
        parseCallerObservation(
          optA.payload,
          'observed',
          `Server-observed write in ${optA.vault}`,
          optA.key,
          optA.identityKey,
        ),
        parseCallerObservation(
          optB.payload,
          'observed',
          `Server-observed write in ${optB.vault}`,
          optB.key,
          optB.identityKey,
        ),
      );
      expect(crossTrustHistorical.verdict).toBe('missing');
      expect(crossTrustHistorical.summary).toContain('Multiple historical writes by one identity');
    }
  });

  it('describes one credential-backed record selected twice as one record, with no claim about two writes', () => {
    for (const [trust, sessionMode, trustExplanation, visibility] of [
      [
        'credential',
        'hosted',
        'Credential-backed trust (credential): the one selected historical write was recorded on this server with credential-backed trust, meaning the hosted server authenticated that write’s chain from a bearer credential checked on every request. A recorded author does not identify which credential ID was used or which app holds the token.',
        'confirm both clients point to the same server URL and can read the same shared vault (org or team)',
      ],
      [
        'local',
        'local',
        'Local trust (local): the one selected historical write was recorded over local stdio, where the server applies --as and --for from launch settings. It does not authenticate the caller or prove which application ran.',
        'compare each client’s absolute --root path and verify both can read the same shared vault (org or team)',
      ],
    ] as const) {
      const author = makeAuthor({
        actor: 'agent:codex',
        chain: ['person:alice', 'agent:codex'],
        owners: { 'agent:codex': 'person:alice' },
        identity_trust: trust,
      });
      const [option] = distinctObservedWriters([makeWrite(author, 'org', 's1.1')]).options;
      if (!option) throw new Error('the write was not kept');
      const { first, second, ...result } = compareIdentities(
        parseObserved(option),
        parseObserved(option),
        { sessionMode },
      );
      expect(result).toEqual({
        verdict: 'missing',
        headline: 'Missing identity evidence',
        summary:
          'The same server-observed writer entry was selected for both assistants. One historical writer record cannot establish what a second client configuration uses; missing second-client evidence is not a negative result.',
        guidance:
          'Select a second distinct recorded writer, or paste a read-only status reply from the second assistant.',
        notes: [`Selected recorded identity: person:alice → agent:codex (${trust}).`],
        trustExplanation,
        evidenceExplanation:
          'The same historical write record from this server was selected for both assistants, so only one server-observed record is present and no second configuration was observed.',
        limitations: `This check compares reported or recorded caller identities only. It does not prove shared root visibility (${visibility}), does not block intentional shared setups, and cannot tell two separate credentials for the same chain apart from one copied token; audit issued credentials with exograph credential list on the host alongside each client’s configuration.`,
      });
      expect(first).toEqual(second);
      expect(JSON.stringify(result)).not.toMatch(
        /both (historical )?writes|each write|two (historical )?writes|writes were/i,
      );
    }

    // Two entries of two writers are two writes, and the wording for them stays.
    const [codex, cursor] = distinctObservedWriters(
      ['codex', 'cursor'].map((name) =>
        makeWrite(
          makeAuthor({
            actor: `agent:${name}`,
            chain: ['person:alice', `agent:${name}`],
            owners: { [`agent:${name}`]: 'person:alice' },
            identity_trust: 'credential',
          }),
          'org',
          `s-${name}`,
        ),
      ),
    ).options;
    if (!codex || !cursor) throw new Error('the writes were not kept');
    expect(
      compareIdentities(parseObserved(codex), parseObserved(cursor)).trustExplanation,
    ).toContain('both historical writes were recorded on this server with credential-backed trust');
  });

  it('counts one chain recorded with full and with empty owners as one identity, and never as a copied configuration', () => {
    const chain = ['person:alice', 'agent:codex'];
    const full = makeAuthor({
      actor: 'agent:codex',
      chain,
      owners: { 'agent:codex': 'person:alice' },
    });
    const empty = makeAuthor({ actor: 'agent:codex', chain, owners: {} });

    // In one vault and trust mode, either order: one entry, which is the complete record.
    for (const writes of [
      [makeWrite(full, 'org', 's1.1'), makeWrite(empty, 'org', 's1.2')],
      [makeWrite(empty, 'org', 's1.2'), makeWrite(full, 'org', 's1.1')],
    ]) {
      const summary = distinctObservedWriters(writes);
      expect(summary.distinctIdentities).toBe(1);
      expect(summary.options).toHaveLength(1);
      expect(summary.options[0]?.payload).toContain('"owners":{"agent:codex":"person:alice"}');
    }
    // Only incomplete records: the writer stays selectable, with nothing made up.
    const onlyEmpty = distinctObservedWriters([
      makeWrite(empty, 'org', 's1.1'),
      makeWrite(empty, 'org', 's1.2'),
    ]);
    expect(onlyEmpty.options).toHaveLength(1);
    expect(onlyEmpty.options[0]?.payload).toContain('"owners":{}');

    // In two vaults both entries stay, as one identity; choosing both is no second client.
    const acrossVaults = distinctObservedWriters([
      makeWrite(full, 'org', 's1.1'),
      makeWrite(empty, 'team/blue', 's1.2'),
    ]);
    expect(acrossVaults.distinctIdentities).toBe(1);
    expect(acrossVaults.options).toHaveLength(2);
    const [inOrg, inTeam] = acrossVaults.options;
    if (!inOrg || !inTeam) throw new Error('the writes were not kept');
    expect(inOrg.identityKey).toBe(inTeam.identityKey);
    for (const [a, b] of [
      [inOrg, inTeam],
      [inTeam, inOrg],
    ] as const) {
      const result = compareIdentities(parseObserved(a), parseObserved(b));
      expect(result.verdict).toBe('missing');
      expect(result.headline).toBe('Missing identity evidence');
      expect(result.summary).toContain('record the same writer identity');
      expect(JSON.stringify(result)).not.toMatch(/Same actor|copied configuration/i);
    }

    // Owners that differ between two records of one chain are one identity as well.
    const reowned = makeAuthor({
      actor: 'agent:codex',
      chain,
      owners: { 'agent:codex': 'team:core' },
    });
    expect(
      distinctObservedWriters([makeWrite(full, 'org', 's1.1'), makeWrite(reowned, 'org', 's1.2')])
        .distinctIdentities,
    ).toBe(1);
    // Another chain is still another identity.
    const cursor = makeAuthor({
      actor: 'agent:cursor',
      chain: ['person:alice', 'agent:cursor'],
      owners: {},
    });
    expect(
      distinctObservedWriters([makeWrite(empty, 'org', 's1.1'), makeWrite(cursor, 'org', 's2.1')])
        .distinctIdentities,
    ).toBe(2);
  });

  it('rejects a token spelled with JSON escapes in harness or model, and keeps none of it in the parsed state', () => {
    for (const [how, escaped] of Object.entries(ESCAPED_TOKENS)) {
      expect(escaped, how).not.toContain(MADE_UP_TOKEN);
      for (const field of ['harness', 'model'] as const) {
        for (const place of ['top', 'author'] as const) {
          const raw = reportWithText(field, place, escaped);
          expect(looksLikeCredential(raw), `${how} in ${place} ${field}`).toBe(true);
          const parsed = parseCallerObservation(raw);
          expect(parsed, `${how} in ${place} ${field}`).toMatchObject({
            status: 'unverified',
            reason: 'credential_pasted',
          });
          const kept = JSON.stringify(parsed);
          expect(kept).not.toContain(MADE_UP_TOKEN);
          expect(kept).not.toContain('exg');
          expect(kept).not.toContain('f'.repeat(8));
        }
      }
    }
    // The other credential shapes, escaped.
    expect(looksLikeCredential('{"note":"Authorization:\\u0020Bearer abc"}')).toBe(true);
    expect(looksLikeCredential('{"tok\\u0065n":"abc"}')).toBe(true);

    // Escapes that spell no credential change nothing.
    const plain = reportWithText('harness', 'author', 'codex\\u002dcli 1.2 \\"beta\\" C:\\\\tools');
    expect(looksLikeCredential(plain)).toBe(false);
    const parsed = parseCallerObservation(plain);
    expect(parsed.status).toBe('ok');
    if (parsed.status === 'ok')
      expect(parsed.record.harness).toBe('codex-cli 1.2 "beta" C:\\tools');
  });

  it('says “none” for a person alone and missing evidence for an agent without an owner', () => {
    const owners = (raw: string) => {
      const parsed = parseCallerObservation(raw);
      if (parsed.status !== 'ok') throw new Error(parsed.message);
      return describeOwners(parsed.record);
    };
    expect(owners(makePromptReport({ chain: ['person:alice'], identity_trust: 'local' }))).toBe(
      'none',
    );
    expect(
      owners(
        makePromptReport({
          chain: ['person:alice'],
          identity_trust: 'local',
          includeAuthor: false,
        }),
      ),
    ).toBe('none');
    expect(
      owners(
        makePromptReport({
          chain: ['person:alice', 'agent:codex'],
          identity_trust: 'local',
          owners: {},
        }),
      ),
    ).toBe('not recorded for agent:codex (missing evidence)');
    expect(
      owners(
        makePromptReport({
          chain: ['person:alice', 'agent:codex'],
          identity_trust: 'local',
          includeAuthor: false,
        }),
      ),
    ).toBe('not reported (missing evidence)');
    expect(
      owners(
        makePromptReport({
          chain: ['person:alice', 'agent:codex', 'agent:helper'],
          identity_trust: 'local',
          owners: { 'agent:codex': 'person:alice' },
        }),
      ),
    ).toBe('agent:codex → person:alice, not recorded for agent:helper (missing evidence)');
    expect(
      owners(
        makePromptReport({
          chain: ['person:alice', 'agent:codex'],
          identity_trust: 'local',
          owners: { 'agent:codex': 'person:alice' },
        }),
      ),
    ).toBe('agent:codex → person:alice');
  });
});

describe('IdentityCheck workflow in Setup', () => {
  it('compares copied config, two agents for one owner, conflicting self-reports and missing evidence while preserving existing paths and keyboard focus', async () => {
    const { user, api } = await openSetup();
    const personalPrompt = screen.getByRole<HTMLTextAreaElement>('textbox', {
      name: 'Test prompt',
    }).value;
    expect(screen.getByRole('button', { name: 'Check two assistants' })).toBeVisible();

    const opener = screen.getByRole('button', { name: 'Compare two assistant identities' });
    opener.focus();
    expect(opener).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(
      screen.getByRole('heading', { name: 'Optional · Compare two assistant identities' }),
    ).toHaveFocus();

    const idPrompt = screen.getByRole<HTMLTextAreaElement>('textbox', {
      name: 'Identity check prompt',
    }).value;
    expect(idPrompt).toBe(IDENTITY_PROMPT);
    expect(idPrompt).toContain('"principal"');
    expect(idPrompt).toContain('"origin"');
    await user.click(screen.getByRole('button', { name: 'Copy identity prompt' }));
    expect(await navigator.clipboard.readText()).toBe(IDENTITY_PROMPT);

    // 1. Copied configuration
    const codexReport = makePromptReport({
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
    const cursorReport = makePromptReport({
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

    // Cancel restores focus to the opener button
    await user.click(screen.getByRole('button', { name: 'Cancel comparison' }));
    expect(screen.getByRole('button', { name: 'Compare two assistant identities' })).toHaveFocus();
  });

  it('clears recognized bearer credentials immediately without keeping or rendering them in the UI', async () => {
    const { user } = await openSetup(hostedSession, {}, '/setup');
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));

    const secretToken = 'exg_0123456789ab_' + 'f'.repeat(64);
    const firstField = screen.getByLabelText<HTMLTextAreaElement>(
      'First assistant’s identity report',
    );
    // Paste directly inside an existing JSON string immediately after an alphanumeric character
    await pasteInto(user, 'First assistant’s identity report', '{"agent":"codex"}');
    firstField.setSelectionRange(15, 15);
    await user.paste(secretToken);

    expect(firstField.value).toBe('');
    expect(document.body.textContent).not.toContain(secretToken);
    expect(screen.getByText(/the value was cleared and not kept/i)).toBeVisible();

    await pasteInto(
      user,
      'Second assistant’s identity report',
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Unverified caller report');
    expect(document.body.textContent).not.toContain(secretToken);
  });

  it('works on hosted servers with credential-backed trust while keeping local commands and Check two assistants references hidden', async () => {
    const { user } = await openSetup(hostedSession, {}, '/setup');
    expect(screen.getByText(/shared server/)).toBeVisible();
    expect(screen.queryByLabelText('Operating system')).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    await pasteInto(
      user,
      'First assistant’s identity report',
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'credential',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    await pasteInto(
      user,
      'Second assistant’s identity report',
      makePromptReport({
        chain: ['person:bob', 'agent:cursor'],
        identity_trust: 'credential',
        owners: { 'agent:cursor': 'person:bob' },
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Independent principals');
    expect(region).toHaveTextContent('Reported credential-backed trust (credential)');
    expect(region).toHaveTextContent('which credential ID was used');
    expect(region).not.toHaveTextContent('Check two assistants');
  });

  it('handles pagination/truncation, blocks duplicate single-write comparison, clears stale selections on refresh, and aborts on cancel', async () => {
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
    const truncated = makeAuthor({
      actor: 'agent:cut',
      chain: ['person:alice', 'agent:cut'],
      owners: { 'agent:cut': 'person:alice' },
      identity_trust: 'credential',
      cut: true,
    });
    const { user, api, answers } = await openSetup(
      hostedSession,
      {
        activity: {
          writes: [
            {
              t: '2026-12-26T08:00:00Z',
              write_id: 's0.1',
              author: truncated,
              vault: 'org',
              note: 'cut.md',
              lines: [],
            },
          ],
          more: true,
        },
      },
      '/setup',
    );
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));

    // Paginated/truncated activity explains the scanned window instead of claiming global absence
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    expect(
      await screen.findByText(/older writes beyond this page were not scanned/i),
    ).toBeVisible();
    expect(screen.getByText(/1 truncated entry skipped/i)).toBeVisible();

    // Error state stays outside aria-live
    vi.spyOn(api, 'get').mockRejectedValueOnce(
      new ApiError(500, 'internal', 'Activity unavailable'),
    );
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Activity unavailable');
    expect(alert.closest('[aria-live]')).toBeNull();

    // Load two observed writers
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

    // Selecting the exact same observed entry in both dropdowns does NOT claim two configs share an actor
    await user.selectOptions(firstSelect, firstSelect.options[1]?.value ?? '');
    await user.selectOptions(secondSelect, secondSelect.options[1]?.value ?? '');
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const dupRegion = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(dupRegion).toHaveTextContent(
      'same server-observed writer entry was selected for both assistants',
    );
    expect(dupRegion).not.toHaveTextContent('Both observations came from historical write records');

    // Selecting two distinct observed writers works and qualifies historical attribution
    await user.selectOptions(secondSelect, secondSelect.options[2]?.value ?? '');
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Shared owner with distinct agents');
    expect(region).toHaveTextContent('historical write records');

    // Clicking Compare during a pending refresh cannot resurrect stale results when refresh empties the list
    let resolveDelayed: ((value: Activity) => void) | undefined;
    vi.spyOn(api, 'get').mockImplementationOnce(
      () =>
        new Promise<Activity>((resolve) => {
          resolveDelayed = resolve;
        }),
    );
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    const compareBtn = screen.getByRole('button', { name: 'Compare identities' });
    expect(compareBtn).toHaveAttribute('aria-disabled', 'true');
    await user.click(compareBtn);
    expect(screen.queryByRole('region', { name: 'Identity comparison result' })).toBeNull();
    resolveDelayed?.({ writes: [], more: false });
    expect(await screen.findByText(/Earlier server-observed selections.*cleared/i)).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Identity comparison result' })).toBeNull();
    expect(
      screen.getByLabelText<HTMLTextAreaElement>('First assistant’s identity report').value,
    ).toBe('');

    // Selecting a write in team/blue and refreshing with only a write in org invalidates the obsolete team/blue source
    const secretHarness = 'exg_0123456789ab_' + 'f'.repeat(64);
    answers.activity = {
      writes: [
        {
          t: '2026-12-26T08:00:00Z',
          write_id: 's1.1',
          author: { ...codex, harness: secretHarness },
          vault: 'team/blue',
          note: 'a.md',
          lines: [],
        },
        {
          t: '2026-12-26T08:02:00Z',
          write_id: 's1.2',
          author: { ...codex, harness: secretHarness },
          vault: 'org',
          note: 'b.md',
          lines: [],
        },
      ],
      more: false,
    };
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    expect(
      await screen.findByText(/2 observed writer entries \(1 distinct identity\)/i),
    ).toBeVisible();
    const teamSelect = screen.getByLabelText<HTMLSelectElement>(
      'Use observed writer for first assistant',
    );
    const orgSelect = screen.getByLabelText<HTMLSelectElement>(
      'Use observed writer for second assistant',
    );
    await user.selectOptions(teamSelect, teamSelect.options[1]?.value ?? '');
    await user.selectOptions(orgSelect, orgSelect.options[2]?.value ?? '');
    expect(document.body.textContent).not.toContain(secretHarness);
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const crossVaultRegion = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(crossVaultRegion).toHaveTextContent('Missing identity evidence');
    expect(crossVaultRegion).toHaveTextContent('Multiple historical writes by one identity');
    expect(crossVaultRegion).not.toHaveTextContent('Same actor');

    // Refresh with only org remaining invalidates the obsolete team/blue selection
    answers.activity = {
      writes: [
        {
          t: '2026-12-26T08:05:00Z',
          write_id: 's9.1',
          author: codex,
          vault: 'org',
          note: 'b.md',
          lines: [],
        },
      ],
      more: false,
    };
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    expect(await screen.findByText(/Earlier server-observed selections.*cleared/i)).toBeVisible();
    expect(
      screen.getByLabelText<HTMLTextAreaElement>('First assistant’s identity report').value,
    ).toBe('');

    // Reload with one writer, then verify not_indexed also clears stale selections
    const reloadedSelect = await screen.findByLabelText<HTMLSelectElement>(
      'Use observed writer for first assistant',
    );
    await user.selectOptions(reloadedSelect, reloadedSelect.options[1]?.value ?? '');
    vi.spyOn(api, 'get').mockRejectedValueOnce(
      new ApiError(409, 'not_indexed', 'Index still building'),
    );
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    expect(await screen.findByText(/vault index is not ready/i)).toBeVisible();
    expect(
      screen.getByLabelText<HTMLTextAreaElement>('First assistant’s identity report').value,
    ).toBe('');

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

  it('stays available when local registration is uncertain and gives local guidance to read-only local callers', async () => {
    // 1. Local registration marked "Different root, identity or unsure"
    const api = fakeClient({}, localSession);
    const router = createMemoryRouter(ROUTES, {
      initialEntries: ['/setup?os=Linux&client=codex'],
    });
    const { unmount } = render(
      <ThemeProvider>
        <SessionProvider client={api}>
          <RouterProvider router={router} />
        </SessionProvider>
      </ThemeProvider>,
    );
    const user = userEvent.setup();
    const registration = await screen.findByLabelText('What did you find?');
    await user.selectOptions(registration, 'matches');
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    await pasteInto(
      user,
      'First assistant’s identity report',
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    await pasteInto(
      user,
      'Second assistant’s identity report',
      makePromptReport({
        chain: ['person:alice', 'agent:cursor'],
        identity_trust: 'local',
        owners: { 'agent:cursor': 'person:alice' },
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    expect(screen.getByRole('region', { name: 'Identity comparison result' })).toHaveTextContent(
      'Check two assistants',
    );

    // Changing registration to uncertain keeps IdentityCheck open and immediately drops stale Check two assistants guidance
    await user.selectOptions(registration, 'different');
    expect(screen.queryByLabelText('Test prompt')).toBeNull();
    expect(screen.getByLabelText('Identity check prompt')).toBeVisible();
    expect(
      screen.getByRole('region', { name: 'Identity comparison result' }),
    ).not.toHaveTextContent('Check two assistants');
    unmount();

    // 2. Local caller without personal-vault write access receives local guidance, not hosted URL guidance
    const readOnlyLocal: Session = {
      ...localSession,
      vaults: { read: ['org'], write: [] },
    };
    const { user: roUser } = await openSetup(readOnlyLocal, {}, '/setup');
    await roUser.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    await pasteInto(
      roUser,
      'First assistant’s identity report',
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    await pasteInto(
      roUser,
      'Second assistant’s identity report',
      makePromptReport({
        chain: ['person:alice', 'agent:cursor'],
        identity_trust: 'local',
        owners: { 'agent:cursor': 'person:alice' },
      }),
    );
    await roUser.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Shared owner with distinct agents');
    expect(region).toHaveTextContent('--root');
    expect(region).not.toHaveTextContent('server URL');
  });

  it('does not recommend Check two assistants when a local caller has no eligible shared vault', async () => {
    const privateOnlyLocal: Session = {
      ...localSession,
      vaults: { read: ['person/alice'], write: ['person/alice'] },
    };
    const { user } = await openSetup(privateOnlyLocal);
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    await pasteInto(
      user,
      'First assistant’s identity report',
      makePromptReport({
        chain: ['person:alice', 'agent:codex'],
        identity_trust: 'local',
        owners: { 'agent:codex': 'person:alice' },
      }),
    );
    await pasteInto(
      user,
      'Second assistant’s identity report',
      makePromptReport({
        chain: ['person:alice', 'agent:cursor'],
        identity_trust: 'local',
        owners: { 'agent:cursor': 'person:alice' },
      }),
    );
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Shared owner with distinct agents');
    expect(region).not.toHaveTextContent('Check two assistants');
  });

  it('keeps one recorded writer chosen twice one record: no two-write claim, and no edit makes it a second report', async () => {
    const codex = makeAuthor({
      actor: 'agent:codex',
      chain: ['person:alice', 'agent:codex'],
      owners: { 'agent:codex': 'person:alice' },
      identity_trust: 'credential',
    });
    const { user } = await openSetup(
      hostedSession,
      { activity: { writes: [makeWrite(codex, 'org', 's1.1')], more: false } },
      '/setup',
    );
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    const firstSelect = await screen.findByLabelText<HTMLSelectElement>(
      'Use observed writer for first assistant',
    );
    const secondSelect = screen.getByLabelText<HTMLSelectElement>(
      'Use observed writer for second assistant',
    );
    await user.selectOptions(firstSelect, firstSelect.options[1]?.value ?? '');
    await user.selectOptions(secondSelect, secondSelect.options[1]?.value ?? '');
    const firstField = screen.getByLabelText<HTMLTextAreaElement>(
      'First assistant’s identity report',
    );
    const secondField = screen.getByLabelText<HTMLTextAreaElement>(
      'Second assistant’s identity report',
    );
    const payload = secondField.value;
    expect(payload).toContain('agent:codex');

    const compare = async () => {
      await user.click(screen.getByRole('button', { name: 'Compare identities' }));
      return screen.getByRole('region', { name: 'Identity comparison result' });
    };
    const expectOneRecord = (region: HTMLElement) => {
      expect(region).toHaveTextContent('Missing identity evidence');
      expect(region).toHaveTextContent(
        'same server-observed writer entry was selected for both assistants',
      );
      expect(region).toHaveTextContent('the one selected historical write was recorded');
      expect(region).not.toHaveTextContent(/both (historical )?writes|each write|Same actor/i);
      expect(region).not.toHaveTextContent('Self-reported paste');
    };
    expectOneRecord(await compare());

    // A recorded writer is read-only, and says how to replace it.
    for (const field of [firstField, secondField]) {
      expect(field).toHaveAttribute('readonly');
      expect(field).toHaveAccessibleDescription(/recorded writer chosen above/i);
    }

    // Typing, and edits that reach the handler anyway, change nothing: one space, the same
    // JSON laid out again, and the same identity with one more field.
    await user.type(secondField, ' ');
    expect(secondField.value).toBe(payload);
    expectOneRecord(await compare());
    const sameJson: unknown = JSON.parse(payload);
    for (const edited of [
      `${payload} `,
      ` ${payload}`,
      JSON.stringify(sameJson, null, 2),
      JSON.stringify({ ...(sameJson as object), harness: 'codex-cli' }),
    ]) {
      fireEvent.change(secondField, { target: { value: edited } });
      expect(secondField.value).toBe(payload);
      expectOneRecord(await compare());
    }

    // Replacing it is a step of its own, which empties the field and moves the focus there.
    await user.click(
      screen.getByRole('button', { name: 'Paste a reply for the second assistant instead' }),
    );
    expect(secondField.value).toBe('');
    expect(secondField).not.toHaveAttribute('readonly');
    expect(secondField).toHaveFocus();
    expect(secondSelect.value).toBe('');
    expect(screen.queryByRole('region', { name: 'Identity comparison result' })).toBeNull();
    expect(
      screen.queryByRole('button', { name: 'Paste a reply for the second assistant instead' }),
    ).toBeNull();
    expect(firstField).toHaveAttribute('readonly');
    expect(firstField.value).toBe(payload);

    // An empty second side is still missing evidence.
    const emptyRegion = await compare();
    expect(emptyRegion).toHaveTextContent('Missing identity evidence');
    expect(emptyRegion).not.toHaveTextContent('Same actor');

    // What is pasted after that is a self-reported paste and is named as one.
    await user.click(secondField);
    await user.paste(
      makePromptReport({
        chain: ['person:bob', 'agent:cursor'],
        identity_trust: 'credential',
        owners: { 'agent:cursor': 'person:bob' },
      }),
    );
    const mixedRegion = await compare();
    expect(mixedRegion).toHaveTextContent('Independent principals');
    expect(mixedRegion).toHaveTextContent('Self-reported paste');
    expect(mixedRegion).toHaveTextContent('Server-observed write in org');
  });

  it('shows one chain recorded with full and with empty owners as one identity and gives no copied-configuration verdict', async () => {
    const chain = ['person:alice', 'agent:codex'];
    const full = makeAuthor({
      actor: 'agent:codex',
      chain,
      owners: { 'agent:codex': 'person:alice' },
      identity_trust: 'credential',
    });
    const empty = makeAuthor({
      actor: 'agent:codex',
      chain,
      owners: {},
      identity_trust: 'credential',
    });
    const { user, answers } = await openSetup(
      hostedSession,
      {
        activity: {
          writes: [makeWrite(full, 'org', 's1.1'), makeWrite(empty, 'org', 's1.2')],
          more: false,
        },
      },
      '/setup',
    );
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    expect(
      await screen.findByText(/Loaded 1 observed writer entry \(1 distinct identity\)/),
    ).toBeVisible();
    expect(
      screen.getByLabelText<HTMLSelectElement>('Use observed writer for first assistant').options,
    ).toHaveLength(2);

    answers.activity = {
      writes: [makeWrite(full, 'org', 's1.1'), makeWrite(empty, 'team/blue', 's1.2')],
      more: false,
    };
    await user.click(screen.getByRole('button', { name: 'Load observed writers' }));
    expect(
      await screen.findByText(/Loaded 2 observed writer entries \(1 distinct identity\)/),
    ).toBeVisible();
    const firstSelect = screen.getByLabelText<HTMLSelectElement>(
      'Use observed writer for first assistant',
    );
    const secondSelect = screen.getByLabelText<HTMLSelectElement>(
      'Use observed writer for second assistant',
    );
    await user.selectOptions(firstSelect, firstSelect.options[1]?.value ?? '');
    await user.selectOptions(secondSelect, secondSelect.options[2]?.value ?? '');
    await user.click(screen.getByRole('button', { name: 'Compare identities' }));
    const region = screen.getByRole('region', { name: 'Identity comparison result' });
    expect(region).toHaveTextContent('Missing identity evidence');
    expect(region).toHaveTextContent('record the same writer identity');
    expect(region).not.toHaveTextContent(/Same actor|copied configuration/i);
  });

  it('clears a paste whose harness or model spells a token with JSON escapes, at once', async () => {
    const { user } = await openSetup(hostedSession, {}, '/setup');
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    const firstField = screen.getByLabelText<HTMLTextAreaElement>(
      'First assistant’s identity report',
    );
    const secondField = screen.getByLabelText<HTMLTextAreaElement>(
      'Second assistant’s identity report',
    );
    const report = makePromptReport({
      chain: ['person:alice', 'agent:codex'],
      identity_trust: 'credential',
      owners: { 'agent:codex': 'person:alice' },
    });

    for (const [how, escaped] of Object.entries(ESCAPED_TOKENS)) {
      for (const [field, place, target] of [
        ['harness', 'author', firstField],
        ['model', 'top', secondField],
      ] as const) {
        const other = target === firstField ? secondField : firstField;
        fireEvent.change(other, { target: { value: report } });
        await user.click(target);
        await user.paste(reportWithText(field, place, escaped));
        expect(target.value, `${how} in ${field}`).toBe('');
        expect(other.value).toBe(report);
        expect(screen.getAllByText(/the value was cleared and not kept/i)).toHaveLength(1);

        await user.click(screen.getByRole('button', { name: 'Compare identities' }));
        const region = screen.getByRole('region', { name: 'Identity comparison result' });
        expect(region).toHaveTextContent('Unverified caller report');
        expect(region).toHaveTextContent('Looks like a credential or bearer token');
        for (const text of [document.body.textContent, firstField.value, secondField.value]) {
          expect(text).not.toContain(MADE_UP_TOKEN);
          expect(text).not.toContain(escaped);
          expect(text).not.toContain('f'.repeat(8));
        }
        // A plain report in its place is taken again.
        fireEvent.change(target, { target: { value: report } });
        expect(target.value).toBe(report);
      }
    }
  });

  it('shows missing evidence for an agent with an empty owners mapping, and “none” only for a person alone', async () => {
    const { user } = await openSetup();
    await user.click(screen.getByRole('button', { name: 'Compare two assistant identities' }));
    const compareOwners = async (first: string, second: string) => {
      await pasteInto(user, 'First assistant’s identity report', first);
      await pasteInto(user, 'Second assistant’s identity report', second);
      await user.click(screen.getByRole('button', { name: 'Compare identities' }));
      const region = screen.getByRole('region', { name: 'Identity comparison result' });
      return within(region)
        .getAllByText(/^Owners:/)
        .map((line) => line.textContent);
    };
    const person = makePromptReport({ chain: ['person:alice'], identity_trust: 'local' });

    expect(
      await compareOwners(
        makePromptReport({
          chain: ['person:alice', 'agent:codex'],
          identity_trust: 'local',
          owners: {},
        }),
        person,
      ),
    ).toEqual(['Owners: not recorded for agent:codex (missing evidence)', 'Owners: none']);
    expect(screen.getByRole('region', { name: 'Identity comparison result' })).toHaveTextContent(
      'Missing identity evidence',
    );

    expect(
      await compareOwners(
        makePromptReport({
          chain: ['person:alice', 'agent:codex'],
          identity_trust: 'local',
          includeAuthor: false,
        }),
        makePromptReport({
          chain: ['person:alice', 'agent:cursor'],
          identity_trust: 'local',
          owners: { 'agent:cursor': 'person:alice' },
        }),
      ),
    ).toEqual(['Owners: not reported (missing evidence)', 'Owners: agent:cursor → person:alice']);
  });
});
