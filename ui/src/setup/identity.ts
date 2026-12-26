import type { ActivityWrite, Author, IdentityTrust } from '../api/generated';

const CALLER_IDENTITY = /^(person|agent):([a-z0-9][a-zA-Z0-9-]*)$/;
const OWNER_IDENTITY = /^(person|team):([a-z0-9][a-zA-Z0-9-]*)$/;
const AGENT_IDENTITY = /^agent:([a-z0-9][a-zA-Z0-9-]*)$/;

// Reject pasted bearer tokens or credential snippets without echoing them.
const CREDENTIAL_PATTERN =
  /\bexg_[0-9a-f]{12}_[0-9a-f]{8,}\b|\bauthorization\s*:\s*bearer\b|^\s*bearer\s+\S+|\bbearer\s+exg_|#token=\S+|"(?:token|access_token|bearer_token|api_key)"\s*:\s*"[^"]+"/i;

export const IDENTITY_PROMPT =
  'Read only with exograph MCP. No writes, shell or other tools. Do not include tokens, credentials, secrets or note text. Call status with {"verbosity":"detailed"}. If status fails or is cut short, return UNKNOWN. Otherwise return only a JSON object with "chain" and "identity_trust" from status.server, and "author" ("actor", "chain", "owners", "identity_trust", "kind") from status.author when present.';

export type ObservationSource = 'report' | 'observed';

export type IdentityRecord = {
  chain: string[];
  actor: string;
  principal: string;
  owners: Record<string, string>;
  hasOwners: boolean;
  identity_trust: IdentityTrust;
  source: ObservationSource;
  sourceDetail: string;
  serverPrincipal?: string;
  kind?: Author['kind'];
  harness?: string;
  model?: string;
};

export type MissingReason =
  'empty' | 'unknown' | 'no_access' | 'not_found' | 'truncated' | 'missing_chain' | 'missing_trust';

export type UnverifiedReason = 'credential_pasted' | 'invalid_format' | 'conflict' | 'implicit';

export type ParsedObservation =
  | { status: 'ok'; record: IdentityRecord }
  | {
      status: 'missing';
      reason: MissingReason;
      message: string;
      partialChain?: string[];
      partialTrust?: IdentityTrust;
    }
  | {
      status: 'unverified';
      reason: UnverifiedReason;
      message: string;
      conflicts: string[];
    };

export type ComparisonVerdict =
  | 'same_actor'
  | 'shared_owner_distinct_agents'
  | 'independent_principals'
  | 'unverified'
  | 'missing';

export type IdentityComparison = {
  verdict: ComparisonVerdict;
  headline: string;
  summary: string;
  guidance: string;
  notes: string[];
  trustExplanation: string;
  evidenceExplanation: string;
  limitations: string;
  first: ParsedObservation;
  second: ParsedObservation;
};

export type ObservedWriterOption = {
  key: string;
  label: string;
  payload: string;
  author: Author;
  vault: string;
};

function isObject(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function isTrust(value: unknown): value is IdentityTrust {
  return value === 'local' || value === 'credential';
}

function isAuthorKind(value: unknown): value is Author['kind'] {
  return value === 'human' || value === 'ai' || value === 'mixed' || value === 'unknown';
}

function identityName(identity: string): string {
  const index = identity.indexOf(':');
  return index >= 0 ? identity.slice(index + 1) : identity;
}

export function formatChain(chain: readonly string[]): string {
  return chain.join(' → ');
}

function sameChain(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((item, index) => item === b[index]);
}

function validateChain(
  value: unknown,
  label: string,
  conflicts: string[],
): { present: boolean; chain?: string[]; empty?: boolean } {
  if (value === undefined) return { present: false };
  if (!Array.isArray(value)) {
    conflicts.push(`${label} must be a list of identities.`);
    return { present: true };
  }
  if (value.length === 0) {
    return { present: true, empty: true };
  }
  const seen = new Set<string>();
  const out: string[] = [];
  for (let i = 0; i < value.length; i += 1) {
    const item: unknown = value[i];
    if (typeof item !== 'string' || !CALLER_IDENTITY.test(item)) {
      conflicts.push(`${label} contains an invalid caller identity at position ${i + 1}.`);
      return { present: true };
    }
    if (seen.has(item)) {
      conflicts.push(`${label} repeats ${item}; a valid chain names no identity twice.`);
      return { present: true };
    }
    if (i > 0 && !AGENT_IDENTITY.test(item)) {
      conflicts.push(`${label} places ${item} after the first identity; only agents may follow.`);
      return { present: true };
    }
    seen.add(item);
    out.push(item);
  }
  return { present: true, chain: out };
}

function validateOwners(
  value: unknown,
  chain: readonly string[] | undefined,
  conflicts: string[],
): { hasOwners: boolean; owners: Record<string, string> } {
  if (value === undefined) return { hasOwners: false, owners: {} };
  if (!isObject(value)) {
    conflicts.push('author.owners must be an object mapping agents to owners.');
    return { hasOwners: false, owners: {} };
  }
  const owners: Record<string, string> = {};
  const first = chain?.[0];
  for (const [agent, owner] of Object.entries(value)) {
    if (!AGENT_IDENTITY.test(agent)) {
      conflicts.push(`author.owners key "${agent}" is not a valid agent identity.`);
      continue;
    }
    if (typeof owner !== 'string' || !OWNER_IDENTITY.test(owner)) {
      conflicts.push(`author.owners for ${agent} must be a person or team identity.`);
      continue;
    }
    if (chain && !chain.includes(agent)) {
      conflicts.push(`author.owners names ${agent}, which is not in the reported chain.`);
      continue;
    }
    if (first?.startsWith('person:') && owner.startsWith('person:') && owner !== first) {
      conflicts.push(
        `author.owners reports ${agent} owned by ${owner}, which cannot act for ${first}.`,
      );
      continue;
    }
    if (first?.startsWith('agent:') && agent !== first && owner.startsWith('person:')) {
      conflicts.push(
        `author.owners reports ${agent} owned by ${owner}, which cannot act for ${first}.`,
      );
      continue;
    }
    owners[agent] = owner;
  }
  return { hasOwners: true, owners };
}

export function parseCallerObservation(
  raw: string,
  source: ObservationSource = 'report',
  sourceDetail = 'Self-reported paste',
): ParsedObservation {
  const trimmed = raw.trim();
  if (!trimmed) {
    return {
      status: 'missing',
      reason: 'empty',
      message: 'No identity report provided.',
    };
  }
  if (trimmed === 'UNKNOWN') {
    return {
      status: 'missing',
      reason: 'unknown',
      message: 'The assistant returned UNKNOWN and could not confirm its status.',
    };
  }
  if (trimmed === 'NO_ACCESS') {
    return {
      status: 'missing',
      reason: 'no_access',
      message: 'The assistant returned NO_ACCESS and reported no access.',
    };
  }
  if (trimmed === 'NOT_FOUND') {
    return {
      status: 'missing',
      reason: 'not_found',
      message: 'The assistant returned NOT_FOUND.',
    };
  }
  if (CREDENTIAL_PATTERN.test(trimmed)) {
    return {
      status: 'unverified',
      reason: 'credential_pasted',
      message:
        'Looks like a credential or bearer token. Clear this field—Setup never asks for credentials. Paste only the read-only status JSON.',
      conflicts: ['Credential-like text was rejected without echoing it.'],
    };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return {
      status: 'unverified',
      reason: 'invalid_format',
      message:
        'Paste a JSON caller observation from status or an Author record. Plain text cannot establish an identity.',
      conflicts: ['Input is not valid JSON.'],
    };
  }
  if (!isObject(parsed)) {
    return {
      status: 'unverified',
      reason: 'invalid_format',
      message: 'Paste a JSON object from status or an Author record.',
      conflicts: ['JSON value is not an object.'],
    };
  }

  const conflicts: string[] = [];
  if (parsed.server !== undefined && !isObject(parsed.server)) {
    conflicts.push('status.server must be an object.');
  }
  if (parsed.author !== undefined && !isObject(parsed.author)) {
    conflicts.push('status.author must be an object.');
  }
  const server = isObject(parsed.server) ? parsed.server : undefined;
  const author = isObject(parsed.author) ? parsed.author : undefined;

  if (parsed.cut === true || server?.cut === true || author?.cut === true) {
    return {
      status: 'missing',
      reason: 'truncated',
      message:
        'The caller observation was cut short by the server response cap. Retry status with only the identity fields.',
    };
  }

  const chains = [
    { label: 'chain', result: validateChain(parsed.chain, 'chain', conflicts) },
    {
      label: 'status.server.chain',
      result: validateChain(server?.chain, 'status.server.chain', conflicts),
    },
    {
      label: 'status.author.chain',
      result: validateChain(author?.chain, 'status.author.chain', conflicts),
    },
  ];
  const nonEmptyChains = chains.filter(
    (entry): entry is { label: string; result: { present: true; chain: string[] } } =>
      Boolean(entry.result.chain),
  );
  const emptyChains = chains.filter((entry) => entry.result.empty);
  if (nonEmptyChains.length > 0 && emptyChains.length > 0) {
    conflicts.push(
      `${emptyChains[0]?.label ?? 'chain'} is empty while ${nonEmptyChains[0]?.label ?? 'chain'} is non-empty.`,
    );
  }
  const chain: string[] | undefined = nonEmptyChains[0]?.result.chain;
  for (let i = 1; i < nonEmptyChains.length; i += 1) {
    const other = nonEmptyChains[i];
    if (chain && other && !sameChain(chain, other.result.chain)) {
      conflicts.push(
        `Conflicting chains: ${nonEmptyChains[0]?.label ?? 'chain'} (${formatChain(chain)}) disagrees with ${other.label} (${formatChain(other.result.chain)}).`,
      );
    }
  }

  const topActor = parsed.actor;
  const authorActor = author?.actor;
  const actors: Array<{ label: string; value: string }> = [];
  for (const [label, value] of [
    ['actor', topActor],
    ['author.actor', authorActor],
  ] as const) {
    if (value === undefined) continue;
    if (typeof value !== 'string' || !CALLER_IDENTITY.test(value)) {
      conflicts.push(`${label} is not a valid person or agent identity.`);
    } else {
      actors.push({ label, value });
    }
  }
  if (actors.length === 2 && actors[0] && actors[1] && actors[0].value !== actors[1].value) {
    conflicts.push(
      `Conflicting actor fields: ${actors[0].label} (${actors[0].value}) disagrees with ${actors[1].label} (${actors[1].value}).`,
    );
  }
  const declaredActor = actors[0]?.value;
  const chainActor = chain?.[chain.length - 1];
  const effectiveActor = chainActor ?? declaredActor;
  if (chainActor && declaredActor && declaredActor !== chainActor) {
    conflicts.push(
      `Reported actor (${declaredActor}) does not match the end of the chain (${chainActor}).`,
    );
  }

  for (const [label, value] of [
    ['agent', parsed.agent],
    ['status.server.agent', server?.agent],
  ] as const) {
    if (value === undefined) continue;
    if (typeof value !== 'string' || !value.trim()) {
      conflicts.push(`${label} must be a non-empty name.`);
    } else if (effectiveActor && value !== identityName(effectiveActor)) {
      conflicts.push(`Reported ${label} (${value}) does not match the actor (${effectiveActor}).`);
    }
  }

  const trustFields: Array<{ label: string; value: IdentityTrust }> = [];
  for (const [label, value] of [
    ['identity_trust', parsed.identity_trust],
    ['status.server.identity_trust', server?.identity_trust],
    ['author.identity_trust', author?.identity_trust],
  ] as const) {
    if (value === undefined) continue;
    if (!isTrust(value)) {
      conflicts.push(`${label} must be "local" or "credential".`);
    } else {
      trustFields.push({ label, value });
    }
  }
  const trust = trustFields[0]?.value;
  for (let i = 1; i < trustFields.length; i += 1) {
    const other = trustFields[i];
    if (trust && other && other.value !== trust) {
      conflicts.push(
        `Conflicting identity_trust: ${trustFields[0]?.label ?? 'identity_trust'} (${trust}) disagrees with ${other.label} (${other.value}).`,
      );
    }
  }

  const rawKind = author?.kind ?? (server ? undefined : parsed.kind);
  let kind: Author['kind'] | undefined;
  if (rawKind !== undefined) {
    if (!isAuthorKind(rawKind)) {
      conflicts.push('author.kind is not a supported author kind.');
    } else {
      kind = rawKind;
      if (effectiveActor?.startsWith('person:') && kind === 'ai') {
        conflicts.push(`Actor ${effectiveActor} is a person, but author.kind is "ai".`);
      }
      if (effectiveActor?.startsWith('agent:') && kind === 'human') {
        conflicts.push(`Actor ${effectiveActor} is an agent, but author.kind is "human".`);
      }
    }
  }

  const rawOrigin = author?.origin ?? (server ? undefined : parsed.origin);
  if (rawOrigin !== undefined && rawOrigin !== 'record' && rawOrigin !== 'implicit') {
    conflicts.push('author.origin must be "record" or "implicit".');
  }

  const rawOwners = author?.owners ?? (server ? undefined : parsed.owners);
  const { hasOwners, owners } = validateOwners(rawOwners, chain, conflicts);

  const serverPrincipal =
    typeof server?.principal === 'string' && server.principal.trim()
      ? server.principal.trim()
      : undefined;
  const rawHarness = author?.harness ?? (server ? undefined : parsed.harness);
  const harness =
    typeof rawHarness === 'string' && rawHarness.trim() ? rawHarness.trim() : undefined;
  const rawModel = author?.model ?? (server ? undefined : parsed.model);
  const model = typeof rawModel === 'string' && rawModel.trim() ? rawModel.trim() : undefined;

  if (conflicts.length > 0) {
    return {
      status: 'unverified',
      reason: 'conflict',
      message: conflicts[0] ?? 'The caller report contains conflicting fields.',
      conflicts,
    };
  }

  if (rawOrigin === 'implicit') {
    return {
      status: 'unverified',
      reason: 'implicit',
      message:
        'This author is implicit (taken from a legacy stamp without an author record) and cannot verify a live client configuration.',
      conflicts: ['Author origin is implicit rather than a recorded author.'],
    };
  }

  if (!chain || !chain[0] || !chainActor) {
    return {
      status: 'missing',
      reason: 'missing_chain',
      message: 'Missing identity evidence: no caller chain was reported.',
      ...(trust ? { partialTrust: trust } : {}),
    };
  }

  if (!trust) {
    return {
      status: 'missing',
      reason: 'missing_trust',
      message:
        'Missing identity evidence: identity_trust ("local" or "credential") was not reported.',
      partialChain: chain,
    };
  }

  const record: IdentityRecord = {
    chain,
    actor: chainActor,
    principal: chain[0],
    owners,
    hasOwners,
    identity_trust: trust,
    source,
    sourceDetail,
    ...(serverPrincipal ? { serverPrincipal } : {}),
    ...(kind ? { kind } : {}),
    ...(harness ? { harness } : {}),
    ...(model ? { model } : {}),
  };
  return { status: 'ok', record };
}

export function serializeAuthorObservation(author: Author): string {
  return JSON.stringify({
    chain: author.chain,
    identity_trust: author.identity_trust,
    author: {
      actor: author.actor,
      chain: author.chain,
      owners: author.owners,
      identity_trust: author.identity_trust,
      kind: author.kind,
      origin: author.origin,
      ...(author.harness ? { harness: author.harness } : {}),
      ...(author.model ? { model: author.model } : {}),
    },
  });
}

export function distinctObservedWriters(writes: readonly ActivityWrite[]): ObservedWriterOption[] {
  const seen = new Set<string>();
  const options: ObservedWriterOption[] = [];
  for (const write of writes) {
    const { author } = write;
    if (author.cut || !author.chain.length) continue;
    const ownerEntries = Object.entries(author.owners).sort(([a], [b]) => a.localeCompare(b));
    const key = JSON.stringify([
      author.actor,
      author.chain,
      ownerEntries,
      author.identity_trust,
      author.origin,
    ]);
    if (seen.has(key)) continue;
    seen.add(key);
    options.push({
      key,
      label: `${formatChain(author.chain)} · ${author.identity_trust} (${write.vault})`,
      payload: serializeAuthorObservation(author),
      author,
      vault: write.vault,
    });
  }
  return options;
}

function actorOwner(record: IdentityRecord): string | undefined {
  if (record.actor.startsWith('person:')) return record.actor;
  return record.owners[record.actor];
}

function explainTrust(first: ParsedObservation, second: ParsedObservation): string {
  const trusts = new Set<IdentityTrust>();
  for (const obs of [first, second]) {
    if (obs.status === 'ok') trusts.add(obs.record.identity_trust);
    else if (obs.status === 'missing' && obs.partialTrust) trusts.add(obs.partialTrust);
  }
  if (trusts.size === 1 && trusts.has('credential')) {
    return 'Credential-backed trust (credential): on a hosted server, the server derives each caller chain from a bearer credential checked on every request. That proves which credential authenticated to that server, not which app or person holds a copied token.';
  }
  if (trusts.size === 1 && trusts.has('local')) {
    return 'Local trust (local): over local stdio, the server applies --as and --for from launch settings. It enforces vault reach for answers, but does not authenticate the caller or prove which application ran.';
  }
  if (trusts.has('credential') && trusts.has('local')) {
    return 'Mixed trust (credential and local): one side reports a server-checked bearer credential, while the other reports local stdio launch settings. Trust in the comparison is bounded by the local side, which is not authenticated.';
  }
  return 'Local trust (local) comes from stdio launch settings (--as/--for) and proves nothing about which app ran. Credential-backed trust (credential) is derived by a hosted server from a bearer credential checked on every request.';
}

function explainEvidence(first: ParsedObservation, second: ParsedObservation): string {
  const sources = new Set<ObservationSource>();
  for (const obs of [first, second]) {
    if (obs.status === 'ok') sources.add(obs.record.source);
  }
  if (sources.size === 1 && sources.has('observed')) {
    return 'Both observations were read directly from this server within your read access boundary, not pasted from chat.';
  }
  if (sources.has('observed') && sources.has('report')) {
    return 'One observation was read directly from this server within your read access boundary; the other is a self-reported paste that this page cannot independently verify.';
  }
  return 'Pasted replies are self-reported. This page cannot independently verify which application produced a pasted reply or that both replies came from the same server root.';
}

const LIMITATIONS =
  'This check compares reported or recorded caller identities only. It does not prove shared root visibility (use Check two assistants for a shared note marker), does not block intentional shared setups, and cannot tell two separate credentials for the same chain apart from one copied token without checking exograph credential list on the host.';

export function compareIdentities(
  first: ParsedObservation,
  second: ParsedObservation,
): IdentityComparison {
  const trustExplanation = explainTrust(first, second);
  const evidenceExplanation = explainEvidence(first, second);

  if (first.status === 'unverified' || second.status === 'unverified') {
    const notes: string[] = [];
    if (first.status === 'unverified') {
      notes.push(`First assistant: ${first.message}`);
      for (const detail of first.conflicts.slice(1)) {
        notes.push(`First assistant: ${detail}`);
      }
    } else if (first.status === 'missing') {
      notes.push(`First assistant: ${first.message}`);
    }
    if (second.status === 'unverified') {
      notes.push(`Second assistant: ${second.message}`);
      for (const detail of second.conflicts.slice(1)) {
        notes.push(`Second assistant: ${detail}`);
      }
    } else if (second.status === 'missing') {
      notes.push(`Second assistant: ${second.message}`);
    }
    return {
      verdict: 'unverified',
      headline: 'Unverified caller report',
      summary:
        'One or both caller reports are invalid, contradictory, or unverified, so the two identities cannot be compared safely.',
      guidance:
        'Check each client’s actual registration (or run status again with verbosity "detailed") and never paste bearer tokens or credentials.',
      notes,
      trustExplanation,
      evidenceExplanation,
      limitations: LIMITATIONS,
      first,
      second,
    };
  }

  if (first.status === 'missing' || second.status === 'missing') {
    const notes: string[] = [];
    if (first.status === 'missing') notes.push(`First assistant: ${first.message}`);
    if (second.status === 'missing') notes.push(`Second assistant: ${second.message}`);
    return {
      verdict: 'missing',
      headline: 'Missing identity evidence',
      summary:
        'Identity evidence is incomplete for at least one assistant. Missing data is not a negative result—it does not establish either a shared identity or distinct identities.',
      guidance:
        'Collect a complete read-only status observation (including chain and identity_trust) from both assistants, or load recorded writers from vaults you can read.',
      notes,
      trustExplanation,
      evidenceExplanation,
      limitations: LIMITATIONS,
      first,
      second,
    };
  }

  const a = first.record;
  const b = second.record;

  // Cross-report conflict checks
  const crossConflicts: string[] = [];
  for (const [agent, ownerA] of Object.entries(a.owners)) {
    const ownerB = b.owners[agent];
    if (ownerB && ownerB !== ownerA) {
      crossConflicts.push(
        `Conflicting owner reports for ${agent}: first reports ${ownerA}, second reports ${ownerB}.`,
      );
    }
  }
  if (a.serverPrincipal && b.serverPrincipal && a.serverPrincipal !== b.serverPrincipal) {
    crossConflicts.push(
      `Conflicting organisation/principal in status: first reports "${a.serverPrincipal}", second reports "${b.serverPrincipal}". They may be connected to different roots.`,
    );
  }
  if (crossConflicts.length > 0) {
    return {
      verdict: 'unverified',
      headline: 'Unverified caller report',
      summary:
        'The two caller reports contradict each other, so their identity relationship cannot be established.',
      guidance:
        'Confirm both clients point to the same root and re-run the read-only status check.',
      notes: crossConflicts,
      trustExplanation,
      evidenceExplanation,
      limitations: LIMITATIONS,
      first,
      second,
    };
  }

  // 1. Same actor
  if (a.actor === b.actor) {
    const identical = sameChain(a.chain, b.chain);
    const notes: string[] = [];
    if (!a.hasOwners || !b.hasOwners) {
      notes.push(
        'Owner records (author.owners) were omitted on at least one report; chain and actor match as reported.',
      );
    }
    return {
      verdict: 'same_actor',
      headline: 'Same actor',
      summary: identical
        ? `Both configurations operate as the same actor (${a.actor}) with the same chain (${formatChain(a.chain)}). This matches a copied configuration or an intentionally shared identity.`
        : `Both configurations end at the same actor (${a.actor}), acting through different chains (${formatChain(a.chain)} vs ${formatChain(b.chain)}).`,
      guidance: identical
        ? 'If you did not intend to share one identity, give the second client its own agent identity (or a separate credential on a hosted server). Intentional shared setups are allowed, but writes from both clients will share the same actor attribution.'
        : `Check whether sharing ${a.actor} across different callers is intentional. Intentional shared setups are allowed, and writes from both clients still record ${a.actor} as the actor.`,
      notes,
      trustExplanation,
      evidenceExplanation,
      limitations: LIMITATIONS,
      first,
      second,
    };
  }

  // 2. Shared owner with distinct agents / actors
  const ownerA = actorOwner(a);
  const ownerB = actorOwner(b);
  const sharedPrincipal = a.principal === b.principal ? a.principal : undefined;
  const sharedActorOwner =
    ownerA && ownerB && ownerA === ownerB
      ? ownerA
      : a.principal.startsWith('person:') && ownerB === a.principal
        ? a.principal
        : b.principal.startsWith('person:') && ownerA === b.principal
          ? b.principal
          : undefined;

  if (sharedPrincipal || sharedActorOwner) {
    const shared = sharedActorOwner ?? sharedPrincipal ?? a.principal;
    const notes: string[] = [];
    if (sharedPrincipal && (!a.hasOwners || !b.hasOwners)) {
      notes.push(
        `Shared principal (${sharedPrincipal}) comes from the reported chains; author.owners was omitted on at least one report.`,
      );
    }
    if (!sharedPrincipal && sharedActorOwner) {
      notes.push(
        `Both agents are owned by ${sharedActorOwner} while acting for different callers (${a.principal} and ${b.principal}).`,
      );
    }
    return {
      verdict: 'shared_owner_distinct_agents',
      headline: 'Shared owner with distinct agents',
      summary: `Distinct actors (${a.actor} and ${b.actor}) operate under the same owner (${shared}).`,
      guidance:
        'Each client keeps its own actor attribution while following the shared owner’s scope rules. Use Check two assistants if you also need to verify that both clients read the same shared note on this root.',
      notes,
      trustExplanation,
      evidenceExplanation,
      limitations: LIMITATIONS,
      first,
      second,
    };
  }

  // 3. Missing owner evidence when a standalone agent could be owned by the other side
  const missingStandaloneOwner =
    (a.principal.startsWith('agent:') && !ownerA) || (b.principal.startsWith('agent:') && !ownerB);
  if (missingStandaloneOwner) {
    return {
      verdict: 'missing',
      headline: 'Missing identity evidence',
      summary: `The reports name distinct actors (${a.actor} and ${b.actor}), but author.owners was omitted for a standalone agent. Missing owner evidence is not a negative result—it cannot distinguish a shared owner from independent principals.`,
      guidance:
        'Run status with {"verbosity":"detailed"} on both clients so author.owners is included.',
      notes: [
        `First assistant: ${formatChain(a.chain)}${ownerA ? ` (owner ${ownerA})` : ' (owner not reported)'}`,
        `Second assistant: ${formatChain(b.chain)}${ownerB ? ` (owner ${ownerB})` : ' (owner not reported)'}`,
      ],
      trustExplanation,
      evidenceExplanation,
      limitations: LIMITATIONS,
      first,
      second,
    };
  }

  // 4. Independent principals
  const notes: string[] = [];
  if ((a.actor.startsWith('agent:') && !ownerA) || (b.actor.startsWith('agent:') && !ownerB)) {
    notes.push(
      'Owner records (author.owners) were omitted on at least one report, so shared team ownership of the agents was not checked.',
    );
  }
  return {
    verdict: 'independent_principals',
    headline: 'Independent principals',
    summary: `The two observations belong to independent principals (${a.principal} via ${a.actor}, and ${b.principal} via ${b.actor}) with distinct actors.`,
    guidance:
      'Independent principals keep separate private vaults and separate attribution. Shared visibility still requires a shared vault (org or team) on the same root.',
    notes,
    trustExplanation,
    evidenceExplanation,
    limitations: LIMITATIONS,
    first,
    second,
  };
}
