// An import without an extension must find the same file on every system. macOS and
// Windows ignore the case of a file name, so beside `milestones.ts` the import
// './Milestones' finds that file there and `Milestones.tsx` on Linux. CI builds the UI on
// Linux alone, and the macOS archives of a release then fail to build.

import { expect, it } from 'vitest';

/** The endings Vite tries, in its order (`resolve.extensions`). */
const ENDINGS = ['.mjs', '.js', '.mts', '.ts', '.jsx', '.tsx', '.json'];
const IMPORT = /(?:\bfrom|\bimport)\s*\(?\s*['"](\.[^'"?]+)['"]/g;

/** Each import that a system without case would take to another file, or to none. */
function astray(files: Record<string, string>): string[] {
  const byCase = new Map<string, string[]>();
  for (const name of Object.keys(files)) {
    const key = name.toLowerCase();
    byCase.set(key, [...(byCase.get(key) ?? []), name]);
  }
  const wrong: string[] = [];
  for (const [importer, text] of Object.entries(files)) {
    for (const [, path] of text.matchAll(IMPORT)) {
      const wanted = new URL(path ?? '', `file://${importer}`).pathname;
      // As written, then with each ending, then as a folder: the order of Vite.
      const tries = ['', ...ENDINGS, ...ENDINGS.map((e) => `/index${e}`)].map((e) => wanted + e);
      const exact = tries.find((t) => t in files);
      const folded = tries.map((t) => byCase.get(t.toLowerCase())).find((found) => found);
      // A style sheet or a file outside src is not in the list, on any system.
      if (!exact && !folded) continue;
      if (folded?.length !== 1 || folded[0] !== exact) {
        wrong.push(
          `${importer} imports ${path ?? ''}, which may be ${(folded ?? []).join(' or ')}`,
        );
      }
    }
  }
  return wrong;
}

it('tells an import that finds another file where case is ignored', () => {
  const both = { '/src/a/Card.tsx': '', '/src/a/card.ts': '' };
  const from = (path: string) => ({ ...both, '/src/a/index.ts': `export { x } from '${path}';` });
  expect(astray(from('./Card'))).toEqual([
    '/src/a/index.ts imports ./Card, which may be /src/a/card.ts',
  ]);
  expect(astray(from('./card'))).toEqual([]);
  expect(astray(from('./Card.tsx'))).toEqual([]);
  // The wrong case, which Linux refuses and macOS takes.
  expect(astray(from('./CARD.tsx'))).toHaveLength(1);
  expect(astray({ '/src/b.ts': "import('./a/Card');", ...both })).toHaveLength(1);
});

it('finds the same file for every import, whether or not case counts', () => {
  const files = import.meta.glob<string>('/src/**/*.{ts,tsx}', {
    query: '?raw',
    import: 'default',
    eager: true,
  });
  expect(files).toHaveProperty(['/src/main.tsx']);
  expect(astray(files)).toEqual([]);
});
