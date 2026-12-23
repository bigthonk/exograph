import { afterEach, describe, expect, it, vi } from 'vitest';

import { expectBuiltUi, filesOf } from './assets.ts';

const ORIGIN = 'http://127.0.0.1:1';
const PAGE = `<script src="/app.js"></script><link rel=stylesheet href=/app.css>
  <link rel='icon' href='./icon.svg'>`;

const TYPE: Record<string, string> = {
  css: 'text/css; charset=utf-8',
  js: 'Text/JavaScript; charset=utf-8',
  png: 'image/png',
  svg: 'image/svg+xml',
};

/**
 * A server that has `files`, and answers any other path with the page, as the UI's does,
 * of the type `html` or of none.
 */
function serve(
  files: string[],
  page = PAGE,
  policy = "script-src 'self'",
  html: string | null = 'Text/HTML',
) {
  vi.stubGlobal('fetch', (url: string) => {
    const { pathname } = new URL(url);
    const found = files.includes(pathname);
    const type = found ? TYPE[pathname.split('.').at(-1) ?? ''] : html;
    // Bytes: a Response gives text a type of its own.
    return Promise.resolve(
      new Response(new TextEncoder().encode(found ? 'body' : page), {
        headers: {
          ...(type ? { 'content-type': type } : {}),
          'content-security-policy': policy,
        },
      }),
    );
  });
}

describe('the built UI', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('names files in any quoting, relative or not', () => {
    expect(filesOf(PAGE, `${ORIGIN}/`)).toEqual([
      `${ORIGIN}/app.js`,
      `${ORIGIN}/app.css`,
      `${ORIGIN}/icon.svg`,
    ]);
  });

  it('names every image of a srcset, and follows no redirect', async () => {
    const html = `${PAGE}<img srcset="/a.png 1x, /b.png 2x">`;
    expect(filesOf(html, `${ORIGIN}/`).slice(3)).toEqual([`${ORIGIN}/a.png`, `${ORIGIN}/b.png`]);
    serve(['/app.js', '/app.css', '/icon.svg', '/a.png'], html);
    await expect(expectBuiltUi(ORIGIN)).rejects.toThrow('own page: /b.png');
    serve(['/app.js', '/app.css', '/icon.svg'], `${PAGE}<img srcset=/c.png>`);
    await expect(expectBuiltUi(ORIGIN)).rejects.toThrow('own page: /c.png');
    const redirects: unknown[] = [];
    const answer = globalThis.fetch as (url: string) => Promise<Response>;
    vi.stubGlobal('fetch', (url: string, init?: RequestInit) => {
      redirects.push(init?.redirect);
      return answer(url);
    });
    await expect(expectBuiltUi(ORIGIN)).rejects.toThrow();
    expect(new Set(redirects)).toEqual(new Set(['error']));
  });

  it('is whole only when each of them is served', async () => {
    serve(['/app.js', '/app.css', '/icon.svg']);
    await expect(expectBuiltUi(ORIGIN)).resolves.toEqual([`${ORIGIN}/icon.svg`]);
    for (const [missing, files] of [
      ['/icon.svg', ['/app.js', '/app.css']],
      ['/app.css', ['/app.js', '/icon.svg']],
      ['/app.js', ['/app.css', '/icon.svg']],
    ] as const) {
      serve([...files]);
      await expect(expectBuiltUi(ORIGIN)).rejects.toThrow(`own page: ${missing}`);
      for (const type of [null, 'text/plain', 'application/octet-stream']) {
        serve([...files], PAGE, "script-src 'self'", type);
        await expect(expectBuiltUi(ORIGIN)).rejects.toThrow(`own page: ${missing}`);
      }
    }
  });

  it('is not the page of a build without it, nor one with files from elsewhere', async () => {
    serve([], '<p>UI not built</p>', "default-src 'none'");
    await expect(expectBuiltUi(ORIGIN)).rejects.toThrow('does not have the UI built in');
    serve(['/app.js', '/app.css', '/icon.svg'], `${PAGE}<img src="https://example.test/a.png">`);
    await expect(expectBuiltUi(ORIGIN)).rejects.toThrow('a file of https://example.test');
  });
});
