// Collects the detector's input from the existing API with a fixed number of calls at most.
// It reads and never writes. Its answers are those the server gives the signed-in viewer,
// so it can ask for nothing the viewer may not see.

import { ApiError, type ApiClient, type CallOptions } from '../../api/client';
import type { ActivityWrite, Event, Link, ReadResult } from '../../api/generated';
import { lineBody } from '../../provenance/model';
import { lineKey, noteKey } from './facts';
import type { GapReason, LineRef, NoteRef, TransferInput } from './types';

export interface LoadLimits {
  /** Calls to the server in all, the two for the session included. At least 2 are made. */
  calls: number;
  /** Pages of writes (200 each) and of recorded calls (1,000 each). */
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

/** A pointer at a line of a note, `[[Title#^0123456789ab]]`; a note alone is `[[Title]]`. */
const POINTER = /#\^[0-9a-f]{12}\s*(?:\|[^[\]]*)?\]\]/;

class LimitReached extends Error {}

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
  const ask = async <T>(request: () => Promise<T>, absent: GapReason): Promise<T | undefined> => {
    options.signal?.throwIfAborted();
    if (left <= 0) throw new LimitReached();
    left -= 1;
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

  const writes: ActivityWrite[] = [];
  const links: Link[] = [];
  const reads: ReadResult[] = [];
  let calls: Event[] | undefined;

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

    let older: string | undefined;
    for (let page = 0; page < limits.tracePages; page += 1) {
      const at = older;
      const answer = await ask(
        () => api.get('trace', { limit: 1000, ...(at ? { before: at } : {}) }, call),
        at ? 'trace-partial' : 'trace-missing',
      );
      if (!answer) break;
      // The event file was made anew between two pages: the new one starts from its newest.
      if (answer.reset) missing.add('trace-partial');
      calls = [...(calls ?? []), ...answer.events];
      older = answer.older;
      if (!older) break;
    }
    if (older) missing.add('trace-partial');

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
    for (const { tool, ok, subject, chain } of calls ?? []) {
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
  // What was read a moment ago may be closed to the viewer by now, or the tab may be signed in
  // as somebody else: what is shown is what the caller of the last answer may read.
  const now = await api.session(call);
  if (JSON.stringify(now.caller.chain) !== JSON.stringify(session.caller.chain)) {
    throw new Error('The signed-in caller changed while the records were loaded.');
  }
  if (now.vaults.cut) missing.add('answer-missing');
  const readable = now.vaults.read.filter((vault) => session.vaults.read.includes(vault));
  return { readable, writes, reads, links, calls, missing: [...missing] };
}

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
