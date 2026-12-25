// Collects the detector's input from the existing API with a limited number of calls.
// It reads and never writes. Its answers are those the server gives the signed-in viewer,
// so it can ask for nothing the viewer may not see.

import { ApiError, type ApiClient, type CallOptions } from '../../api/client';
import type { ActivityWrite, Event, Link, ReadResult, Session } from '../../api/generated';
import { lineBody } from '../../provenance/model';
import { callKey, lineKey, noteKey, POINTER } from './facts';
import type { GapReason, LineRef, NoteRef, TransferInput } from './types';

export interface LoadLimits {
  /** Calls to the server in all, the two for the session included. At least 2 are made. */
  calls: number;
  /** Pages of writes (200 each) and of recorded calls (1,000 each, asked for twice). */
  writePages: number;
  tracePages: number;
}

export const LOAD_LIMITS: LoadLimits = { calls: 60, writePages: 2, tracePages: 5 };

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
}

interface Trace {
  calls: Event[] | undefined;
  pages: number;
}

export async function loadTransferInput(
  api: Pick<ApiClient, 'session' | 'get' | 'call'>,
  options: { limits?: Partial<LoadLimits>; signal?: AbortSignal } = {},
): Promise<TransferInput> {
  const limits = { ...LOAD_LIMITS, ...options.limits };
  const session = await api.session(options.signal ? { signal: options.signal } : undefined);
  const call: CallOptions = options.signal ? { signal: options.signal } : {};
  const missing = new Set<GapReason>();
  let left = limits.calls - 2; // the session is asked for at the start and at the end

  /** One answer, or undefined when the server has none for that place. */
  const get = async <T>(request: () => Promise<T>, absent: GapReason): Promise<T | undefined> => {
    options.signal?.throwIfAborted();
    try {
      return await request();
    } catch (error) {
      // An older server has no such route: a 404, perhaps without the contract's error body.
      if (!(error instanceof ApiError)) throw error;
      if (error.status !== 404 && !SOFT.has(error.code)) throw error;
      missing.add(absent);
      return undefined;
    }
  };
  const ask = <T>(request: () => Promise<T>, absent: GapReason, cost = 1) => {
    if (!(left >= cost)) return Promise.reject(new LimitReached());
    left -= cost;
    return get(request, absent);
  };

  /** Pages of the trace into `into`, newest first. */
  const trace = async (into: Trace, pages: number, request: typeof ask): Promise<void> => {
    let older: string | undefined;
    for (let page = 0; page < pages; page += 1) {
      const at = older;
      const answer = await request(
        () => api.get('trace', { limit: 1000, ...(at ? { before: at } : {}) }, call),
        at ? 'trace-partial' : 'trace-missing',
        2, // it is asked for again at the end
      );
      if (!answer) return;
      into.pages += 1;
      // The event file was made anew between two pages: the new one starts from its newest.
      if (answer.reset) missing.add('trace-partial');
      into.calls = [...(into.calls ?? []), ...answer.events];
      older = answer.older;
      if (!older) return;
    }
    if (older) missing.add('trace-partial');
  };

  const writes: ActivityWrite[] = [];
  const links: Link[] = [];
  const reads: ReadResult[] = [];
  const seen: Trace = { calls: undefined, pages: 0 };

  try {
    let cursor: string | undefined;
    for (let page = 0; page < limits.writePages; page += 1) {
      const at = cursor;
      const answer = await ask(
        () => api.get('activity', { limit: 200, ...(at ? { cursor: at } : {}) }, call),
        'writes-partial',
      );
      writes.push(...(answer?.writes ?? []));
      cursor = answer?.more ? answer.cursor : undefined;
      if (!cursor) break;
    }
    if (cursor) missing.add('writes-partial');

    await trace(seen, limits.tracePages, ask);

    // The lines that name another line, newest first, and what they point at.
    const wanted = new Map<string, NoteRef>();
    const want = (at: NoteRef) => wanted.set(noteKey(at), { vault: at.vault, note: at.note });
    const { naming, silent } = byWhatTheyName(writes);
    if (silent) missing.add('served-not-asked');
    for (const at of naming) {
      let next: string | undefined;
      do {
        const from = next;
        const answer = await ask(
          () =>
            api.call(
              'links',
              {
                ...at,
                direction: 'out',
                kind: ['relation', 'evidence'],
                limit: 200,
                ...(from ? { cursor: from } : {}),
              },
              call,
            ),
          'links-partial',
        );
        for (const link of answer?.edges ?? []) {
          links.push(link);
          if (link.kind === 'relation' && 'note' in link.to) want(link.to);
        }
        next = answer?.more ? answer.cursor : undefined;
      } while (next);
    }

    // The notes agents read, newest first.
    for (const { tool, ok, subject, chain } of seen.calls ?? []) {
      if (tool !== 'read' || !ok || !chain?.at(-1)?.startsWith('agent:')) continue;
      if (subject?.kind === 'note' && subject.vault && subject.note) {
        want({ vault: subject.vault, note: subject.note });
      }
    }
    for (const { vault, note } of wanted.values()) {
      if (note.startsWith('sources/')) continue; // a source holds no observation lines
      let lines: [number, number] | undefined;
      for (;;) {
        const span = lines;
        const answer = await ask(
          () =>
            api.call(
              'read',
              {
                vault,
                note,
                verbosity: 'detailed',
                max_lines: 2000,
                ...(span ? { lines: span } : {}),
              },
              call,
            ),
          'answer-missing',
        );
        if (!answer) break;
        reads.push(answer);
        if (answer.cut) missing.add('answer-missing');
        if (!answer.truncated) break;
        // A next span that does not move on would ask for ever.
        if (!answer.next || answer.next[0] <= (span?.[0] ?? 1)) {
          missing.add('answer-missing');
          break;
        }
        lines = answer.next;
      }
    }
  } catch (error) {
    if (!(error instanceof LimitReached)) throw error;
    missing.add('call-limit');
  }
  // Whose calls the viewer sees depends on who owns which agent, which no answer gives. So the
  // trace that chose the notes above is dropped, and the one that counts is asked for last.
  const last: Trace = { calls: undefined, pages: 0 };
  await trace(last, seen.pages, get);
  // A call made since is left for the next load: the notes were read before it.
  const before = new Set(seen.calls?.map(callKey));
  const calls = last.calls?.filter((made) => before.has(callKey(made)));
  // Access to a vault may have ended after some of its lines were loaded, or the tab may be
  // signed in as somebody else. Even what is missing would tell of them, so nothing is kept.
  const now = await api.session(call);
  if (access(now) !== access(session)) {
    throw new AccessChanged('What you may read changed while the records were loaded.');
  }
  if (now.vaults.cut) missing.add('answer-missing');
  return {
    readable: now.vaults.read,
    writes,
    reads,
    links,
    calls,
    missing: [...missing],
  };
}

const access = ({ caller, vaults }: Session) =>
  JSON.stringify([caller.actor, caller.chain, vaults.read]);

/**
 * The lines to ask the links of: those that point at a line, then those that name a note, each
 * newest first. `silent`: other lines exist, which name none.
 */
function byWhatTheyName(writes: readonly ActivityWrite[]): { naming: LineRef[]; silent: boolean } {
  const pointing = new Map<string, LineRef>();
  const others = new Map<string, LineRef>();
  let silent = false;
  for (const write of writes) {
    for (const line of write.lines) {
      const ref = { vault: write.vault, note: write.note, line_id: line.line_id };
      // `lineBody` has no `src:` citations: those name sources, which nobody's lines are in.
      if (line.cut || POINTER.test(line.text)) pointing.set(lineKey(ref), ref);
      else if (lineBody(line.text).includes('[[')) others.set(lineKey(ref), ref);
      else silent = true;
    }
  }
  return { naming: [...pointing.values(), ...others.values()], silent };
}
