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

/** Fails unless `origin` serves the built page, and every file it names from itself. */
export async function expectBuiltUi(origin: string): Promise<void> {
  const page = await fetch(`${origin}/`, { redirect: 'error' });
  const policy = page.headers.get('content-security-policy') ?? '';
  if (page.status !== 200 || !policy.includes("script-src 'self'")) {
    throw new Error(
      'the binary does not have the UI built in: build it with its `ui` feature, after `npm run build`.',
    );
  }
  const files = filesOf(await page.text(), `${origin}/`);
  const named = (type: string) => files.some((f) => new URL(f).pathname.endsWith(type));
  if (!named('.js') || !named('.css')) {
    throw new Error('the page of the UI names no script or no style');
  }
  for (const file of files) {
    const { origin: from, pathname } = new URL(file);
    if (from !== origin) throw new Error(`the page of the UI names a file of ${from}`);
    const answer = await fetch(file, { redirect: 'error' });
    // A path the server does not know can be answered with the page itself.
    const type = (answer.headers.get('content-type') ?? 'text/html').toLowerCase();
    const size = (await answer.arrayBuffer()).byteLength;
    if (answer.status !== 200 || type.includes('text/html') || size === 0) {
      throw new Error(`the binary lacks an asset of its own page: ${pathname}`);
    }
  }
}
