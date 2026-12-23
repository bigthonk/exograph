import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { type Server, createServer } from 'node:http';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { gzipSync } from 'node:zlib';

import { afterAll, afterEach, describe, expect, it } from 'vitest';

import { builtFiles, expectBuiltUi, expectWholeBuild, namedByPage } from './assets.ts';

const dist = mkdtempSync(join(tmpdir(), 'exograph-dist-'));
mkdirSync(join(dist, 'assets'));
const BUILD: Record<string, [string, string]> = {
  '/index.html': ['<script src="/assets/app.js"></script>', 'text/html; charset=utf-8'],
  '/assets/app.js': ['run()', 'Text/JavaScript; charset=utf-8'],
  '/assets/app.js.map': ['{}', 'application/json'],
  '/assets/print.css': ['p {}', 'text/css; charset=utf-8'],
  '/large.PNG': ['png', 'image/png'],
  '/data.bin': ['data', 'application/octet-stream'],
};
for (const [path, [body]] of Object.entries(BUILD)) writeFileSync(join(dist, path), body);
// What the build leaves beside the files it embeds.
const PACKED = '/assets/app.js';
for (const name of ['embed.rs', `${PACKED}.gz`, '.hidden']) writeFileSync(join(dist, name), 'x');

type Answer = {
  status?: number;
  type?: string | null;
  body?: string;
  location?: string;
  gzip?: boolean;
};
const PAGE = "script-src 'self'";
let server: Server | undefined;

/**
 * A server of the build, compressed for who takes it, with another answer to the paths of
 * `changed`; to `gzip <path>` or `identity <path>` in that encoding alone.
 */
async function serve(changed: Record<string, Answer> = {}, policy = PAGE): Promise<string> {
  const started = createServer((request, response) => {
    const path = request.url === '/' ? '/index.html' : (request.url ?? '');
    const encoding = String(request.headers['accept-encoding']);
    const [body = 'not found', type = 'text/plain'] = BUILD[path] ?? [];
    const other = changed[path] ?? changed[`${encoding} ${path}`] ?? {};
    const sent = other.type === undefined ? type : other.type;
    const gzip = other.gzip ?? (path === PACKED && encoding === 'gzip');
    response.writeHead(other.status ?? 200, {
      ...(sent === null ? {} : { 'content-type': sent }),
      ...(other.location === undefined ? {} : { location: other.location }),
      ...(gzip && { 'content-encoding': 'gzip' }),
      'content-security-policy': policy,
    });
    const bytes = other.body ?? body;
    response.end(gzip ? gzipSync(bytes) : bytes);
  });
  server = started;
  await new Promise<void>((done) => started.listen(0, '127.0.0.1', done));
  return `http://127.0.0.1:${String((started.address() as AddressInfo).port)}`;
}

describe('the built UI', () => {
  afterEach(() => {
    server?.closeAllConnections();
    server?.close();
  });
  afterAll(() => {
    rmSync(dist, { recursive: true, force: true });
  });

  it('is the files that a binary embeds', () => {
    expect([...builtFiles(dist).keys()].sort()).toEqual(Object.keys(BUILD).sort());
  });

  it('is whole when each of them is served as it was built', async () => {
    await expect(expectBuiltUi(await serve(), dist)).resolves.toBeUndefined();
  });

  it.each(Object.keys(BUILD))('is not whole without %s', async (path) => {
    const type = BUILD[path]?.[1] ?? '';
    const answers: Record<string, Answer>[] = [
      { [path]: { status: 404 } },
      { [path]: { status: 302, location: '/index.html' } },
      // Of the right type, as a server that goes by the name in the request would say.
      { [path]: { body: 'Not found', type } },
      { [path]: { body: '', type } },
      { [`gzip ${path}`]: { body: 'Not found', type } },
      { [`identity ${path}`]: { body: 'Not found', type } },
      { [path]: { type: 'application/x-other' } },
      // Compressed to who does not take it, or not so although the build has it.
      { [`identity ${path}`]: { gzip: true } },
      { [`gzip ${path}`]: { gzip: path !== PACKED } },
      { [path]: { type: null } },
    ];
    for (const answer of answers) {
      const origin = await serve(answer);
      await expect(expectBuiltUi(origin, dist), JSON.stringify(answer)).rejects.toThrow();
      server?.closeAllConnections();
      server?.close();
    }
  });

  it('is not the page of a program without it', async () => {
    const origin = await serve({ '/index.html': { body: 'UI not built' } }, "default-src 'none'");
    await expect(expectBuiltUi(origin, dist)).rejects.toThrow('does not have the UI built in');
  });

  it('is whole only with every file its page and style sheets name', () => {
    const page = `
      <link rel="preload" as="image" imagesrcset="/large.PNG 1x, /larger.png 2x">
      <img src="/large.PNG" srcset=/assets/print.css><a href="/elsewhere">x</a>
      <!-- <img src="/gone.png"> --><img src="data:image/png;base64,eA=="><use href="#x"/>`;
    const named = namedByPage(page);
    expect(named).toContain('/larger.png');
    expect(named).not.toContain('/elsewhere');
    expect(() => {
      expectWholeBuild(dist, named);
    }).toThrow('/ names /larger.png');
    const rest = named.filter((name) => name !== '/larger.png');
    expect(() => {
      expectWholeBuild(dist, rest);
    }).not.toThrow();
    for (const [set, urls] of [
      ['/a.png 1x,/b.png 2x', ['/a.png', '/b.png']],
      ['/a.png, /b.png 2x,', ['/a.png', '/b.png']],
      [
        ' data:image/png;base64,eA== 1x,/b.png?v=1,2 2x',
        ['data:image/png;base64,eA==', '/b.png?v=1,2'],
      ],
      ['/a.png', ['/a.png']],
      ['', []],
    ] as const) {
      expect(namedByPage(`<img srcset="${set}">`), set).toEqual(urls);
    }
    const css = join(dist, 'assets', 'odd.css');
    for (const [rule, missing] of [
      ["a { background: url('../large.PNG') } b { background: url(small.png) }", 'small.png'],
      ['@import "theme.css" print;', 'theme.css'],
      ['a { background: image-set("../large.PNG" 1x, "x2.png" 2x) }', 'x2.png'],
    ] as const) {
      writeFileSync(css, rule);
      expect(() => {
        expectWholeBuild(dist, rest);
      }).toThrow(`/assets/odd.css names /assets/${missing}`);
    }
    writeFileSync(css, '/* @import "retired.css"; */ a { background: url(../large.PNG) }');
    expect(() => {
      expectWholeBuild(dist, rest);
    }).not.toThrow();
    rmSync(css);
  });
});
