// The token sheet against the design spec (docs/ui/DESIGN.md, section 3): every colour
// has the spec's value in both themes, every contrast pair section 3.6 lists holds at
// the ratio it states and at least the WCAG AA minimum, and components use only the
// spec's type sizes and spacing steps.

import { describe, expect, it } from 'vitest';

import spec from '../../../docs/ui/DESIGN.md?raw';
import styles from '../styles.css?raw';
import sheet from './tokens.css?raw';

function section(from: string, to: string): string {
  const start = spec.indexOf(from);
  const end = spec.indexOf(to, start);
  if (start < 0 || end < 0) throw new Error(`no section ${from}`);
  return spec.slice(start, end);
}

/** `--name: #rrggbb;` declarations inside the first block that `selector` opens. */
function block(selector: string): Map<string, string> {
  const start = sheet.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`no block ${selector}`);
  const body = sheet.slice(start, sheet.indexOf('\n}', start));
  return new Map(
    [...body.matchAll(/^\s*--([a-z0-9-]+):\s*(#[0-9a-f]{6});/gm)].map((m) => [
      m[1] ?? '',
      m[2] ?? '',
    ]),
  );
}

const LIGHT = block(':root');
const DARK = new Map([...LIGHT, ...block(":root[data-theme='dark']")]);

function specColours(from: string, to: string): Map<string, string> {
  return new Map(
    [...section(from, to).matchAll(/^\| `--([a-z0-9-]+)` \| `(#[0-9a-f]{6})` \|/gm)].map((m) => [
      m[1] ?? '',
      m[2] ?? '',
    ]),
  );
}

function luminance(hex: string): number {
  const channel = (i: number) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * channel(1) + 0.7152 * channel(3) + 0.0722 * channel(5);
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

function colour(theme: Map<string, string>, name: string): string {
  const value = theme.get(name);
  if (!value) throw new Error(`no token --${name}`);
  return value;
}

describe('the token sheet', () => {
  it('has every colour of the spec, at the spec value, in light and dark', () => {
    const light = specColours('### 3.4', '### 3.5');
    const dark = specColours('### 3.5', '### 3.6');
    expect(light.size).toBeGreaterThan(40);
    expect([...dark.keys()]).toEqual([...light.keys()]);
    for (const [name, hex] of light) expect([name, LIGHT.get(name)]).toEqual([name, hex]);
    for (const [name, hex] of dark) expect([name, DARK.get(name)]).toEqual([name, hex]);
    // And no colour the spec does not have (section 17).
    expect([...LIGHT.keys()].filter((name) => !light.has(name))).toEqual([]);
  });

  it('meets every contrast ratio section 3.6 states', () => {
    const table = section('### 3.6', '## 4.');
    let checked = 0;
    // Text on the four chrome surfaces, one table per theme: 4.5:1.
    for (const [theme, from, to] of [
      [LIGHT, 'Light text on the four chrome surfaces', 'Dark text on'],
      [DARK, 'Dark text on the four chrome surfaces', 'Paired fills'],
    ] as const) {
      const part = table.slice(table.indexOf(from), table.indexOf(to));
      for (const m of part.matchAll(
        /^\| `([a-z0-9-]+)` `#[0-9a-f]{6}` \| ([\d.]+) \| ([\d.]+) \| ([\d.]+) \| ([\d.]+) \|$/gm,
      )) {
        const fg = colour(theme, m[1] ?? '');
        ['bg', 'surface', 'surface-2', 'surface-3'].forEach((bg, i) => {
          const ratio = contrast(fg, colour(theme, bg));
          expect([m[1], bg, ratio >= 4.5]).toEqual([m[1], bg, true]);
          expect(ratio).toBeCloseTo(Number(m[i + 2]), 1);
          checked += 1;
        });
      }
    }
    // Paired fills (text, 4.5:1) and non-text marks (3:1), light and dark.
    for (const [from, to, minimum] of [
      ['Paired fills', 'Non-text, 3:1 minimum', 4.5],
      ['Non-text, 3:1 minimum', 'Colour is never the only carrier', 3],
    ] as const) {
      const part = spec.slice(spec.indexOf(from), spec.indexOf(to));
      for (const m of part.matchAll(
        /^\| `([a-z0-9-]+)` on `([a-z0-9-]+)` \| ([\d.]+) \| ([\d.]+) \|$/gm,
      )) {
        for (const [theme, stated] of [
          [LIGHT, m[3]],
          [DARK, m[4]],
        ] as const) {
          const ratio = contrast(colour(theme, m[1] ?? ''), colour(theme, m[2] ?? ''));
          expect([m[1], m[2], ratio >= minimum]).toEqual([m[1], m[2], true]);
          expect(ratio).toBeCloseTo(Number(stated), 1);
          checked += 1;
        }
      }
    }
    expect(checked).toBeGreaterThan(150);
  });
});

describe('the components', () => {
  const sources = import.meta.glob<string>(['../**/*.tsx', '!../**/*.test.tsx'], {
    query: '?raw',
    import: 'default',
    eager: true,
  });
  const files = Object.entries(sources);

  it('use only the spacing steps 4 8 12 16 20 24 32 40 48 64', () => {
    const allowed = new Set(['0', '1', '2', '3', '4', '5', '6', '8', '10', '12', '16', 'auto']);
    const spacing =
      /(?<![\w-])-?(?:gap-x|gap-y|space-x|space-y|gap|px|py|pt|pb|ps|pe|pl|pr|p|mx|my|mt|mb|ms|me|ml|mr|m)-([\w.[\]/]+)/g;
    const off = files.flatMap(([file, text]) =>
      [...text.matchAll(spacing)]
        // The palette sits 12vh from the top (section 5): a position, not a gap.
        .filter((m) => !allowed.has(m[1] ?? '') && !/^\[\d+vh\]$/.test(m[1] ?? ''))
        .map((m) => `${file}: ${m[0]}`),
    );
    expect(off).toEqual([]);
  });

  /** The colours `code` spells out itself, in the ways this code base has used or could. */
  function rawColours(code: string): string[] {
    const names =
      'white|black|gr[ae]y|silver|red|maroon|orange|yellow|gold|lime|green|teal|cyan|aqua|blue|navy|purple|fuchsia|magenta|pink|brown';
    const scales =
      'slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose';
    const patterns = [
      // A hex, also as a class's arbitrary value: `bg-[#fff]`.
      /(?<=['"`:\s[(,])#(?:[\da-f]{3,4}|[\da-f]{6}|[\da-f]{8})(?=['"`;,\s\])])/gi,
      /\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(/gi,
      // A name as a whole string or arbitrary value, or in a declaration of a style sheet.
      new RegExp(`(?<=['"]|-\\[)(?:${names})(?=['"\\]])`, 'gi'),
      new RegExp(
        `\\b(?:color|background|fill|stroke|outline|border|shadow)[a-z-]*:[^;{}'"]*?(?<![\\w-])(?:${names})(?![\\w-])`,
        'gi',
      ),
      // Tailwind's own colours. styles.css clears them, so such a class sets nothing.
      // (`font-black` is a weight.)
      new RegExp(`(?<=[a-z]-)(?<!font-)(?:white|black|(?:${scales})-\\d+)(?![\\w-])`, 'g'),
    ];
    const text = code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
    return patterns.flatMap((pattern) => [...text.matchAll(pattern)].map((m) => m[0]));
  }

  it('take every colour from the token sheet (issue 705)', () => {
    for (const raw of [
      '<path fill="white" />',
      `fill={dir ? 'white' : 'red'}`,
      `ctx.fillStyle = '#141414';`,
      '`rgba(255,255,255,${a})`',
      'a { background: white; }',
      'a { box-shadow: 0 0 0 1px #888; }',
      'a { border: 1px solid black; }',
      'className="bg-white"',
      'className="hover:bg-neutral-100"',
      'className="border-t-neutral-200"',
      'className="bg-[#fff]"',
      'className="bg-[white]"',
      'className="inset-ring-white drop-shadow-black"',
      '<path fill="WHITE" />',
    ])
      expect([raw, rawColours(raw).length > 0]).toEqual([raw, true]);
    for (const fine of [
      'className="bg-map text-map-ink hover:bg-map-ink/10"',
      'a { background: color-mix(in srgb, var(--map) 65%, transparent); white-space: nowrap; }',
      'fill="transparent"',
      'className="font-black"',
      'palette[red]',
    ])
      expect([fine, rawColours(fine)]).toEqual([fine, []]);

    const styled = import.meta.glob<string>(
      ['../**/*.{ts,tsx,css}', '!../**/*.test.{ts,tsx}', '!./tokens.css'],
      { query: '?raw', import: 'default', eager: true },
    );
    expect(Object.keys(styled).length).toBeGreaterThan(100);
    // What the two canvases fall back to when the page has no token sheet.
    expect(
      Object.entries(styled).flatMap(([file, text]) => rawColours(text).map((c) => [file, c])),
    ).toEqual([
      ['../atlas/render.ts', '#808080'],
      ['../recap/player/draw.ts', 'black'],
      ['../recap/player/draw.ts', 'white'],
      // Pictures that leave the app: no token sheet exists there, so each has its own palette.
      ['../sharing/movie/draw.ts', '#ffffff'],
      ['../sharing/movie/draw.ts', '#9a9a9a'],
      ['../sharing/movie/draw.ts', '#141414'],
      ['../sharing/movie/draw.ts', '#3a3a3a'],
      ['../sharing/movie/draw.ts', '#0e0e0e'],
      ['../sharing/movie/draw.ts', '#6a6a6a'],
      ['../sharing/movie/draw.ts', '#f0f0f0'],
      ['../sharing/movie/draw.ts', '#c8c8c8'],
      ['../sharing/portrait/index.ts', '#181818'],
      ['../sharing/portrait/index.ts', '#fafafa'],
      ['../sharing/portrait/index.ts', '#fafafa'],
      ['../sharing/portrait/index.ts', '#181818'],
    ]);
  });

  it('use only the type scale, never an arbitrary size', () => {
    expect(files.filter(([, text]) => /\btext-\[\d/.test(text)).map(([file]) => file)).toEqual([]);
  });

  it('express the type scale and every CSS font size in rem, never px (issue 1552)', () => {
    const tokens = new Map(
      [...styles.matchAll(/^\s*(--text-[a-z0-9-]+):\s*([^;]+);/gm)].map((m) => [
        m[1] ?? '',
        (m[2] ?? '').trim(),
      ]),
    );
    expect(tokens.get('--text-xs')).toBe('0.75rem');
    expect(tokens.get('--text-xs--line-height')).toBe('1rem');
    expect(tokens.get('--text-sm')).toBe('0.8125rem');
    expect(tokens.get('--text-sm--line-height')).toBe('1.125rem');
    expect(tokens.get('--text-md')).toBe('0.875rem');
    expect(tokens.get('--text-md--line-height')).toBe('1.25rem');
    expect(tokens.get('--text-lg')).toBe('1rem');
    expect(tokens.get('--text-lg--line-height')).toBe('1.5rem');
    expect(tokens.get('--text-xl')).toBe('1.25rem');
    expect(tokens.get('--text-xl--line-height')).toBe('1.75rem');
    expect(tokens.get('--text-2xl')).toBe('1.5rem');
    expect(tokens.get('--text-2xl--line-height')).toBe('2rem');
    expect(tokens.get('--text-mono')).toBe('0.78125rem');
    expect(tokens.get('--text-mono--line-height')).toBe('1.125rem');

    const sheets = import.meta.glob<string>(['../**/*.css'], {
      query: '?raw',
      import: 'default',
      eager: true,
    });
    expect(Object.keys(sheets).length).toBeGreaterThanOrEqual(5);
    const pxFonts = Object.entries(sheets).flatMap(([file, text]) => {
      const stripped = text.replace(/\/\*[\s\S]*?\*\//g, '');
      const hits = [
        ...stripped.matchAll(/\bfont-size\s*:[^;{}]*?\d+(?:\.\d+)?px\b/gi),
        ...stripped.matchAll(/\bfont\s*:[^;{}]*?\d+(?:\.\d+)?px\b/gi),
      ];
      return hits.map((m) => `${file}: ${m[0].replace(/\s+/g, ' ').trim()}`);
    });
    expect(pxFonts).toEqual([]);
  });
});
