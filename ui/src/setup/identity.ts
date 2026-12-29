import type { ActivityWrite, Author, IdentityTrust, Session } from '../api/generated';

const CALLER_IDENTITY = /^(person|agent):([a-z0-9][a-zA-Z0-9-]*)$/;
const OWNER_IDENTITY = /^(person|team):([a-z0-9][a-zA-Z0-9-]*)$/;
const AGENT_IDENTITY = /^agent:([a-z0-9][a-zA-Z0-9-]*)$/;
const SAFE_LABEL = /^[a-zA-Z0-9._-]{1,64}$/;
const MAX_JSON_DEPTH = 64;

// Reject pasted bearer tokens or credential snippets anywhere in text, without echoing them.
const CREDENTIAL_PATTERN =
  /exg_[0-9a-f]{12}_[0-9a-f]{8,}|authorization\s*:\s*bearer|^\s*bearer\s+\S+|bearer\s+exg_|#token=\S+|"(?:token|access_token|bearer_token|api_key)"\s*:\s*"[^"]+"/i;

export const IDENTITY_PROMPT =
  'Read only with exograph MCP. No writes, shell or other tools. Do not include tokens, credentials, secrets or note text. Call status with {"verbosity":"detailed"}. If status fails or is cut short, return UNKNOWN. Otherwise return only a JSON object with "server" ("principal", "agent", "chain", "identity_trust") from status.server and "author" ("actor", "chain", "owners", "identity_trust", "kind", "origin") from status.author when present.';

const JSON_ESCAPE = /\\(?:u([0-9a-fA-F]{4})|(["\\/bfnrt]))/g;
const SIMPLE_ESCAPES: Record<string, string> = {
  '"': '"',
  '\\': '\\',
  '/': '/',
  b: '\b',
  f: '\f',
  n: '\n',
  r: '\r',
  t: '\t',
};

// One pass of JSON string decoding over the whole text, whether or not it parses.
function decodeJsonEscapes(text: string): string {
  return text.replace(JSON_ESCAPE, (_match, hex: string | undefined, simple: string) =>
    hex === undefined ? (SIMPLE_ESCAPES[simple] ?? simple) : String.fromCharCode(parseInt(hex, 16)),
  );
}

// A JSON escape can spell any character of a credential (exg\u005f… decodes to exg_…), so
// the text is judged as written and as it decodes. Decoding repeats until nothing changes,
// which also covers JSON kept as a string inside JSON; every pass that changes the text
// shortens it, so this ends.
export function looksLikeCredential(raw: string): boolean {
  let text = raw;
  for (;;) {
    if (CREDENTIAL_PATTERN.test(text)) return true;
    const decoded = decodeJsonEscapes(text);
    if (decoded === text) return false;
    text = decoded;
  }
}

export type ObservationSource = 'report' | 'observed';

export type IdentityRecord = {
  chain: string[];
  actor: string;
  principal: string;
  owners: Record<string, string>;
  hasOwners: boolean;
  hasAuthor: boolean;
  identity_trust: IdentityTrust;
  source: ObservationSource;
  sourceDetail: string;
  observationId?: string;
  identityKey?: string;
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
  | 'shared_principal_distinct_owners'
  | 'independent_principals'
  | 'unverified'
  | 'missing';

export type CompareOptions = {
  hasSharedCheck?: boolean;
  sessionMode?: Session['mode'];
};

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
  identityKey: string;
  label: string;
  payload: string;
  vault: string;
};

export type ObservedWritersSummary = {
  options: ObservedWriterOption[];
  distinctIdentities: number;
  inspected: number;
  skippedTruncated: number;
  skippedNonAssistant: number;
  skippedImplicit: number;
  skippedInvalid: number;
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

function safeDiagnosticValue(value: string): string | null {
  return !looksLikeCredential(value) && SAFE_LABEL.test(value) ? value : null;
}

export function formatChain(chain: readonly string[]): string {
  return chain.join(' → ');
}

function sameChain(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((item, index) => item === b[index]);
}

function sameOwners(a: Record<string, string>, b: Record<string, string>): boolean {
  const keysA = Object.keys(a).sort();
  const keysB = Object.keys(b).sort();
  return (
    keysA.length === keysB.length &&
    keysA.every((key, index) => key === keysB[index] && a[key] === b[key])
  );
}

type JsonScanResult = 'ok' | 'duplicate_key' | 'too_deep';

// Iteratively scans syntactically valid JSON text to detect duplicate property names
// in any object and enforce a nesting cap without risking JS call-stack overflow.
function scanJsonStructure(text: string): JsonScanResult {
  type Frame =
    | { kind: 'object'; state: 'key_or_end' | 'key' | 'after_value'; keys: Set<string> }
    | { kind: 'array'; state: 'value_or_end' | 'after_value' };

  let pos = 0;
  const len = text.length;
  const stack: Frame[] = [];
  let expectValue = true;

  function skipWs() {
    while (pos < len) {
      const ch = text[pos];
      if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r') pos += 1;
      else break;
    }
  }

  function readString(): string {
    const start = pos;
    pos += 1; // opening quote
    while (pos < len) {
      const ch = text[pos];
      if (ch === '\\') {
        pos += 2;
      } else if (ch === '"') {
        pos += 1;
        return JSON.parse(text.slice(start, pos)) as string;
      } else {
        pos += 1;
      }
    }
    return '';
  }

  while (pos < len) {
    skipWs();
    if (pos >= len) break;

    if (expectValue) {
      const ch = text[pos];
      if (ch === '{') {
        if (stack.length >= MAX_JSON_DEPTH) return 'too_deep';
        pos += 1;
        stack.push({ kind: 'object', state: 'key_or_end', keys: new Set<string>() });
        expectValue = false;
      } else if (ch === '[') {
        if (stack.length >= MAX_JSON_DEPTH) return 'too_deep';
        pos += 1;
        stack.push({ kind: 'array', state: 'value_or_end' });
        expectValue = false;
      } else if (ch === '"') {
        readString();
        expectValue = false;
      } else {
        while (pos < len) {
          const c = text[pos];
          if (
            c === ',' ||
            c === '}' ||
            c === ']' ||
            c === ' ' ||
            c === '\t' ||
            c === '\n' ||
            c === '\r'
          ) {
            break;
          }
          pos += 1;
        }
        expectValue = false;
      }
      continue;
    }

    const top = stack[stack.length - 1];
    if (!top) break;

    if (top.kind === 'object') {
      if (top.state === 'key_or_end' && text[pos] === '}') {
        pos += 1;
        stack.pop();
        continue;
      }
      if (top.state === 'key_or_end' || top.state === 'key') {
        if (text[pos] !== '"') return 'ok';
        const key = readString();
        if (top.keys.has(key)) return 'duplicate_key';
        top.keys.add(key);
        skipWs();
        if (text[pos] === ':') pos += 1;
        top.state = 'after_value';
        expectValue = true;
        continue;
      }
      // after_value
      if (text[pos] === ',') {
        pos += 1;
        top.state = 'key';
      } else if (text[pos] === '}') {
        pos += 1;
        stack.pop();
      } else {
        return 'ok';
      }
    } else {
      if (top.state === 'value_or_end') {
        if (text[pos] === ']') {
          pos += 1;
          stack.pop();
        } else {
          top.state = 'after_value';
          expectValue = true;
        }
        continue;
      }
      // after_value
      if (text[pos] === ',') {
        pos += 1;
        expectValue = true;
      } else if (text[pos] === ']') {
        pos += 1;
        stack.pop();
      } else {
        return 'ok';
      }
    }
  }

  return 'ok';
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
  label: string,
  chain: readonly string[] | undefined,
  conflicts: string[],
): { present: boolean; owners: Record<string, string> } {
  if (value === undefined) return { present: false, owners: {} };
  if (!isObject(value)) {
    conflicts.push(`${label} must be an object mapping agents to owners.`);
    return { present: true, owners: {} };
  }
  const owners: Record<string, string> = {};
  const first = chain?.[0];
  for (const [agent, owner] of Object.entries(value)) {
    if (!AGENT_IDENTITY.test(agent)) {
      conflicts.push(`${label} contains an invalid agent identity key.`);
      continue;
    }
    if (typeof owner !== 'string' || !OWNER_IDENTITY.test(owner)) {
      conflicts.push(`${label} for ${agent} must be a person or team identity.`);
      continue;
    }
    if (chain && !chain.includes(agent)) {
      conflicts.push(`${label} names ${agent}, which is not in the reported chain.`);
      continue;
    }
    if (first?.startsWith('person:') && owner.startsWith('person:') && owner !== first) {
      conflicts.push(`${label} reports ${agent} owned by ${owner}, which cannot act for ${first}.`);
      continue;
    }
    if (first?.startsWith('agent:') && agent !== first && owner.startsWith('person:')) {
      conflicts.push(`${label} reports ${agent} owned by ${owner}, which cannot act for ${first}.`);
      continue;
    }
    owners[agent] = owner;
  }
  return { present: true, owners };
}

export function credentialRejectedObservation(): ParsedObservation {
  return {
    status: 'unverified',
    reason: 'credential_pasted',
    message:
      'Looks like a credential or bearer token. Setup never asks for credentials; the value was cleared and not kept. Paste only the read-only status JSON.',
    conflicts: ['Credential-like text was rejected without keeping or echoing it.'],
  };
}

export function parseCallerObservation(
  raw: string,
  source: ObservationSource = 'report',
  sourceDetail = 'Self-reported paste',
  observationId?: string,
  identityKey?: string,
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
  if (looksLikeCredential(trimmed)) {
    return credentialRejectedObservation();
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
  const scan = scanJsonStructure(trimmed);
  if (scan === 'too_deep') {
    return {
      status: 'unverified',
      reason: 'invalid_format',
      message: 'The caller report JSON is nested too deeply to inspect safely.',
      conflicts: ['JSON nesting depth exceeds the supported limit.'],
    };
  }
  if (scan === 'duplicate_key') {
    return {
      status: 'unverified',
      reason: 'conflict',
      message:
        'The caller report JSON repeats a property name, which can hide conflicting identity fields.',
      conflicts: ['JSON object contains duplicate property names.'],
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

  const actors: Array<{ label: string; value: string }> = [];
  for (const [label, value] of [
    ['actor', parsed.actor],
    ['author.actor', author?.actor],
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

  const agents: Array<{ label: string; value: string }> = [];
  for (const [label, value] of [
    ['agent', parsed.agent],
    ['status.server.agent', server?.agent],
  ] as const) {
    if (value === undefined) continue;
    if (typeof value !== 'string' || !value.trim()) {
      conflicts.push(`${label} must be a non-empty name.`);
    } else {
      agents.push({ label, value });
      if (effectiveActor && value !== identityName(effectiveActor)) {
        const safe = safeDiagnosticValue(value);
        conflicts.push(
          safe
            ? `Reported ${label} (${safe}) does not match the actor (${effectiveActor}).`
            : `Reported ${label} does not match the actor (${effectiveActor}).`,
        );
      }
    }
  }
  if (agents.length === 2 && agents[0] && agents[1] && agents[0].value !== agents[1].value) {
    conflicts.push(
      `Conflicting agent fields: ${agents[0].label} disagrees with ${agents[1].label}.`,
    );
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

  const kinds: Array<{ label: string; value: Author['kind'] }> = [];
  for (const [label, value] of [
    ['kind', parsed.kind],
    ['author.kind', author?.kind],
  ] as const) {
    if (value === undefined) continue;
    if (!isAuthorKind(value)) {
      conflicts.push(`${label} is not a supported author kind.`);
    } else {
      kinds.push({ label, value });
      if (effectiveActor?.startsWith('person:') && value === 'ai') {
        conflicts.push(`Actor ${effectiveActor} is a person, but ${label} is "ai".`);
      }
      if (effectiveActor?.startsWith('agent:') && value === 'human') {
        conflicts.push(`Actor ${effectiveActor} is an agent, but ${label} is "human".`);
      }
    }
  }
  if (kinds.length === 2 && kinds[0] && kinds[1] && kinds[0].value !== kinds[1].value) {
    conflicts.push(
      `Conflicting kind fields: ${kinds[0].label} (${kinds[0].value}) disagrees with ${kinds[1].label} (${kinds[1].value}).`,
    );
  }
  const kind = kinds[0]?.value;

  const origins: Array<{ label: string; value: 'record' | 'implicit' }> = [];
  for (const [label, value] of [
    ['origin', parsed.origin],
    ['author.origin', author?.origin],
  ] as const) {
    if (value === undefined) continue;
    if (value !== 'record' && value !== 'implicit') {
      conflicts.push(`${label} must be "record" or "implicit".`);
    } else {
      origins.push({ label, value });
    }
  }
  if (origins.length === 2 && origins[0] && origins[1] && origins[0].value !== origins[1].value) {
    conflicts.push(
      `Conflicting origin fields: ${origins[0].label} (${origins[0].value}) disagrees with ${origins[1].label} (${origins[1].value}).`,
    );
  }
  const origin = origins[0]?.value;

  // Validate both top-level and author.owners when supplied and reject disagreements.
  const topOwners = validateOwners(parsed.owners, 'owners', chain, conflicts);
  const authorOwners = validateOwners(author?.owners, 'author.owners', chain, conflicts);
  if (
    topOwners.present &&
    authorOwners.present &&
    !sameOwners(topOwners.owners, authorOwners.owners)
  ) {
    conflicts.push('Conflicting ownership records: owners disagrees with author.owners.');
  }
  const hasOwners = topOwners.present || authorOwners.present;
  const owners = authorOwners.present ? authorOwners.owners : topOwners.owners;

  // Every agent in the chain must have a recorded owner for a complete write-author record.
  const allAgentsOwned = Boolean(
    chain?.every((id) => !id.startsWith('agent:') || Boolean(owners[id])),
  );
  const completeNestedAuthor = Boolean(
    author &&
    author.actor !== undefined &&
    author.chain !== undefined &&
    authorOwners.present &&
    allAgentsOwned &&
    author.identity_trust !== undefined &&
    author.kind !== undefined &&
    author.origin === 'record',
  );
  const completeTopAuthor =
    !server &&
    !author &&
    parsed.actor !== undefined &&
    parsed.chain !== undefined &&
    topOwners.present &&
    allAgentsOwned &&
    parsed.identity_trust !== undefined &&
    parsed.kind !== undefined &&
    parsed.origin === 'record';
  const hasAuthor = completeNestedAuthor || completeTopAuthor;

  const principals: Array<{ label: string; value: string }> = [];
  for (const [label, value] of [
    ['principal', parsed.principal],
    ['status.server.principal', server?.principal],
  ] as const) {
    if (value === undefined) continue;
    if (typeof value !== 'string' || !value.trim()) {
      conflicts.push(`${label} must be a non-empty organisation or principal name.`);
    } else {
      principals.push({ label, value: value.trim() });
    }
  }
  if (
    principals.length === 2 &&
    principals[0] &&
    principals[1] &&
    principals[0].value !== principals[1].value
  ) {
    conflicts.push(
      `Conflicting server principal fields: ${principals[0].label} disagrees with ${principals[1].label}.`,
    );
  }
  const serverPrincipal = principals[0]?.value;

  const rawHarness = author?.harness ?? parsed.harness;
  const harness =
    typeof rawHarness === 'string' && rawHarness.trim() ? rawHarness.trim() : undefined;
  const rawModel = author?.model ?? parsed.model;
  const model = typeof rawModel === 'string' && rawModel.trim() ? rawModel.trim() : undefined;

  if (conflicts.length > 0) {
    return {
      status: 'unverified',
      reason: 'conflict',
      message: conflicts[0] ?? 'The caller report contains conflicting fields.',
      conflicts,
    };
  }

  if (origin === 'implicit') {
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
    hasAuthor,
    identity_trust: trust,
    source,
    sourceDetail,
    ...(observationId ? { observationId } : {}),
    ...(identityKey ? { identityKey } : {}),
    ...(serverPrincipal ? { serverPrincipal } : {}),
    ...(kind ? { kind } : {}),
    ...(harness ? { harness } : {}),
    ...(model ? { model } : {}),
  };
  return { status: 'ok', record };
}

// Keep only the identity fields needed for comparison (never optional harness/model metadata).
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
    },
  });
}

export function distinctObservedWriters(writes: readonly ActivityWrite[]): ObservedWritersSummary {
  const retained = new Map<string, { index: number; complete: boolean }>();
  const distinctIdentityKeys = new Set<string>();
  const options: ObservedWriterOption[] = [];
  let skippedTruncated = 0;
  let skippedNonAssistant = 0;
  let skippedImplicit = 0;
  let skippedInvalid = 0;
  for (const write of writes) {
    const { author } = write;
    if (write.cut || author.cut) {
      skippedTruncated += 1;
      continue;
    }
    if (!author.chain.length || !author.actor.startsWith('agent:') || author.kind === 'human') {
      skippedNonAssistant += 1;
      continue;
    }
    if (author.origin === 'implicit') {
      skippedImplicit += 1;
      continue;
    }
    const payload = serializeAuthorObservation(author);
    const label = `${formatChain(author.chain)} · ${author.identity_trust} (${write.vault})`;
    if (looksLikeCredential(payload) || looksLikeCredential(label)) {
      skippedInvalid += 1;
      continue;
    }
    // A writer identity is its chain. The key leaves out vault and trust, so one writer across
    // vaults or trust modes is counted once and cannot masquerade as two live client
    // configurations. It also leaves out the owners: they are recorded as they were at the time
    // of writing (Contract 7.5), so records of one chain can differ in them or lack them.
    const identityKey = JSON.stringify([author.actor, author.chain]);
    // Option key includes vault and trust so refresh reconciliation preserves accurate source metadata.
    const key = JSON.stringify([write.vault, author.identity_trust, identityKey]);
    const option = { key, identityKey, label, payload, vault: write.vault };
    const complete = author.chain.every(
      (id) => !id.startsWith('agent:') || Boolean(author.owners[id]),
    );
    const kept = retained.get(key);
    if (kept) {
      // One entry per chain, vault and trust: the first record with an owner for every agent
      // in the chain, or else the first record. Records are never merged.
      if (!kept.complete && complete) {
        options[kept.index] = option;
        kept.complete = true;
      }
      continue;
    }
    retained.set(key, { index: options.length, complete });
    distinctIdentityKeys.add(identityKey);
    options.push(option);
  }
  return {
    options,
    distinctIdentities: distinctIdentityKeys.size,
    inspected: writes.length,
    skippedTruncated,
    skippedNonAssistant,
    skippedImplicit,
    skippedInvalid,
  };
}

// "none" is a fact only for a person alone, who has no owners (Contract 7.5). An agent
// without an owner in the observation is missing evidence, not an agent nobody owns.
export function describeOwners(record: IdentityRecord): string {
  const agents = record.chain.filter((id) => id.startsWith('agent:'));
  if (agents.length === 0) return 'none';
  const known = agents.flatMap((agent) => {
    const owner = record.owners[agent];
    return owner ? [`${agent} → ${owner}`] : [];
  });
  const unknown = agents.filter((agent) => !record.owners[agent]);
  if (unknown.length === 0) return known.join(', ');
  const missing = record.hasOwners
    ? `not recorded for ${unknown.join(', ')} (missing evidence)`
    : 'not reported (missing evidence)';
  return [...known, missing].join(', ');
}

function actorOwner(record: IdentityRecord): string | undefined {
  if (record.actor.startsWith('person:')) return record.actor;
  return record.owners[record.actor];
}

function explainTrust(first: ParsedObservation, second: ParsedObservation): string {
  // Never attribute server authentication to incomplete or unverified observations.
  if (first.status !== 'ok' || second.status !== 'ok') {
    return 'Local trust (local) comes from stdio launch settings (--as/--for) and proves nothing about which app ran. Credential-backed trust (credential) indicates a hosted server authenticated a caller’s chain from a bearer credential checked on every request; pasted replies remain self-reported and status does not identify a credential ID.';
  }
  const t1 = first.record.identity_trust;
  const t2 = second.record.identity_trust;
  const bothObserved = first.record.source === 'observed' && second.record.source === 'observed';

  if (t1 === 'credential' && t2 === 'credential') {
    if (bothObserved) {
      return 'Credential-backed trust (credential): both historical writes were recorded on this server with credential-backed trust, meaning the hosted server authenticated each write’s chain from a bearer credential checked on every request. Recorded authors do not identify which credential ID was used or which app holds the token.';
    }
    return 'Reported credential-backed trust (credential): on a hosted server, credential trust means the server authenticated a caller’s chain from a bearer credential checked on every request. Because pasted replies are self-reported, this page cannot independently verify server authentication, which credential ID was used, or whether two clients share one token or hold separate credentials for the same chain.';
  }
  if (t1 === 'local' && t2 === 'local') {
    return 'Local trust (local): over local stdio, the server applies --as and --for from launch settings. It enforces vault reach for answers, but does not authenticate the caller or prove which application ran.';
  }
  return 'Mixed trust (credential and local): credential trust denotes a hosted server authenticating a caller’s chain from a bearer credential checked on every request (self-reported if pasted), while local trust comes from local stdio launch settings (--as/--for). Trust in the comparison is bounded by the local side, which is not authenticated.';
}

// One historical record selected for both sides is one write, whatever its trust.
function explainSingleRecordTrust(record: IdentityRecord): string {
  if (record.identity_trust === 'credential') {
    return 'Credential-backed trust (credential): the one selected historical write was recorded on this server with credential-backed trust, meaning the hosted server authenticated that write’s chain from a bearer credential checked on every request. A recorded author does not identify which credential ID was used or which app holds the token.';
  }
  return 'Local trust (local): the one selected historical write was recorded over local stdio, where the server applies --as and --for from launch settings. It does not authenticate the caller or prove which application ran.';
}

function explainEvidence(first: ParsedObservation, second: ParsedObservation): string {
  const firstObserved = first.status === 'ok' && first.record.source === 'observed';
  const secondObserved = second.status === 'ok' && second.record.source === 'observed';
  const firstReport = first.status === 'ok' && first.record.source === 'report';
  const secondReport = second.status === 'ok' && second.record.source === 'report';

  if (firstObserved && secondObserved) {
    return 'Both observations came from historical write records read from this server within your read access boundary. Historical writes establish recorded attribution at write time, not which live client applications produced them.';
  }
  if ((firstObserved && secondReport) || (secondObserved && firstReport)) {
    return 'One observation came from a historical write record on this server within your read access boundary; the other is a self-reported paste that this page cannot independently verify.';
  }
  if (firstObserved || secondObserved) {
    return 'Only one side has a server-observed historical write record; the other side has no valid observation, so the comparison is incomplete.';
  }
  return 'Pasted replies are self-reported. This page cannot independently verify which application produced a pasted reply or that both replies came from the same server root.';
}

function explainVisibilityStep(hasSharedCheck: boolean, sessionMode: Session['mode']): string {
  if (hasSharedCheck) {
    return 'use Check two assistants for a shared note marker';
  }
  if (sessionMode === 'hosted') {
    return 'confirm both clients point to the same server URL and can read the same shared vault (org or team)';
  }
  return 'compare each client’s absolute --root path and verify both can read the same shared vault (org or team)';
}

function explainLimitations(hasSharedCheck: boolean, sessionMode: Session['mode']): string {
  const sharedVisibility = explainVisibilityStep(hasSharedCheck, sessionMode);
  return `This check compares reported or recorded caller identities only. It does not prove shared root visibility (${sharedVisibility}), does not block intentional shared setups, and cannot tell two separate credentials for the same chain apart from one copied token; audit issued credentials with exograph credential list on the host alongside each client’s configuration.`;
}

function checkCrossOwnership(
  source: IdentityRecord,
  sourceLabel: string,
  target: IdentityRecord,
  targetLabel: string,
  conflicts: string[],
) {
  for (const [agentId, ownerId] of Object.entries(source.owners)) {
    if (!target.chain.includes(agentId)) continue;
    if (
      target.principal.startsWith('person:') &&
      ownerId.startsWith('person:') &&
      ownerId !== target.principal
    ) {
      conflicts.push(
        `Conflicting ownership for ${agentId}: ${sourceLabel} reports owner ${ownerId}, which cannot act for ${target.principal} in ${targetLabel}.`,
      );
    } else if (
      target.principal.startsWith('agent:') &&
      agentId !== target.principal &&
      ownerId.startsWith('person:')
    ) {
      conflicts.push(
        `Conflicting ownership for ${agentId}: ${sourceLabel} reports owner ${ownerId}, which cannot act for ${target.principal} in ${targetLabel}.`,
      );
    }
  }
}

export function compareIdentities(
  first: ParsedObservation,
  second: ParsedObservation,
  options: CompareOptions = {},
): IdentityComparison {
  const hasSharedCheck = options.hasSharedCheck ?? false;
  const sessionMode = options.sessionMode ?? 'local';
  const trustExplanation = explainTrust(first, second);
  const evidenceExplanation = explainEvidence(first, second);
  const limitations = explainLimitations(hasSharedCheck, sessionMode);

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
      limitations,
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
        'Collect a complete read-only status observation (including server fields, chain, identity_trust, and author.owners) from both assistants, or load recorded assistant writers from vaults you can read.',
      notes,
      trustExplanation,
      evidenceExplanation,
      limitations,
      first,
      second,
    };
  }

  const a = first.record;
  const b = second.record;
  const bothHaveAuthor = a.hasAuthor && b.hasAuthor;
  const partialAuthorNote =
    'A complete write-author record (status.author with owners for every agent in the chain) was not present on at least one report (which also occurs when a caller cannot write or when concise status was run), so this establishes reported caller identity only—not write permission or write attribution.';

  // Selecting the exact same historical write entry or two historical writes by the exact same
  // recorded writer identity (across vaults or trust modes) cannot establish two live configurations.
  if (a.source === 'observed' && b.source === 'observed') {
    if (a.observationId && a.observationId === b.observationId) {
      return {
        verdict: 'missing',
        headline: 'Missing identity evidence',
        summary:
          'The same server-observed writer entry was selected for both assistants. One historical writer record cannot establish what a second client configuration uses; missing second-client evidence is not a negative result.',
        guidance:
          'Select a second distinct recorded writer, or paste a read-only status reply from the second assistant.',
        notes: [`Selected recorded identity: ${formatChain(a.chain)} (${a.identity_trust}).`],
        trustExplanation: explainSingleRecordTrust(a),
        evidenceExplanation:
          'The same historical write record from this server was selected for both assistants, so only one server-observed record is present and no second configuration was observed.',
        limitations,
        first,
        second,
      };
    }
    if (a.identityKey && a.identityKey === b.identityKey) {
      return {
        verdict: 'missing',
        headline: 'Missing identity evidence',
        summary: `Both selected historical entries record the same writer identity (${formatChain(a.chain)}). Multiple historical writes by one identity—even across vaults or trust modes—cannot establish whether two live client configurations exist; missing second-client evidence is not a negative result.`,
        guidance:
          'To test whether two live client configurations share this identity, paste a read-only status reply from at least one live assistant.',
        notes: [
          `First selection: ${a.sourceDetail} (${a.identity_trust}).`,
          `Second selection: ${b.sourceDetail} (${b.identity_trust}).`,
        ],
        trustExplanation,
        evidenceExplanation:
          'Both selections come from historical write records of the same recorded writer identity, which cannot establish whether two separate client configurations produced them.',
        limitations,
        first,
        second,
      };
    }
  }

  // Cross-report conflict checks (explicit owner disagreements, Contract 7.3 cross-chain
  // ownership contradictions, and organisation/principal disagreements).
  const crossConflicts: string[] = [];
  for (const [agent, ownerA] of Object.entries(a.owners)) {
    const ownerB = b.owners[agent];
    if (ownerB && ownerB !== ownerA) {
      crossConflicts.push(
        `Conflicting owner reports for ${agent}: first reports ${ownerA}, second reports ${ownerB}.`,
      );
    }
  }
  checkCrossOwnership(a, 'first', b, 'second', crossConflicts);
  checkCrossOwnership(b, 'second', a, 'first', crossConflicts);
  if (a.serverPrincipal && b.serverPrincipal && a.serverPrincipal !== b.serverPrincipal) {
    const safeA = safeDiagnosticValue(a.serverPrincipal);
    const safeB = safeDiagnosticValue(b.serverPrincipal);
    crossConflicts.push(
      safeA && safeB
        ? `Conflicting organisation/principal in status: first reports "${safeA}", second reports "${safeB}". They may be connected to different roots.`
        : 'Conflicting organisation/principal in status between the two reports. They may be connected to different roots.',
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
      limitations,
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
        identical
          ? 'Owner records (author.owners) were omitted on at least one report; chain and actor match as reported.'
          : 'Owner records (author.owners) were omitted on at least one report; both chains end at the same actor.',
      );
    }
    if (!bothHaveAuthor) {
      notes.push(partialAuthorNote);
    }
    const attributionClause = bothHaveAuthor
      ? 'Intentional shared setups are allowed, though writes from both clients will share the same actor attribution.'
      : 'Intentional shared setups are allowed; if either caller is later granted write access under this identity, its writes will record this actor.';
    let remediation: string;
    if (a.identity_trust === 'credential' && b.identity_trust === 'credential') {
      remediation = `If you did not intend to share one identity, issue a credential bound to a distinct agent identity for one of the clients (issuing another credential for the same chain keeps the same actor identity). ${attributionClause}`;
    } else if (a.identity_trust === 'local' && b.identity_trust === 'local') {
      remediation = `If you did not intend to share one identity, configure one of the clients with its own --as agent identity in its local MCP registration. ${attributionClause}`;
    } else {
      const localSide = a.identity_trust === 'local' ? 'first' : 'second';
      const credSide = a.identity_trust === 'credential' ? 'first' : 'second';
      remediation = `If you did not intend to share one identity, either update the ${localSide} assistant’s local MCP launch settings (--as agent:<name>) or issue a credential bound to a distinct agent identity for the ${credSide} assistant (issuing another credential for the same chain keeps the same actor identity). ${attributionClause}`;
    }
    return {
      verdict: 'same_actor',
      headline: 'Same actor',
      summary: identical
        ? `Both observations operate as the same actor (${a.actor}) with the same chain (${formatChain(a.chain)}). This matches a copied configuration or an intentionally shared identity.`
        : `Both observations end at the same actor (${a.actor}), acting through different chains (${formatChain(a.chain)} vs ${formatChain(b.chain)}).`,
      guidance: identical
        ? remediation
        : `Check whether sharing ${a.actor} across different callers is intentional. ${attributionClause}`,
      notes,
      trustExplanation,
      evidenceExplanation,
      limitations,
      first,
      second,
    };
  }

  // 2. Distinct actors: keep delegated principal (chain[0]) distinct from recorded actor owner.
  const ownerA = actorOwner(a);
  const ownerB = actorOwner(b);
  const sameDelegatedPrincipal = a.principal === b.principal;
  const bothOwnersKnown = Boolean(ownerA && ownerB);
  const bothAgents = a.actor.startsWith('agent:') && b.actor.startsWith('agent:');

  // Explicitly shared recorded owner (or person acting directly alongside an agent they own)
  const sharedRecordedOwner =
    ownerA && ownerB && ownerA === ownerB
      ? ownerA
      : !ownerB && a.actor.startsWith('person:') && b.owners[b.actor] === a.actor
        ? a.actor
        : !ownerA && b.actor.startsWith('person:') && a.owners[a.actor] === b.actor
          ? b.actor
          : undefined;

  if (sharedRecordedOwner) {
    const notes: string[] = [];
    if (!sameDelegatedPrincipal) {
      notes.push(
        `Both callers share recorded owner ${sharedRecordedOwner} while acting for different callers (${a.principal} and ${b.principal}).`,
      );
    }
    if (!bothHaveAuthor) notes.push(partialAuthorNote);
    const visibilityAdvice = hasSharedCheck
      ? 'Use Check two assistants if you also need to verify that both clients read the same shared note on this root.'
      : sessionMode === 'hosted'
        ? 'To check shared visibility on a hosted server, confirm both clients point to the same server URL and can read the same shared vault (org or team).'
        : 'To check shared visibility on a local root, compare each client’s absolute --root path and verify both can read the same shared vault (org or team).';
    if (bothAgents) {
      return {
        verdict: 'shared_owner_distinct_agents',
        headline: 'Shared owner with distinct agents',
        summary: `Distinct agents (${a.actor} and ${b.actor}) share the same recorded owner (${sharedRecordedOwner}).`,
        guidance: bothHaveAuthor
          ? `Each client keeps its own actor attribution while sharing the recorded owner (${sharedRecordedOwner}). ${visibilityAdvice}`
          : `Both reports show distinct agent identities under the recorded owner (${sharedRecordedOwner}); write permission was not established by both reports. ${visibilityAdvice}`,
        notes,
        trustExplanation,
        evidenceExplanation,
        limitations,
        first,
        second,
      };
    }
    const personActor = a.actor.startsWith('person:') ? a.actor : b.actor;
    const agentActor = a.actor.startsWith('agent:') ? a.actor : b.actor;
    return {
      verdict: 'shared_owner_distinct_agents',
      headline: 'Shared owner (person and owned agent)',
      summary: `One observation is ${personActor} acting directly and the other is ${agentActor}, which is owned by ${sharedRecordedOwner}.`,
      guidance: bothHaveAuthor
        ? `Direct human calls and agent calls keep distinct actor attribution under ${sharedRecordedOwner}. ${visibilityAdvice}`
        : `Direct human and agent identities are distinct under ${sharedRecordedOwner}; write permission was not established by both reports. ${visibilityAdvice}`,
      notes,
      trustExplanation,
      evidenceExplanation,
      limitations,
      first,
      second,
    };
  }

  // If both recorded owners are known and differ:
  if (bothOwnersKnown && ownerA && ownerB && ownerA !== ownerB) {
    if (sameDelegatedPrincipal) {
      const notes = [
        `Delegated principal: ${a.principal}.`,
        ...(bothAgents
          ? [`Recorded owners: ${a.actor} → ${ownerA}, ${b.actor} → ${ownerB}.`]
          : [
              `Direct caller: ${a.actor.startsWith('person:') ? a.actor : b.actor}; agent owner: ${a.actor.startsWith('agent:') ? a.actor : b.actor} → ${a.actor.startsWith('agent:') ? ownerA : ownerB}.`,
            ]),
        ...(!bothHaveAuthor ? [partialAuthorNote] : []),
      ];
      if (bothAgents) {
        return {
          verdict: 'shared_principal_distinct_owners',
          headline: 'Shared principal with distinct agents and different owners',
          summary: `Both observations act for the same delegated principal (${a.principal}), but use distinct agents with different recorded owners (${a.actor} owned by ${ownerA}; ${b.actor} owned by ${ownerB}).`,
          guidance: bothHaveAuthor
            ? 'These agents do not share a recorded owner or identical team ownership, even though both act for the same principal. Their writes keep separate actor attribution and follow each agent’s own ceiling and team grants.'
            : 'These agents act for the same principal with different recorded owners; write permission was not established by both reports.',
          notes,
          trustExplanation,
          evidenceExplanation,
          limitations,
          first,
          second,
        };
      }
      const personActor = a.actor.startsWith('person:') ? a.actor : b.actor;
      const agentActor = a.actor.startsWith('agent:') ? a.actor : b.actor;
      const agentOwner = a.actor.startsWith('agent:') ? ownerA : ownerB;
      return {
        verdict: 'shared_principal_distinct_owners',
        headline: 'Shared principal (person direct and team-owned agent)',
        summary: `Both observations act for ${a.principal}, combining a direct caller (${personActor}) with ${agentActor}, which is owned by ${agentOwner}.`,
        guidance: bothHaveAuthor
          ? 'These callers do not share a single personal agent owner; the agent follows its team owner’s rules and its own ceiling while keeping distinct actor attribution.'
          : 'These callers combine a direct person identity with a team-owned agent; write permission was not established by both reports.',
        notes,
        trustExplanation,
        evidenceExplanation,
        limitations,
        first,
        second,
      };
    }
    return {
      verdict: 'independent_principals',
      headline: 'Independent principals',
      summary: `The two observations belong to independent principals (${a.principal} via ${a.actor}, owned by ${ownerA}; and ${b.principal} via ${b.actor}, owned by ${ownerB}) with distinct actors and distinct recorded owners.`,
      guidance: bothHaveAuthor
        ? 'Independent principals keep separate private vaults and separate attribution. Shared visibility still requires a shared vault (org or team) on the same root.'
        : 'Independent principals keep separate private vaults and distinct reported identities; write permission was not established by both reports. Shared visibility still requires a shared vault (org or team) on the same root.',
      notes: !bothHaveAuthor ? [partialAuthorNote] : [],
      trustExplanation,
      evidenceExplanation,
      limitations,
      first,
      second,
    };
  }

  // At least one agent actor is missing its recorded owner (author.owners): do not guess
  // shared ownership or definitive independence from chain alone.
  const principalRelation = sameDelegatedPrincipal
    ? `Both chains act for the same delegated principal (${a.principal}) with distinct actors (${a.actor} and ${b.actor})`
    : `The chains name different principals (${a.principal} and ${b.principal}) and distinct actors (${a.actor} and ${b.actor})`;
  const unresolvedClause = bothAgents
    ? 'it cannot establish whether the agents share a recorded owner (such as a team owner) or belong to different owners.'
    : `it cannot establish whether ${a.actor.startsWith('person:') ? a.actor : b.actor} owns ${a.actor.startsWith('agent:') ? a.actor : b.actor} or the agent has a different recorded owner.`;
  return {
    verdict: 'missing',
    headline: 'Missing identity evidence',
    summary: `${principalRelation}, but author.owners was omitted for at least one agent. Missing ownership evidence is not a negative result—${unresolvedClause}`,
    guidance:
      'If status was run at concise verbosity, re-run with {"verbosity":"detailed"}. Note that status also omits author (and author.owners) when a caller is not permitted to write; in that case inspect the agent owners in exograph.toml.',
    notes: [
      `First assistant: ${formatChain(a.chain)}${ownerA ? ` (owner ${ownerA})` : ' (owner not reported)'}`,
      `Second assistant: ${formatChain(b.chain)}${ownerB ? ` (owner ${ownerB})` : ' (owner not reported)'}`,
    ],
    trustExplanation,
    evidenceExplanation,
    limitations,
    first,
    second,
  };
}
