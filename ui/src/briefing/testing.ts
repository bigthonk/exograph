// The briefing's tests run over what a real server answered for the invented Harbor
// root (eval/briefing/root), captured by eval/briefing/capture.py into
// fixture/harbor.json. Imported by tests only, so none of it reaches the bundle.
//
// The story: Alice last opened the briefing on 9 March 2026 and comes back on the 11th.
// On the 10th she wrote down, late, a refund limit that has applied since 16 February.
// Saturday shipping, written down on 2 March, starts on the 11th.

import { ApiError, type ApiClient } from '../api/client';
import type {
  Activity,
  GetQuery,
  GetResult,
  GetRouteName,
  Graph,
  ReadArgs,
  ReadResult,
  Review,
  Session,
  ToolArgs,
  ToolName,
  ToolResult,
} from '../api/generated';
import harbor from './fixture/harbor.json';

interface Capture {
  session: Session;
  overview: Graph;
  /** The pages of `GET /api/graph?vault=`, by vault. */
  vaults: Record<string, Graph[]>;
  /** The pages of `GET /api/graph?vault=&folder=`, by vault and folder. */
  folders: Record<string, Record<string, Graph[]>>;
  /** `read` at `detailed`, by vault, a line feed and the note's path. */
  reads: Record<string, ReadResult>;
  review: { inference: Review[]; drift: Review[] };
  /** `GET /api/activity`: the root's notes are typed by hand, so it lists no write. */
  activity: Activity[];
}

/** The captured answers, typed as the contract types them. */
export const HARBOR = harbor as unknown as Capture;

export const VAULT = 'team/harbor';
export const PROJECT = { vault: VAULT, folder: 'decisions' } as const;
/** The day of the story's last visit, and the day of this one. */
export const LAST_VISIT = '2026-03-09';
export const TODAY = '2026-03-11';
export const WINDOW = { since: LAST_VISIT, today: TODAY } as const;

/** The line ids of the story, by what each is for. */
export const LINE = {
  /** 50 euros: replaced, from 16 February. */
  first: '0ca6a6b41913',
  /** 80 euros: said on 13 February, applies from the 16th, written down on 10 March. */
  late: 'c850201323f6',
  /** The supplier: written down on 5 February, with no date it applies from. */
  undated: 'e30d5c67b961',
  /** The courier: no stamp, so nothing says when it was written down. */
  unstamped: 'f746d9d115f5',
  /** Saturday shipping: written down on 2 March, applies from 11 March. */
  today: '89df43cd94f4',
  /** The Quay warehouse: written down on 10 March, applies from 1 April. */
  scheduled: 'ec366db4bb10',
  /** The labels: cites a price list that is not in the vault. */
  missingSource: '7df4807a79c4',
  question: 'fae9a47edec8',
  /** Scout's inference, which nobody has reviewed. */
  inference: 'b1ff31ad9158',
  contradiction: '3ccd67da127d',
  /** Outside the `decisions` folder: the desk's opening hour, and Scout's hunch about it. */
  desk: 'bc0d41b5e9d1',
  deskHunch: 'd061107de966',
  /**
   * Old news of the desk note. A fact with an end of its own (1 March), replaced from
   * 10 February; and a decision with an end of its own (1 April), replaced by a line
   * stamped 13 February that gives no date.
   */
  phoneFive: '2c7660839c36',
  phoneSix: '0928a23b6453',
  closesSix: '4dd8f77a968f',
  closesSeven: 'ff0998e04adf',
} as const;

export const REFUNDS = 'decisions/harbor-refunds.md';
export const SHIPPING = 'decisions/harbor-shipping.md';
export const DESK = 'ops/harbor-desk.md';

export interface HarborCall {
  route: ToolName | GetRouteName;
  args: unknown;
}

export interface HarborOptions {
  /** Answers instead of the capture: return undefined to fall through to it. */
  override?: (call: HarborCall) => unknown;
  session?: Session;
}

function refuse(code: 'not_found' | 'invalid_argument', message: string): ApiError {
  return new ApiError(code === 'not_found' ? 404 : 400, code, message);
}

/** `GET /api/graph` from the capture: every vault, one vault, or one folder of a vault. */
function graphOf(query: GetQuery['graph']): Graph {
  if (query.vault === undefined) return HARBOR.overview;
  const { vault, folder } = query;
  const [page] =
    (folder === undefined ? HARBOR.vaults[vault] : HARBOR.folders[vault]?.[folder]) ?? [];
  // A test that asks for what was not captured has to say what the server would answer.
  if (!page) throw new Error(`no captured graph of ${vault}${folder ? `, ${folder}` : ''}`);
  return page;
}

/**
 * A client that answers as the captured server did, and records every call. It serves
 * the session, the graph, `read` of a whole note, the two review queues and Activity;
 * anything else is refused, as a call the briefing has no business making.
 */
export function harborClient(options: HarborOptions = {}): ApiClient & { calls: HarborCall[] } {
  const calls: HarborCall[] = [];
  const answer = async <T>(call: HarborCall, signal: AbortSignal | undefined, from: () => T) => {
    calls.push(call);
    // An answer arrives a turn later, and an aborted request rejects, as fetch does.
    await Promise.resolve();
    if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    const other = options.override?.(call);
    if (other instanceof Error) throw other;
    return other !== undefined ? (other as T) : from();
  };
  return {
    calls,
    session: () => Promise.resolve(options.session ?? HARBOR.session),
    openSession: () => Promise.reject(new Error('the briefing opens no write session')),
    closeSession: () => Promise.reject(new Error('the briefing opens no write session')),
    post: (route) => Promise.reject(new Error(`the briefing does not post to ${route}`)),
    call: <K extends ToolName>(tool: K, args: ToolArgs[K], call?: { signal?: AbortSignal }) =>
      answer<ToolResult[K]>({ route: tool, args }, call?.signal, () => {
        if (tool !== 'read') throw new Error(`the briefing does not call ${tool}`);
        const { vault, note } = args as ReadArgs;
        const read = HARBOR.reads[`${vault ?? ''}\n${note ?? ''}`];
        if (!read) throw refuse('not_found', 'That note is not in a vault you can read.');
        return read as ToolResult[K];
      }),
    get: <K extends GetRouteName>(route: K, query?: GetQuery[K], call?: { signal?: AbortSignal }) =>
      answer<GetResult[K]>({ route, args: query ?? {} }, call?.signal, () => {
        if (route === 'graph') return graphOf((query ?? {}) as GetQuery['graph']) as GetResult[K];
        if (route === 'activity') return HARBOR.activity[0] as GetResult[K];
        if (route === 'review') {
          const { kind, cursor } = (query ?? {}) as GetQuery['review'];
          if (kind !== 'inference' && kind !== 'drift') {
            throw new Error('the briefing asks for one review queue at a time');
          }
          const [page] = HARBOR.review[kind];
          if (!page || cursor !== undefined) throw refuse('invalid_argument', 'no such page');
          return page as GetResult[K];
        }
        throw new Error(`the briefing does not read ${route}`);
      }),
  };
}

/** The captured `read` of one note of the Harbor vault. */
export function harborRead(note: string, vault: string = VAULT): ReadResult {
  const read = HARBOR.reads[`${vault}\n${note}`];
  if (!read) throw new Error(`no captured read of ${note}`);
  return read;
}
