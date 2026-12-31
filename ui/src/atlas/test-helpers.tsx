// Shared by the atlas tests: a client that serves GET /api/graph from the invented
// world, a recording 2D context (jsdom has no canvas), and the app around a view.

import { StrictMode } from 'react';
import { render } from '@testing-library/react';
import { RouterProvider, createMemoryRouter } from 'react-router';
import { vi } from 'vitest';

import type { ApiClient } from '../api/client';
import type { GetQuery, GetResult, Session } from '../api/generated';
import { ROUTES } from '../app/router';
import '../test/views';
import { SessionProvider } from '../app/session';
import { SESSION, STATUS, fakeClient } from '../test/fixtures';
import { ThemeProvider } from '../theme/theme';
import { answerFromWorld, makeFixtureWorld, type FixtureWorld } from './fixture';
import type { Graph, GraphQuery } from './types';

export interface GraphClient extends ApiClient {
  calls: Array<{ tool: string; args: unknown }>;
  sessions: ReturnType<typeof fakeClient>['sessions'];
  graphCalls: GraphQuery[];
}

/**
 * A client whose GET /api/graph answers from `world` (or from `answer`), recording every
 * query. `hold` keeps answers until released, to see loading states.
 */
export function graphClient(
  options: {
    world?: FixtureWorld;
    answer?: (query: GraphQuery) => Graph | Promise<Graph>;
    tools?: Parameters<typeof fakeClient>[0];
    session?: Session;
    pageSize?: number;
  } = {},
): GraphClient {
  const session = options.session ?? SESSION;
  const world = options.world ?? makeFixtureWorld(session.vaults.read, 60);
  const base = fakeClient({ status: STATUS, ...options.tools }, session);
  const graphCalls: GraphQuery[] = [];
  return {
    ...base,
    graphCalls,
    get: async (route, query, call) => {
      if (route !== 'graph') return base.get(route, query, call);
      // `route` is 'graph' here, so its query is a GraphQuery (TypeScript does not narrow
      // a generic parameter's query by its route).
      const asked: GraphQuery = (query as GetQuery['graph'] | undefined) ?? {};
      graphCalls.push(asked);
      // Answers arrive a turn later, and an aborted request rejects, as fetch does.
      await new Promise((resolve) => setTimeout(resolve, 0));
      if (call?.signal?.aborted) throw new DOMException('Aborted', 'AbortError');
      const graph = options.answer
        ? await options.answer(asked)
        : answerFromWorld(world, asked, { pageSize: options.pageSize ?? 500 });
      return graph as GetResult[typeof route];
    },
  };
}

/** The whole app at `path`, as a person opens it. */
export function renderApp(client: ApiClient, path = '/atlas') {
  const router = createMemoryRouter(ROUTES, { initialEntries: [path] });
  // Strict Mode, as main.tsx mounts the app: effects run, stop and run again.
  render(
    <StrictMode>
      <ThemeProvider>
        <SessionProvider client={client}>
          <RouterProvider router={router} />
        </SessionProvider>
      </ThemeProvider>
    </StrictMode>,
  );
  return router;
}

/** jsdom draws nothing: the canvas has no context, so the engine skips frames quietly. */
export function quietCanvas() {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
}

/** A Path2D that remembers its sub-paths, enough to count what a frame drew. */
export class RecordingPath {
  readonly ops: Array<{ op: string; args: number[] }> = [];
  moveTo(...args: number[]) {
    this.ops.push({ op: 'moveTo', args });
  }
  lineTo(...args: number[]) {
    this.ops.push({ op: 'lineTo', args });
  }
  arc(...args: number[]) {
    this.ops.push({ op: 'arc', args });
  }
  rect(...args: number[]) {
    this.ops.push({ op: 'rect', args });
  }
  quadraticCurveTo(...args: number[]) {
    this.ops.push({ op: 'quad', args });
  }
  closePath() {
    this.ops.push({ op: 'close', args: [] });
  }
  count(op: string): number {
    return this.ops.filter((o) => o.op === op).length;
  }
}

export interface Recorded {
  /** Each call, with the globalAlpha it was made at. */
  calls: Array<{
    name: string;
    args: unknown[];
    alpha: number;
    stroke: unknown;
    fill: unknown;
    font: unknown;
  }>;
  ctx: CanvasRenderingContext2D;
  texts: () => string[];
  /** Arcs filled or stroked through paths, by fill style. */
  arcs: () => number;
}

/** A 2D context that records every call; install Path2D first with `withPath2D`. */
export function recordingContext(): Recorded {
  const calls: Array<{
    name: string;
    args: unknown[];
    alpha: number;
    stroke: unknown;
    fill: unknown;
    font: unknown;
  }> = [];
  const state: Record<string | symbol, unknown> = {};
  const ctx = new Proxy(state, {
    get(target, prop) {
      if (prop in target) return target[prop];
      if (prop === 'measureText') {
        return (text: string) => ({ width: text.length * 7 });
      }
      return (...args: unknown[]) => {
        const alpha = typeof target['globalAlpha'] === 'number' ? target['globalAlpha'] : 1;
        calls.push({
          name: String(prop),
          args,
          alpha,
          stroke: target['strokeStyle'],
          fill: target['fillStyle'],
          font: target['font'],
        });
      };
    },
    set(target, prop, value) {
      target[prop] = value;
      return true;
    },
  }) as unknown as CanvasRenderingContext2D;
  return {
    calls,
    ctx,
    texts: () => calls.filter((c) => c.name === 'fillText').map((c) => String(c.args[0])),
    arcs: () =>
      calls
        .filter(
          (c) => (c.name === 'fill' || c.name === 'stroke') && c.args[0] instanceof RecordingPath,
        )
        .reduce((n, c) => n + (c.args[0] as RecordingPath).count('arc'), 0),
  };
}

export function withPath2D() {
  vi.stubGlobal('Path2D', RecordingPath);
}
