// A note's frontmatter, read the way the server reads it (src/vault/frontmatter.rs), so
// far as a view needs it: where the block ends, and a top-level scalar such as `title`
// (contract 4.1). A note pointer is `[[<title>#^<id>]]`, so the title must match the
// server's to the character.

type Value = { kind: 'scalar'; text: string } | { kind: 'null' } | { kind: 'other' };

export interface Frontmatter {
  /** Lines the block takes, both fences included; 0 when the note has none. */
  lines: number;
  /** Top-level keys; a repeated key keeps its last value. */
  values: Map<string, Value>;
}

/** Reads the frontmatter from the first lines of a note (split, without line ends). */
export function parseFrontmatter(lines: readonly string[]): Frontmatter {
  const none: Frontmatter = { lines: 0, values: new Map() };
  if (lines[0]?.replace(/^\uFEFF+/, '').trimEnd() !== '---') return none;
  let end = -1;
  for (let i = 1; i < lines.length; i += 1) {
    const line = lines[i]?.trimEnd();
    if (line === '---' || line === '...') {
      end = i;
      break;
    }
  }
  if (end < 0) return none;
  const content = lines.slice(1, end);
  const values = new Map<string, Value>();
  let i = 0;
  while (i < content.length) {
    const split = splitKey(content[i] ?? '');
    if (!split) {
      i += 1;
      continue;
    }
    const [key, rest] = split;
    // The key's lines: blank or indented ones, and for a block list `- item` lines too.
    let j = i + 1;
    const listAtMargin = rest === '';
    while (j < content.length) {
      const next = content[j] ?? '';
      const blank = next.trim() === '';
      const indented = next.startsWith(' ') || next.startsWith('\t');
      const item = listAtMargin && (next.startsWith('- ') || next.trimEnd() === '-');
      if (!(blank || indented || item)) break;
      j += 1;
    }
    values.set(key, readValue(rest, content.slice(i + 1, j)));
    i = j;
  }
  return { lines: end + 1, values };
}

/** A scalar as one line: whitespace runs collapsed, ends trimmed; undefined when absent, null, empty or not a scalar. */
export function frontmatterText(front: Frontmatter, key: string): string | undefined {
  const value = front.values.get(key);
  if (value?.kind !== 'scalar') return undefined;
  const text = value.text.split(/\s+/).filter(Boolean).join(' ');
  return text === '' ? undefined : text;
}

/** `key: rest` at the top level; undefined for a blank, comment, indented or keyless line. */
function splitKey(line: string): [string, string] | undefined {
  if (line.trim() === '' || /^[ \t#-]/.test(line)) return undefined;
  let rawKey: string;
  let rest: string;
  const quote = line[0];
  if (quote === '"' || quote === "'") {
    const close = line.indexOf(quote, 1);
    if (close < 0) return undefined;
    const after = line.slice(close + 1).trimStart();
    if (!after.startsWith(':')) return undefined;
    rawKey = line.slice(1, close);
    rest = after.slice(1);
  } else {
    let found = -1;
    for (let pos = line.indexOf(':'); pos >= 0; pos = line.indexOf(':', pos + 1)) {
      const after = line.slice(pos + 1);
      if (after === '' || after.startsWith(' ') || after.startsWith('\t')) {
        found = pos;
        break;
      }
    }
    if (found < 0) return undefined;
    rawKey = line.slice(0, found);
    rest = line.slice(found + 1);
  }
  const key = rawKey.trim();
  return key === '' ? undefined : [key, rest.trim()];
}

function readValue(rest: string, continuation: readonly string[]): Value {
  const firstCont = continuation.find((l) => l.trim() !== '');
  if (rest === '' || rest.startsWith('#')) {
    if (firstCont === undefined) return { kind: 'null' };
    if (isListItem(firstCont) || isNestedKey(firstCont)) return { kind: 'other' };
    return plainScalar('', continuation);
  }
  switch (rest[0]) {
    case '[':
    case '{':
    case '&':
    case '*':
    case '!':
      return { kind: 'other' };
    case '|':
    case '>':
      if (isBlockHeader(rest)) return blockScalar(rest, continuation);
      return plainScalar(rest, continuation);
    case '"':
      return { kind: 'scalar', text: doubleQuoted(joinFolded(rest, continuation)) };
    case "'":
      return { kind: 'scalar', text: singleQuoted(joinFolded(rest, continuation)) };
    default:
      return plainScalar(rest, continuation);
  }
}

function isListItem(line: string): boolean {
  const t = line.trim();
  return t === '-' || t.startsWith('- ');
}

function isNestedKey(line: string): boolean {
  const t = line.trim();
  if (t.startsWith('"') || t.startsWith("'")) return false;
  return t.endsWith(':') || t.includes(': ');
}

function isBlockHeader(rest: string): boolean {
  const header = (rest.split('#')[0] ?? '').trim();
  return /^[|>][+\-0-9]*$/.test(header);
}

function stripComment(s: string): string {
  if (s.startsWith('#')) return '';
  const at = [s.indexOf(' #'), s.indexOf('\t#')].filter((n) => n >= 0);
  return at.length > 0 ? s.slice(0, Math.min(...at)) : s;
}

function plainScalar(rest: string, continuation: readonly string[]): Value {
  let out = stripComment(rest).trim();
  let pendingBreak = false;
  for (const line of continuation) {
    const t = stripComment(line.trim()).trim();
    if (t === '') {
      pendingBreak = out !== '';
      continue;
    }
    if (out !== '') out += pendingBreak ? '\n' : ' ';
    pendingBreak = false;
    out += t;
  }
  return ['', '~', 'null', 'Null', 'NULL'].includes(out)
    ? { kind: 'null' }
    : { kind: 'scalar', text: out };
}

/** A quoted scalar wrapped onto later lines, joined: a backslash at a line's end joins with nothing. */
function joinFolded(rest: string, continuation: readonly string[]): string {
  let out = rest;
  let afterBlank = false;
  for (const line of continuation) {
    const t = line.trim();
    if (t === '') {
      out += '\n';
      afterBlank = true;
      continue;
    }
    const trailing = /\\*$/.exec(out)?.[0].length ?? 0;
    if (trailing % 2 === 1) {
      out = out.slice(0, -1);
    } else if (!afterBlank) {
      out = out.replace(/[ \t]+$/, '') + ' ';
    }
    afterBlank = false;
    out += t;
  }
  return out;
}

const ESCAPES: Record<string, string> = {
  n: '\n',
  t: '\t',
  r: '\r',
  '0': '\0',
  a: '\u0007',
  b: '\b',
  e: '\u001b',
  f: '\f',
  v: '\v',
  N: '\u0085',
  _: '\u00a0',
  L: '\u2028',
  P: '\u2029',
};

/** A double-quoted scalar from the start of `s`; unclosed, it runs to the end. */
function doubleQuoted(s: string): string {
  const chars = Array.from(s);
  let out = '';
  for (let i = 1; i < chars.length; i += 1) {
    const c = chars[i] ?? '';
    if (c === '"') return out;
    if (c !== '\\') {
      out += c;
      continue;
    }
    i += 1;
    const e = chars[i];
    if (e === undefined) break;
    if (e === 'x' || e === 'u' || e === 'U') {
      const want = e === 'x' ? 2 : e === 'u' ? 4 : 8;
      let hex = '';
      while (hex.length < want && /^[0-9a-fA-F]$/.test(chars[i + 1] ?? '')) {
        hex += chars[i + 1] ?? '';
        i += 1;
      }
      const code = hex.length === want ? Number.parseInt(hex, 16) : NaN;
      const valid = code <= 0x10ffff && !(code >= 0xd800 && code <= 0xdfff);
      out += Number.isNaN(code) || !valid ? `\\${e}${hex}` : String.fromCodePoint(code);
      continue;
    }
    out += ESCAPES[e] ?? e;
  }
  return out;
}

/** A single-quoted scalar from the start of `s`: `''` is a quote. */
function singleQuoted(s: string): string {
  let out = '';
  for (let i = 1; i < s.length; i += 1) {
    const c = s[i] ?? '';
    if (c !== "'") {
      out += c;
      continue;
    }
    if (s[i + 1] === "'") {
      out += "'";
      i += 1;
    } else {
      return out;
    }
  }
  return out;
}

function blockScalar(rest: string, continuation: readonly string[]): Value {
  const folded = rest.startsWith('>');
  const filled = continuation.filter((l) => l.trim() !== '');
  const indent =
    filled.length > 0 ? Math.min(...filled.map((l) => l.length - l.trimStart().length)) : 0;
  let out = '';
  let pendingBreak = false;
  for (const line of continuation) {
    if (line.trim() === '') {
      if (folded) pendingBreak = out !== '';
      else out += '\n';
      continue;
    }
    const text = line.slice(indent).trimEnd();
    if (folded) {
      if (out !== '') out += pendingBreak ? '\n' : ' ';
      pendingBreak = false;
      out += text;
    } else {
      if (out !== '' && !out.endsWith('\n')) out += '\n';
      out += text;
    }
  }
  out = out.trimEnd();
  return out === '' ? { kind: 'null' } : { kind: 'scalar', text: out };
}
