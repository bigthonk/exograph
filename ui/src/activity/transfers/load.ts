// Collects the detector's input from the existing API with a limited number of calls.
// It reads and never writes. Its answers are those the server gives the signed-in viewer,
// so it can ask for nothing the viewer may not see.

import { ApiError, type ApiClient, type CallOptions } from '../../api/client';
import type {
  ActivityWrite,
  Event,
  Link,
  LinksArgs,
  ReadArgs,
  ReadResult,
  Session,
} from '../../api/generated';
import { readToken } from '../../api/token';
import { lineBody } from '../../provenance/model';
import { callKey, lineKey, noteKey, POINTER } from './facts';
import type { GapReason, LineRef, NoteRef, RecordedCall, TransferInput } from './types';

export interface LoadLimits {
  /** Calls to the server in all, the two for the session included. At least 2 are made. */
  calls: number;
  /** Pages of writes, 200 each. */
  writePages: number;
}

export const LOAD_LIMITS: LoadLimits = { calls: 60, writePages: 2 };

/** Answers that leave one place out. Any other failure ends the load. */
const SOFT: ReadonlySet<string> = new Set([
  'not_found',
  'ambiguous',
  'not_indexed',
  'cursor_expired',
]);

class LimitReached extends Error {}

/** The viewer's access changed during a load, so its answers do not belong together. */
export class AccessChanged extends Error {
  override readonly name = 'AccessChanged';
  constructor() {
    super('What you may read changed while the records were loaded.');
  }
}

interface NoteAnswers {
  reads: ReadResult[];
  missing: Set<GapReason>;
}

export async function loadTransferInput(
  api: Pick<ApiClient, 'session' | 'get' | 'call'>,
  options: {
    limits?: Partial<LoadLimits>;
    signal?: AbortSignal;
    /** The token `api` sends, as its own option of this name; by default the tab's. */
    getToken?: () => string | null;
  } = {},
): Promise<TransferInput> {
  const limits = { ...LOAD_LIMITS, ...options.limits };
  const call: CallOptions = options.signal ? { signal: options.signal } : {};
  const getToken = options.getToken ?? readToken;
  const token = getToken();
  /**
   * Every request goes through here. The client reads the token as it sends, so none goes out
   * for somebody else who signed in to the tab meanwhile.
   */
  const send = <T>(request: () => Promise<T>): Promise<T> => {
    options.signal?.throwIfAborted();
    if (getToken() !== token) throw new AccessChanged();
    return request();
  };

  const session = await send(() => api.session(call));
  const scope = new Set(session.vaults.read);
  /**
   * The items that name no vault but those the viewer could read at the start. Another one means
   * that a vault opened meanwhile. It may be closed again by the end, when the session is as it
   * was, so nothing is kept. A list of vaults that was cut cannot tell: then only the item goes.
   */
  const inScope = <T>(items: readonly T[]): T[] => {
    const kept = items.filter((item) => !namesOther(item, scope));
    if (kept.length < items.length && !session.vaults.cut) throw new AccessChanged();
    return kept;
  };
  let left = limits.calls - 2; // the session is asked for at the start and at the end

  /** One answer; undefined, and a reason in `gone`, when the server has none for that place. */
  const get = async <T>(
    request: () => Promise<T>,
    absent: GapReason,
    gone: Set<GapReason>,
  ): Promise<T | undefined> => {
    try {
      return await send(request);
    } catch (error) {
      // An older server has no such route: a 404, perhaps without the contract's error body.
      if (!(error instanceof ApiError)) throw error;
      if (error.status !== 404 && !SOFT.has(error.code)) throw error;
      gone.add(absent);
      return undefined;
    }
  };
  const pay = (cost = 1) => {
    if (!(left >= cost)) throw new LimitReached();
    left -= cost;
  };

  /**
   * The newest calls the viewer may see, in one answer, so that one moment decides whose calls
   * those are.
   */
  const trace = (gone: Set<GapReason>) =>
    get(() => api.get('trace', { limit: 1000 }, call), 'trace-missing', gone);

  /** All of a note, in as many spans as it takes. */
  const readNote = async ({ vault, note }: NoteRef): Promise<NoteAnswers> => {
    const found: NoteAnswers = { reads: [], missing: new Set() };
    let lines: [number, number] | undefined;
    for (;;) {
      const span = lines;
      if (!(left >= 1)) {
        found.missing.add('call-limit');
        return found;
      }
      pay();
      const args: ReadArgs = { vault, note, verbosity: 'detailed', max_lines: 2000 };
      const answer = await get(
        () => api.call('read', { ...args, ...(span ? { lines: span } : {}) }, call),
        'answer-missing',
        found.missing,
      );
      if (!answer) return found;
      found.reads.push(...inScope([answer]));
      if (answer.cut) found.missing.add('answer-missing');
      if (!answer.truncated) return found;
      // A next span that does not move on would ask for ever.
      if (!answer.next || answer.next[0] <= (span?.[0] ?? 1)) {
        found.missing.add('answer-missing');
        return found;
      }
      lines = answer.next;
    }
  };

  const missing = new Set<GapReason>();
  const writes: ActivityWrite[] = [];
  const links: Link[] = [];
  const pointedAt = new Map<string, NoteRef>();
  let notAsked: LineRef[] = [];
  let first: Event[] | undefined;
  try {
    let cursor: string | undefined;
    let more = true; // until an answer says that there is no older write
    for (let page = 0; more && page < limits.writePages; page += 1) {
      const at = cursor;
      pay();
      const answer = await get(
        () => api.get('activity', { limit: 200, ...(at ? { cursor: at } : {}) }, call),
        'writes-partial',
        missing,
      );
      writes.push(...inScope(answer?.writes ?? []));
      cursor = answer?.cursor;
      more = answer?.more ?? true;
      if (!cursor) break;
    }
    if (more) missing.add('writes-partial');

    pay(2); // it is asked for again at the end
    const newest = await trace(missing);
    first = newest && inScope(newest.events);

    // The lines that name another line, newest first, and what they point at.
    const { naming, silent } = byWhatTheyName(writes);
    notAsked = silent;
    for (const at of naming) {
      let next: string | undefined;
      do {
        const from = next;
        const args: LinksArgs = {
          ...at,
          direction: 'out',
          kind: ['relation', 'evidence'],
          limit: 200,
        };
        pay();
        const answer = await get(
          () => api.call('links', { ...args, ...(from ? { cursor: from } : {}) }, call),
          'links-partial',
          missing,
        );
        for (const link of inScope(answer?.edges ?? [])) {
          links.push(link);
          if (link.kind === 'relation' && 'note' in link.to) want(pointedAt, link.to);
        }
        next = answer?.more ? answer.cursor : undefined;
      } while (next);
    }
  } catch (error) {
    if (!(error instanceof LimitReached)) throw error;
    missing.add('call-limit');
  }

  // The notes pointed at, then those that agents read, newest first.
  const answers = new Map<string, NoteAnswers>();
  for (const [key, at] of new Map([...pointedAt, ...notesRead(first)])) {
    if (!(left >= 1)) break;
    answers.set(key, await readNote(at));
  }

  // Whose calls the viewer sees depends on who owns which agent, which no answer gives. So the
  // trace that chose the notes above is dropped, and the one that counts is asked for last. A
  // call made since is left for the next load: the notes were read before it. A call is given as
  // the last trace has it, which may tell less of it than the first did.
  let calls: RecordedCall[] | undefined;
  if (first) {
    const last = await trace(missing);
    const events = last && inScope(last.events);
    const [before, after] = [first.map(callKey), new Set(events?.map(callKey))];
    // The server forgets its oldest calls first. One that is gone from between others was
    // taken from the viewer, and may have used up what was left for the others.
    const kept = before.findLastIndex((key) => after.has(key)) + 1;
    if (last && before.slice(0, kept).some((key) => !after.has(key))) throw new AccessChanged();
    if (last?.older) missing.add('trace-partial');
    const known = new Set(before);
    calls = events?.filter((event) => known.has(callKey(event))).map(recordedCall);
  }
  // What was read only because of a call that is gone goes with it, and what that lacked.
  const reads: ReadResult[] = [];
  for (const key of new Map([...pointedAt, ...notesRead(calls)]).keys()) {
    const found = answers.get(key);
    reads.push(...(found?.reads ?? []));
    for (const reason of found?.missing ?? ['call-limit' as const]) missing.add(reason);
  }

  // Access to a vault may have ended after some of its lines were loaded. Even what is missing
  // would tell of them, so nothing is kept.
  const now = await send(() => api.session(call));
  if (access(now) !== access(session) || getToken() !== token) throw new AccessChanged();
  if (now.vaults.cut) missing.add('answer-missing');
  return {
    readable: now.vaults.read,
    writes,
    reads,
    links,
    calls,
    notAsked,
    missing: [...missing],
  };
}

const access = ({ caller, vaults }: Session) =>
  JSON.stringify([caller.actor, caller.chain, vaults.read]);

/** Whether a vault outside `scope` is named anywhere in an answer. Every place names its vault. */
function namesOther(value: unknown, scope: ReadonlySet<string>): boolean {
  if (typeof value !== 'object' || value === null) return false;
  if (Array.isArray(value)) return value.some((item) => namesOther(item, scope));
  return Object.entries(value).some(([key, item]: [string, unknown]) => {
    if (key === 'vault' && typeof item === 'string') return !scope.has(item);
    if (key === 'vaults' && Array.isArray(item)) {
      return item.some((name: unknown) => typeof name === 'string' && !scope.has(name));
    }
    return namesOther(item, scope);
  });
}

/** What is read of a call: not its query, its client or its error, which are the viewer's own. */
const recordedCall = (event: Event): RecordedCall => ({
  seq: event.seq,
  t: event.t,
  session: event.session,
  tool: event.tool,
  ok: event.ok,
  ms: event.ms,
  ...(event.chain ? { chain: event.chain } : {}),
  ...(event.counts ? { counts: event.counts } : {}),
  ...(event.subject ? { subject: event.subject } : {}),
  ...(event.touched ? { touched: event.touched } : {}),
  ...(event.write ? { write: event.write } : {}),
});

/** Adds the note of `at`, unless it is a source, which holds no observation lines. */
function want(notes: Map<string, NoteRef>, { vault, note }: NoteRef): void {
  if (!note.startsWith('sources/')) notes.set(noteKey({ vault, note }), { vault, note });
}

/** The notes that agents read, in the order of the calls. */
function notesRead(calls: readonly RecordedCall[] = []): Map<string, NoteRef> {
  const notes = new Map<string, NoteRef>();
  for (const { tool, ok, subject, chain } of calls) {
    if (tool !== 'read' || !ok || !chain?.at(-1)?.startsWith('agent:')) continue;
    if (subject?.kind === 'note' && subject.vault && subject.note) {
      want(notes, { vault: subject.vault, note: subject.note });
    }
  }
  return notes;
}

/**
 * The lines to ask the links of: those that point at a line, then those that name a note, each
 * newest first. `silent` are the other lines, which name none.
 */
function byWhatTheyName(writes: readonly ActivityWrite[]): {
  naming: LineRef[];
  silent: LineRef[];
} {
  const pointing = new Map<string, LineRef>();
  const others = new Map<string, LineRef>();
  const silent: LineRef[] = [];
  for (const write of writes) {
    for (const line of write.lines) {
      const ref = { vault: write.vault, note: write.note, line_id: line.line_id };
      // `lineBody` has no `src:` citations: those name sources, which nobody's lines are in.
      if (line.cut || POINTER.test(line.text)) pointing.set(lineKey(ref), ref);
      else if (lineBody(line.text).includes('[[')) others.set(lineKey(ref), ref);
      else silent.push(ref);
    }
  }
  return { naming: [...pointing.values(), ...others.values()], silent };
}
