// A code index in memory for the tests of the code view: it answers `status`, `map`,
// `symbol`, `links`, `read` and `search` in the shapes the server does, for a small
// invented shop, `larkspur/tidepool`. No note points at it unless a test adds an anchor.

import { ApiError } from '../../api/client';
import type { Link, StatusResult, SymbolInfo, ToolArgs } from '../../api/generated';
import { STATUS } from '../../test/fixtures';

export const REPO = 'larkspur/tidepool';
export const HEAD = '30c44bb238f06f1b08a377f226ef44592ac33ab9';

interface FakeSymbol {
  name: string;
  kind: string;
  lines: [number, number];
}

export interface FakeFile {
  text: string;
  symbols: FakeSymbol[];
}

export const FILES: Record<string, FakeFile> = {
  'README.md': { text: '# Tidepool\n', symbols: [] },
  'src/api/orders.rs': {
    text: 'pub fn place_order() {\n    bulk_discount(3);\n}\n',
    symbols: [{ name: 'place_order', kind: 'function', lines: [1, 3] }],
  },
  'src/pricing/rules/discount.rs': {
    text: 'pub struct Discount;\n\nimpl Discount {\n    pub fn apply() {}\n}\n\npub fn bulk_discount(items: usize) -> Discount {\n    Discount\n}\n',
    symbols: [
      { name: 'Discount', kind: 'struct', lines: [1, 1] },
      { name: 'Discount.apply', kind: 'method', lines: [4, 4] },
      { name: 'bulk_discount', kind: 'function', lines: [7, 9] },
    ],
  },
};

/** An anchor of a note line to code, as `links` gives it: to a symbol, or to lines. */
export function anchor(
  note: string,
  path: string,
  at?: string | [number, number],
  vault = 'eng',
): Link {
  const lineId = note.length.toString(16).padStart(12, 'a');
  const where = Array.isArray(at) ? `L${String(at[0])}-L${String(at[1])}` : (at ?? 'L1');
  return {
    kind: 'anchor',
    depth: 1,
    from: { vault, note, line_id: lineId, lines: [3, 3], checksum: 'sha256:0' },
    to: {
      repo: REPO,
      path,
      commit: HEAD,
      ...(Array.isArray(at) ? { lines: at } : at ? { symbol: at } : {}),
    },
    by: { actor: 'person:alice', kind: 'human' },
    text: `- [rule] What ${note} says #stated code://${REPO}/${path}#${where}@${HEAD} (2026-12-01)`,
    drift: { anchor: `code://${REPO}/${path}@${HEAD}`, line: 3, drift: 'none', basis: 'symbol' },
  };
}

const notFound = (what: string) => new ApiError(404, 'not_found', what);

export interface CodeServer {
  files: Record<string, FakeFile>;
  links: Link[];
  /** Repositories that are configured and not indexed. */
  waiting: string[];
  status: () => StatusResult;
  /** An answer to give instead, for the calls it returns something for. */
  instead: (tool: string, args: Record<string, unknown>) => unknown;
  /** The answer to a call, or a throw; `never`, so that it stands for any tool's result. */
  answer: (tool: string, args: unknown) => never;
}

/** Of one indexed repository, `id`. */
export function codeServer(id = REPO): CodeServer {
  const server: CodeServer = {
    files: { ...FILES },
    links: [],
    waiting: [],
    status: () => ({
      ...STATUS,
      totals: { ...STATUS.totals, repos: 1 + server.waiting.length },
      repos: [
        { repo: id, ref: 'refs/heads/main', indexed: HEAD, lag_seconds: 0 },
        ...server.waiting.map((repo) => ({ repo, ref: 'HEAD', lag_seconds: null })),
      ],
    }),
    instead: () => undefined,
    answer: (tool, args) => respond(tool, args) as never,
  };

  function respond(tool: string, args: unknown): unknown {
    const given = server.instead(tool, args as Record<string, unknown>);
    if (given !== undefined) {
      if (given instanceof Error) throw given;
      return given;
    }
    switch (tool) {
      case 'status':
        return server.status();
      case 'map':
        return map(args as ToolArgs['map']);
      case 'symbol':
        return symbol(args as ToolArgs['symbol']);
      case 'links':
        return links(args as ToolArgs['links']);
      case 'read':
        return read(args as ToolArgs['read']);
      case 'search':
        return search(args as ToolArgs['search']);
      default:
        throw new Error(`no answer for ${tool}`);
    }
  }

  const indexed = (repo: string | undefined) => {
    if (repo !== undefined && server.waiting.includes(repo)) {
      throw new ApiError(409, 'not_indexed', `${repo} is not indexed yet`);
    }
    if (repo !== id) throw notFound(`no such repository: ${repo ?? ''}`);
  };
  const info = (path: string, s: FakeSymbol): SymbolInfo => ({
    loc: { repo: id, path, commit: HEAD, lines: s.lines, symbol: s.name },
    kind: s.kind,
    name: s.name.split('.').pop() ?? s.name,
    refs: s.name === 'bulk_discount' ? 1 : 0,
    signature: `signature of ${s.name}`,
  });
  const under = (path: string, at: string) => path === at || path.startsWith(`${at}/`);

  function map({ node = '' }: ToolArgs['map']) {
    const repo = [id, ...server.waiting].find((known) => under(node, known));
    indexed(repo ?? node);
    const dir = node.slice(id.length + 1);
    if (dir in server.files) {
      throw new ApiError(400, 'invalid_argument', `${node} is a file`, undefined, 'node');
    }
    const children = new Map<string, { files: number; bytes: number; kind: 'dir' | 'file' }>();
    for (const [path, file] of Object.entries(server.files)) {
      if (dir !== '' && !path.startsWith(`${dir}/`)) continue;
      const rest = path.slice(dir === '' ? 0 : dir.length + 1);
      const name = rest.split('/')[0] ?? rest;
      const child = children.get(name) ?? { files: 0, bytes: 0, kind: 'file' };
      children.set(name, {
        files: child.files + 1,
        bytes: child.bytes + file.text.length,
        kind: rest === name ? 'file' : 'dir',
      });
    }
    if (dir !== '' && children.size === 0) throw notFound(`no such path: ${dir}`);
    return {
      node,
      kind: dir === '' ? 'repo' : 'dir',
      children: [...children].map(([name, child]) => ({ node: `${node}/${name}`, ...child })),
      notes: [],
      truncated: false,
    };
  }

  function symbol(args: ToolArgs['symbol']) {
    if (args.repo) indexed(args.repo[0]);
    const files = Object.entries(server.files).filter(
      ([path]) => args.path === undefined || under(path, args.path),
    );
    if (args.op === 'outline') {
      if (files.length === 0) throw notFound(`no file ${args.path ?? ''}`);
      const all = files.flatMap(([path, file]) => file.symbols.map((s) => info(path, s)));
      const from = Number(args.cursor ?? 0);
      const page = all.slice(from, from + (args.limit ?? 20));
      const next = from + page.length;
      const more = next < all.length;
      return { symbols: page, more, exhaustive: false, ...(more ? { cursor: String(next) } : {}) };
    }
    const named = files.flatMap(([path, file]) =>
      file.symbols
        .filter((s) => s.name === args.name || s.name.endsWith(`.${args.name ?? ''}`))
        .map((s) => info(path, s)),
    );
    if (named.length === 0) throw notFound(`no symbol named ${args.name ?? ''}`);
    if (args.op === 'definitions') return { symbols: named, more: false, exhaustive: false };
    const edges = named
      .filter((s) => s.loc.symbol === 'bulk_discount')
      .map((to) => ({
        provenance: 'extracted',
        resolver: 'import',
        tier: 2,
        kind: 'call',
        depth: 1,
        from: {
          repo: id,
          path: 'src/api/orders.rs',
          commit: HEAD,
          lines: [2, 2],
          symbol: 'place_order',
        },
        to: to.loc,
        text: '    bulk_discount(3);',
      }));
    return { edges, more: false, exhaustive: false };
  }

  function links(args: ToolArgs['links']) {
    indexed(args.repo);
    const edges = server.links.filter(
      (l) =>
        (args.kind ?? [l.kind]).includes(l.kind) &&
        'path' in l.to &&
        (args.path === undefined || under(l.to.path, args.path)),
    );
    return { edges, more: false, vaults: ['eng'] };
  }

  function read(args: ToolArgs['read']) {
    indexed(args.repo);
    const file = server.files[args.path ?? ''];
    if (!file) throw notFound(`no file ${args.path ?? ''}`);
    const lines = args.lines ?? [1, file.text.split('\n').length - 1];
    return {
      loc: { repo: id, path: args.path, commit: HEAD, lines },
      text: `${file.text
        .split('\n')
        .slice(lines[0] - 1, lines[1])
        .join('\n')}\n`,
      truncated: false,
      cited_by: [],
    };
  }

  function search(args: ToolArgs['search']) {
    if (args.repo) indexed(args.repo[0]);
    const files = Object.entries(server.files);
    if (args.group_by) {
      const part = (args.path ?? '').replace(/^\*\*\/\*|\*$/g, '');
      const paths = files.map(([path]) => path).filter((path) => path.includes(part));
      const keys = args.group_by === 'repo' ? (paths.length > 0 ? [id] : []) : paths;
      return { groups: keys.map((key) => ({ key, count: 1 })), more: false };
    }
    const hits = files.flatMap(([path, file]) =>
      file.text.split('\n').flatMap((line, i) => {
        if (!line.includes(args.query)) return [];
        const inside = file.symbols.find((s) => s.lines[0] <= i + 1 && i + 1 <= s.lines[1]);
        const loc = { repo: id, path, commit: HEAD, lines: [i + 1, i + 1] };
        return [
          { scope: 'code', score: 1, loc: { ...loc, ...(inside ? { symbol: inside.name } : {}) } },
        ];
      }),
    );
    return { hits, more: false };
  }

  return server;
}
