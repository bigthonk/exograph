// Can an assistant follow the guide as written? The calls are checked against the
// contract's schemas, then made in page order on a disposable memory, and the answers
// printed under them are compared with the ones Exograph gives.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { once } from 'node:events';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';

const HERE = 'https://exograph.ai/agents/';
const BLOB = 'https://github.com/bigthonk/exograph/blob/main/';
const repo = fileURLToPath(new URL('../../', import.meta.url));
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
const html = read('index.html');
const guide = read('guide.txt');
const { tools, $defs } = JSON.parse(read('../../docs/contract/tools-v2.json'));

// ---- The two forms of the page

const entities = { lt: '<', gt: '>', quot: '"', amp: '&' };
const decode = text => text.replace(/&(\w+);/g, (whole, name) => {
  assert.ok(name in entities, 'an entity this test does not know: ' + whole);
  return entities[name];
});
const main = html.match(/<main[^>]*>([\s\S]*)<\/main>/)[1];
const htmlBlocks = [...main.matchAll(/<pre[^>]*><code>([\s\S]*?)<\/code><\/pre>/g)].map(m => decode(m[1]));
const textBlocks = [...guide.matchAll(/^```\n([\s\S]*?)\n```$/gm)].map(m => m[1]);

/** Words and punctuation, in order. Markup, list markers and code blocks are left out, and
 * the page's curly quotes count as the plain text's straight ones. */
const words = text => text.replace(/[‘’]/g, "'").replace(/[“”]/g, '"').split(/\s+/).filter(Boolean).join(' ');
const htmlWords = words(decode(main
  .replace(/<pre[^>]*>[\s\S]*?<\/pre>/g, ' ')
  .replace(/<\/?(?:a|b|code|em|strong)\b[^>]*>/g, '')
  .replace(/<[^>]*>/g, ' ')));
const textWords = words(guide
  .replace(/^```\n[\s\S]*?\n```$/gm, ' ')
  .replace(/^(?:#+ |- |> ?)/gm, '')
  .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
  .replace(/\*\*|`/g, ''));

/** Where a link of either form leads, with one spelling for each page of the site. */
function target(href) {
  const url = new URL(href, HERE);
  url.pathname = url.pathname.replace(/index\.html$/, '');
  return url.href;
}
const htmlLinks = [...main.matchAll(/<a href="([^"]+)"/g)].map(m => target(m[1]));
const textLinks = [...guide.matchAll(/\]\(([^)]+)\)/g)].map(m => target(m[1]));

test('the plain text says what the page says', () => {
  assert.equal(textWords, htmlWords);
  assert.deepEqual(textBlocks, htmlBlocks);
  assert.deepEqual(textLinks, htmlLinks);
  // The plain text is read on its own, away from the site.
  for (const [, href] of guide.matchAll(/\]\(([^)]+)\)/g)) assert.match(href, /^https:/);
});

const slug = heading => heading.toLowerCase().replace(/[^\p{L}\p{N} _-]/gu, '').replaceAll(' ', '-');

test('every link leads to a file and section that exist', () => {
  const hrefs = [...html.matchAll(/ (?:(?:href|src)="([^"]+)"|content="(https:[^"]+)")/g)].map(m => m[1] ?? m[2]);
  for (const href of new Set([...hrefs, ...textLinks])) {
    const url = new URL(href, HERE);
    const id = decodeURIComponent(url.hash.slice(1));
    if (url.href.startsWith(BLOB)) {
      const file = join(repo, url.href.slice(BLOB.length).split('#')[0]);
      assert.ok(existsSync(file), 'no file for ' + href);
      if (id) {
        const heads = [...readFileSync(file, 'utf8').matchAll(/^#+ (.+)$/gm)].map(m => slug(m[1]));
        assert.ok(heads.includes(id), 'no section for ' + href);
      }
    } else if (url.origin === new URL(HERE).origin) {
      const page = url.pathname + (url.pathname.endsWith('/') ? 'index.html' : '');
      const file = join(repo, 'site', page);
      assert.ok(existsSync(file), 'no page for ' + href);
      if (id) assert.ok(readFileSync(file, 'utf8').includes(` id="${id}"`), 'no section for ' + href);
    } else {
      assert.equal(url.href, 'https://github.com/bigthonk/exograph', 'a link to somewhere else');
    }
  }
  // Copies opened from a disk have no server to turn a folder into its page.
  for (const href of hrefs) assert.doesNotMatch(href, /^[^:]*\/$/, href);
});

test('a readable example comes before the tool schemas', () => {
  const stories = textLinks.findIndex(link => link.startsWith('https://exograph.ai/scenarios/'));
  const schemas = textLinks.indexOf(BLOB + 'docs/contract/tools-v2.json');
  assert.ok(stories >= 0 && stories < schemas, `stories ${stories}, schemas ${schemas}`);
});

// ---- The calls

/** Each call with what the page prints under it: fields of its answer, its `text`, or both.
 * An error printed after an answer is what the page says the same call gets a second time. */
const calls = [];
for (const block of textBlocks) {
  const [, tool, args] = block.match(/^([a-z_]+) (\{[\s\S]*\})$/) ?? [];
  if (tool) calls.push({ tool, args: JSON.parse(args), shown: [] });
  else if (block.startsWith('{"error"')) calls.push({ ...calls.at(-1), shown: [block] });
  else calls.at(-1).shown.push(block);
}

/** What JSON Schema 2020-12 says against a value, for the keywords the contract uses. */
function violations(value, schema, at) {
  const type = Array.isArray(value) ? 'array' : Number.isInteger(value) ? 'integer' : typeof value;
  const checks = {
    $ref: ref => violations(value, $defs[ref.split('/').at(-1)], at),
    type: want => want === type || `is ${type}, not ${want}`,
    enum: all => all.includes(value) || `is not one of ${all}`,
    pattern: p => new RegExp(p, 'u').test(value) || `does not match ${p}`,
    minLength: n => value.length >= n || 'is too short',
    maxLength: n => value.length <= n || 'is too long',
    minimum: n => value >= n || `is under ${n}`,
    maximum: n => value <= n || `is over ${n}`,
    minItems: n => value.length >= n || 'has too few items',
    maxItems: n => value.length <= n || 'has too many items',
    uniqueItems: () => new Set(value.map(v => JSON.stringify(v))).size === value.length || 'repeats an item',
    minProperties: n => Object.keys(value).length >= n || 'has too few fields',
    required: names => names.filter(n => !(n in value)).map(n => `${at} has no ${n}`),
    additionalProperties: () => Object.keys(value).filter(k => !(k in schema.properties)).map(k => `${at}.${k} is unknown`),
    items: item => value.flatMap((v, i) => violations(v, item, `${at}[${i}]`)),
    properties: all => Object.keys(value).filter(k => k in all).flatMap(k => violations(value[k], all[k], `${at}.${k}`)),
    description: () => true,
    default: () => true,
  };
  if (schema.type && schema.type !== type) return [`${at} is ${type}, not ${schema.type}`];
  return Object.entries(schema).flatMap(([keyword, rule]) => {
    assert.ok(keyword in checks, 'a schema keyword this test does not know: ' + keyword);
    const found = checks[keyword](rule);
    return found === true ? [] : Array.isArray(found) ? found : [`${at} ${found}`];
  });
}

test('every call on the page fits the current schemas', () => {
  assert.deepEqual([...new Set(calls.map(c => c.tool))].sort(), ['links', 'note_append', 'read', 'search', 'status']);
  for (const { tool, args } of calls) {
    assert.deepEqual(violations(args, tools[tool].inputSchema, tool), []);
  }
  // The check can fail.
  const [write] = calls.filter(c => c.tool === 'note_append');
  const bad = structuredClone(write.args);
  bad.expected_checksum = 'sha256:...';
  bad.observations[0].provenance = 'verified';
  delete bad.observations[0].category;
  bad.source = 'made up';
  assert.equal(violations(bad, tools.note_append.inputSchema, 'note_append').length, 4);
});

test('every line id on the page is the id of the line it names', () => {
  // Contract 4.4: of the line without its marker.
  const id = line => createHash('sha256').update(line).digest('hex').slice(0, 12);
  const lines = textBlocks.flatMap(b => [...b.matchAll(/^- (\[.+)$/gm)].map(m => m[1]));
  const known = new Set(lines.map(id));
  const ids = textBlocks.flatMap(b => [...b.matchAll(/(?<=#\^|"line_id": ")[0-9a-f]{12}/g)].map(m => m[0]));
  assert.ok(ids.length > 0);
  for (const each of ids) assert.ok(known.has(each), each);
  // In the example, a correction and a dispute each follow the line they are about.
  const pointing = lines.filter(line => line.includes('#^'));
  assert.equal(pointing.length, 2);
  for (const line of pointing) assert.ok(line.includes(`#^${id(lines[lines.indexOf(line) - 1])}]]`), line);
});

// ---- The disposable memory

const files = {
  'exograph.toml': `schema = 2
organisation = "example"

[people.alice]
teams = ["release"]

[people.bob]
teams = ["release"]

[agents.claude-code]
owner = "person:alice"

[agents.cursor]
owner = "person:alice"
`,
  'vaults/team/release/sources/release-planning-2026-12-18.md': `# Release planning 2026-12-18

m1 Bob: When does build 814 go out?

m2 Alice: Tuesday.
`,
  'vaults/team/release/sources/release-call-2026-12-21.md': `# Release call 2026-12-21

m1 Bob: The upgrade test hasn't finished.

m2 Alice: Then hold build 814 until it passes. I'll give the final go-ahead.

m3 Bob: Last time, customers were offline for ten minutes.
`,
  'vaults/team/release/sources/support-call-2026-12-22.md': `# Support call 2026-12-22

m1 Alice: How long will customers be offline?

m2 Bob: Thirty minutes. This upgrade also rebuilds the search index.
`,
  'vaults/team/release/sources/build-814-test-report.md': `# Build 814 test report

2026-12-23: upgrade test passed. All 12,480 records match.
`,
};
const alice = ['--as', 'person:alice'];
const bob = ['--as', 'person:bob'];
const claudeCode = ['--as', 'agent:claude-code', '--for', 'person:alice'];
const cursor = ['--as', 'agent:cursor', '--for', 'person:alice'];

/** The lines that were there before Cursor's chat, each written by its own author. */
function seed(run) {
  for (const [path, text] of Object.entries(files)) {
    mkdirSync(dirname(join(run.root, path)), { recursive: true });
    writeFileSync(join(run.root, path), text);
  }
  const release = { note: 'releases/build-814.md', title: 'Build 814' };
  const ids = [];
  const line = (who, note, category, text, provenance, source, at) => {
    const args = {
      vault: 'team/release', note: note.note,
      ...(note.checksum ? { expected_checksum: note.checksum } : { title: note.title }),
      observations: [{ category, text, provenance, sources: [{ title: source, at }], date: source.slice(-10) }],
    };
    run.exograph('sync', '--no-fetch');
    const wrote = JSON.parse(run.exograph('call', ...who, 'note_append', JSON.stringify(args)));
    note.checksum = wrote.checksum;
    ids.push(wrote.written[0].line_id);
  };
  line(alice, release, 'decision', 'Release build 814 on Tuesday', 'stated', 'Release planning 2026-12-18', 'm2');
  line(alice, release, 'supersedes', `Hold build 814 until the upgrade test passes, then wait for Alice's go-ahead; replaces [[Build 814#^${ids[0]}]]`,
    'stated', 'Release call 2026-12-21', 'm2');
  line(claudeCode, release, 'estimate', 'Customers will be offline for ten minutes', 'inferred', 'Release call 2026-12-21', 'm3');
  line(bob, release, 'contradiction', `Customers will be offline for thirty minutes, not ten [[Build 814#^${ids[2]}]]`,
    'stated', 'Support call 2026-12-22', 'm2');
  line(claudeCode, { note: 'support/upgrade-notice.md', title: 'Upgrade notice' }, 'estimate',
    'Tell customers to expect ten minutes offline', 'inferred', 'Release call 2026-12-21', 'm3');
  run.exograph('sync', '--no-fetch');
}

/** Opens an MCP session with a server over stdio, as the guide's reader has it. */
async function session(server) {
  const lines = createInterface({ input: server.stdout })[Symbol.asyncIterator]();
  let last = 0;
  const send = message => server.stdin.write(JSON.stringify({ jsonrpc: '2.0', ...message }) + '\n');
  const request = async (method, params) => {
    send({ id: ++last, method, params });
    for (;;) {
      const { value, done } = await lines.next();
      assert.ok(!done, 'the server ended');
      const message = JSON.parse(value);
      if (message.id !== last) continue;
      assert.ok(message.result, value);
      return message.result;
    }
  };
  await request('initialize', {
    protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'agents-guide', version: '1' },
  });
  send({ method: 'notifications/initialized' });
  return async (name, args) => (await request('tools/call', { name, arguments: args })).structuredContent;
}

/** Line ids, author ids, checksums and the stamped day change with every recording. This
 * pairs each one on the page with one of this run, and holds it to that pair. */
class Pairs {
  static token = /sha256:[0-9a-f]{64}|(?<=\^|^)[0-9a-f]{12}(?=\]|$)|(?<=\(by:[a-z-]+)@[0-9a-f]{8} \d{4}-\d\d-\d\d/g;
  page = new Map();
  live = new Map();

  same(page, live, at) {
    const [p, l] = [page, live].map(text => text.match(Pairs.token) ?? []);
    assert.equal(page.replace(Pairs.token, '…'), live.replace(Pairs.token, '…'), at);
    p.forEach((token, i) => {
      assert.equal(this.page.get(token) ?? l[i], l[i], `${at}: ${token} stood for something else before`);
      assert.equal(this.live.get(l[i]) ?? token, token, `${at}: the page calls one thing by two names`);
      this.page.set(token, l[i]);
      this.live.set(l[i], token);
    });
  }

  /** The page's arguments with this run's ids in them. */
  fill(value) {
    return JSON.parse(JSON.stringify(value), (_, v) => typeof v !== 'string' ? v : v.replace(Pairs.token, token => {
      assert.ok(this.page.has(token), token + ' is used before an answer gave it');
      return this.page.get(token);
    }));
  }
}

/** Fields that say an answer is less than it looks. The page may not leave one out. */
const telling = ['superseded_by', 'superseded', 'more', 'truncated', 'match', 'partial', 'unindexed', 'cut', 'drift'];

/** Every printed field is in the answer. Lists are printed whole, objects may be shortened. */
function shows(page, live, pairs, at) {
  if (typeof page === 'string' && typeof live === 'string') return pairs.same(page, live, at);
  if (page === null || typeof page !== 'object') return assert.equal(live, page, at);
  assert.ok(live && typeof live === 'object', `${at} is ${live}`);
  if (Array.isArray(page)) assert.equal(live.length, page.length, `${at}: ${JSON.stringify(live)}`);
  for (const field of telling) {
    const value = live[field];
    const says = Array.isArray(value) ? value.length > 0 : Boolean(value);
    assert.ok(!says || field in page, `${at}.${field} is ${JSON.stringify(value)}, and the page leaves it out`);
  }
  for (const [key, value] of Object.entries(page)) shows(value, live[key], pairs, `${at}.${key}`);
}

test('the page prints what a real memory answers', { skip: !process.env.EXOGRAPH_BIN && 'EXOGRAPH_BIN names no program' }, async t => {
  const binary = resolve(process.env.EXOGRAPH_BIN);
  const root = mkdtempSync(join(tmpdir(), 'exograph-agents-'));
  let server;
  t.after(async () => {
    if (server?.exitCode === null && server.signalCode === null) {
      server.stdin.end();
      await once(server, 'exit');
    }
    rmSync(root, { recursive: true, force: true });
  });
  const env = { PATH: process.env.PATH, HOME: root };
  seed({
    root,
    exograph: (command, ...args) => execFileSync(binary, [command, '--root', root, ...args], { env, encoding: 'utf8' }),
  });
  server = spawn(binary, ['serve', '--root', root, ...cursor], { env, stdio: ['pipe', 'pipe', 'ignore'] });
  const call = await session(server);
  const pairs = new Pairs();
  for (const [n, { tool, args, shown }] of calls.entries()) {
    const at = `call ${n + 1}, ${tool}`;
    const answer = await call(tool, pairs.fill(args));
    assert.ok(shown.length > 0, at + ' has no answer on the page');
    for (const block of shown) {
      if (block.startsWith('{')) {
        shows(JSON.parse(block), answer, pairs, at);
      } else {
        // The end of the text: a note's front matter and headings are not printed.
        assert.equal(typeof answer.text, 'string', `${at}: ${JSON.stringify(answer)}`);
        const lines = answer.text.trimEnd().split('\n').slice(-block.split('\n').length);
        pairs.same(block, lines.join('\n'), at);
        assert.ok(!answer.truncated && !answer.cut, at);
      }
    }
  }
});
