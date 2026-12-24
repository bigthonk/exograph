import { describe, expect, it, vi } from 'vitest';

import { ApiError, type ApiClient } from '../../api/client';
import { findCode } from './find';
import { codeServer, REPO } from './test-server';

function client(server = codeServer()) {
  const call = vi.fn((tool: string, args: unknown) =>
    Promise.resolve().then(() => server.answer(tool, args)),
  );
  return { call, api: { call } as unknown as Pick<ApiClient, 'call'>, server };
}
const signal = new AbortController().signal;
const names = (answer: Awaited<ReturnType<typeof findCode>>) => answer.found.map((f) => f.name);

describe('finding code', () => {
  it('puts the definition of a name first, once, then where it is used', async () => {
    const { api } = client();
    const answer = await findCode(api, 'bulk_discount', null, signal);
    expect(answer.definitions).toBe(1);
    expect(answer.found.map((f) => [f.name, f.kind, f.line])).toEqual([
      ['bulk_discount', 'function', 7],
      ['place_order', 'match', 2],
    ]);
    expect(answer.found[0]?.place).toEqual({
      repo: REPO,
      path: 'src/pricing/rules/discount.rs',
      symbol: 'bulk_discount',
      at: 7,
    });
  });

  it('has one row for two definitions of one name on one line', async () => {
    const { api, server } = client();
    server.files['min.js'] = {
      text: 'x\n',
      symbols: [
        { name: 'dup', kind: 'function', lines: [1, 1] },
        { name: 'dup', kind: 'function', lines: [1, 1] },
      ],
    };
    const answer = await findCode(api, 'dup', REPO, signal);
    expect(answer.definitions).toBe(1);
    expect(names(answer)).toEqual(['dup']);
  });

  it('finds a file by part of its path', async () => {
    const { api } = client();
    const answer = await findCode(api, 'api/orders', null, signal);
    expect(answer).toMatchObject({ definitions: 0, more: false });
    expect(answer.found.map((f) => f.place)).toEqual([
      { repo: REPO, path: 'src/api/orders.rs', symbol: null, at: null },
    ]);
  });

  it('puts a file named so before the files of a directory named so', async () => {
    const { api, server } = client();
    server.files = {
      'orders/a.md': { text: '', symbols: [] },
      'src/orders.rs': { text: '', symbols: [] },
    };
    expect(names(await findCode(api, 'orders', REPO, signal))).toEqual(['orders.rs', 'a.md']);
  });

  it('asks for code alone, in the repository that is open', async () => {
    const { api, call } = client();
    await findCode(api, 'orders', REPO, signal);
    for (const [tool, args] of call.mock.calls) {
      expect(args).toMatchObject({ repo: [REPO] });
      if (tool === 'search') expect(args).toMatchObject({ scope: ['code'] });
    }
    expect(call.mock.calls.map(([tool]) => tool).sort()).toEqual(['search', 'search', 'symbol']);
  });

  it('does not read every file for a text of one or two letters', async () => {
    const { api, call } = client();
    await findCode(api, 'rs', null, signal);
    expect(call.mock.calls.some(([, args]) => 'path' in (args as object))).toBe(false);
  });

  it.each(['///', '***', '//ab', '*/*a', '*/**/**/'])(
    'lists no file by %s, which nearly every path has',
    async (text) => {
      const { api, call } = client();
      await findCode(api, text, null, signal);
      expect(call.mock.calls.some(([, args]) => 'path' in (args as object))).toBe(false);
    },
  );

  it('is empty, not a failure, for a name nothing has', async () => {
    const { api } = client();
    expect(await findCode(api, 'kelp_forest', null, signal)).toEqual({
      found: [],
      more: false,
      definitions: 0,
    });
  });

  it('says there is more when the server has more', async () => {
    const { api, server } = client();
    server.instead = (tool) =>
      tool === 'search' ? { hits: [], groups: [], more: true } : undefined;
    expect((await findCode(api, 'kelp_forest', REPO, signal)).more).toBe(true);
  });

  it('fails when the server does', async () => {
    const { api, server } = client();
    const busy = new ApiError(503, 'internal', 'Busy');
    server.instead = (tool) => (tool === 'search' ? busy : undefined);
    await expect(findCode(api, 'bulk_discount', null, signal)).rejects.toBe(busy);
  });
});
