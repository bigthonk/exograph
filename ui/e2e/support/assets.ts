// Whether a server serves the built UI whole: its page, and each file the page names.

/** The files a page names in a `src`, `href` or `srcset`, in any quoting, as absolute URLs. */
export function filesOf(html: string, page: string): string[] {
  const values = [...html.matchAll(/\s(?:src|href)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))/gi)];
  const sets = [...html.matchAll(/\ssrcset\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))/gi)];
  const names = [
    ...values.map((m) => m[1] ?? m[2] ?? m[3] ?? ''),
    ...sets.flatMap((m) =>
      (m[1] ?? m[2] ?? m[3] ?? '').split(',').map((s) => s.trim().split(/\s+/)[0] ?? ''),
    ),
  ];
  return [...new Set(names.map((name) => new URL(name, page).href))];
}

/** The type of each kind of file, as the server gives it (src/mcp/api/assets.rs). */
const TYPES: Record<string, string> = {
  css: 'text/css',
  ico: 'image/x-icon',
  jpeg: 'image/jpeg',
  jpg: 'image/jpeg',
  js: 'text/javascript',
  json: 'application/json',
  mjs: 'text/javascript',
  png: 'image/png',
  svg: 'image/svg+xml',
  txt: 'text/plain',
  wasm: 'application/wasm',
  webmanifest: 'application/manifest+json',
  webp: 'image/webp',
  woff: 'font/woff',
  woff2: 'font/woff2',
};

/** The type a file has to be served as, by the end of its name. */
const typeOf = (file: string) =>
  TYPES[new URL(file).pathname.split('.').at(-1)?.toLowerCase() ?? ''];

/**
 * Fails unless `origin` serves the built page, and every file it names from itself.
 * Returns the images among them: only a browser can tell whether they are ones.
 */
export async function expectBuiltUi(origin: string): Promise<string[]> {
  const page = await fetch(`${origin}/`, { redirect: 'error' });
  const policy = page.headers.get('content-security-policy') ?? '';
  if (page.status !== 200 || !policy.includes("script-src 'self'")) {
    throw new Error(
      'the binary does not have the UI built in: build it with its `ui` feature, after `npm run build`.',
    );
  }
  const files = filesOf(await page.text(), `${origin}/`);
  const named = (type: string) => files.some((f) => typeOf(f) === type);
  if (!named('text/javascript') || !named('text/css')) {
    throw new Error('the page of the UI names no script or no style');
  }
  for (const file of files) {
    const { origin: from, pathname } = new URL(file);
    if (from !== origin) throw new Error(`the page of the UI names a file of ${from}`);
    const answer = await fetch(file, { redirect: 'error' });
    // A path the server does not know can be answered with the page itself, or a message.
    const type = (answer.headers.get('content-type') ?? '').split(';')[0]?.trim().toLowerCase();
    const wanted = typeOf(file);
    if (!wanted) throw new Error(`no type is known for an asset of the page: ${pathname}`);
    const size = (await answer.arrayBuffer()).byteLength;
    if (answer.status !== 200 || type !== wanted || size === 0) {
      throw new Error(`the binary lacks an asset of its own page: ${pathname}`);
    }
  }
  return files.filter((file) => typeOf(file)?.startsWith('image/'));
}
