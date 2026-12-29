// The follow-up tests read what a real server answered for the turnstile of
// eval/resolution_cases, captured by fixture/capture.py into fixture/turnstile.json.
// Imported by tests only, so none of it reaches the bundle.
//
// The story: Scout reports on 10 January that the turnstile is open, and Nora endorses
// that on the 12th. On 10 March Scout writes down, late, that it has been closed since
// 16 February. Nora endorses the correction on 11 March.

import type { ApiClient } from '../../api/client';
import type {
  GetQuery,
  GetResult,
  GetRouteName,
  Graph,
  ReadArgs,
  ReadResult,
  Review,
  ToolArgs,
  ToolName,
  ToolResult,
} from '../../api/generated';
import turnstile from './fixture/turnstile.json';

interface Reading {
  /** The pages of `GET /api/graph?vault=`. */
  graph: Graph[];
  /** `read` at `detailed`, by the note's path. */
  reads: Record<string, ReadResult>;
  review: { inference: Review[]; drift: Review[] };
}

interface Capture {
  vault: string;
  note: string;
  /** The line ids of the story, by what each is for. */
  lines: Record<
    'question' | 'report' | 'approval' | 'correction' | 'confirmation' | 'proposal',
    string
  >;
  readings: Record<string, Reading>;
}

export const TURNSTILE = turnstile as unknown as Capture;

/** The day the question is about: the first day of the correction. */
export const ON = '2026-02-16';

/** The readings, by the day they were recorded through. */
export const RECORDED = ['2026-03-09', '2026-03-10', '2026-03-11'] as const;
/** The first reading again, after an edit that neither replaces nor endorses a line. */
export const EDITED = '2026-03-09 edited';

/** A client that answers as the captured server did for one reading. */
export function turnstileClient(name: string): ApiClient {
  const reading = TURNSTILE.readings[name];
  if (!reading) throw new Error(`no captured reading ${name}`);
  const never = (what: string) => () => Promise.reject(new Error(`the follow-ups do not ${what}`));
  return {
    session: never('read the session'),
    openSession: never('open a write session'),
    closeSession: never('open a write session'),
    post: never('post'),
    call: <K extends ToolName>(tool: K, args: ToolArgs[K]) => {
      const read = tool === 'read' ? reading.reads[(args as ReadArgs).note ?? ''] : undefined;
      return read
        ? Promise.resolve(read as ToolResult[K])
        : Promise.reject(new Error(`no captured answer of ${tool}`));
    },
    get: <K extends GetRouteName>(route: K, query?: GetQuery[K]) => {
      const [page] =
        route === 'graph'
          ? reading.graph
          : route === 'review'
            ? reading.review[(query as GetQuery['review']).kind as 'inference' | 'drift']
            : [];
      return page
        ? Promise.resolve(page as GetResult[K])
        : Promise.reject(new Error(`no captured answer of ${route}`));
    },
  };
}
