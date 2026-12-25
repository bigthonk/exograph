// A stand-in for the owner's private endpoint, and a copy of site/ whose form is open and sends
// to it. Both listen on this machine only. Requests are kept in memory and never printed.
import { readFileSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';
import { days, unnamed } from './page/gate.js';

// Where the page is until the site takes it in. Only these four lines, and the import above, know.
export const folder = new URL('./page/', import.meta.url);
export { understood } from './page/answers.js';
export { problems, unnamed } from './page/gate.js';
export { settings as committed } from './page/settings.js';

const site = fileURLToPath(new URL('../../', import.meta.url));

/** Settings that open the form. All of it is invented. */
export const example = {
  endpoint: null, // startSite fills this in.
  operator: 'Example Operator',
  deletionContact: 'privacy@example.test',
  keepDays: 90,
  deletionTested: '2026-12-01',
  priceToAskAbout: 'US$10 per person a month',
};

const html = text => text.replace(/[&<>"]/g, sign => `&#${sign.codePointAt()};`);

/** The paragraph "kept" of index.html, which tells people what holds for answers they sent, also
 *  after the form closed and without JavaScript. */
export const kept = settings => `<p id="kept">${unnamed(settings).length
  ? 'Before it opens, this page will name who receives your answers, how long they are kept and whom to ask for deletion.'
  : `If you sent us your answers while it was open, ${html(settings.operator)} keeps them for ${days(settings)} at most. `
    + `To have them deleted sooner, write to <a href="mailto:${settings.deletionContact}">${settings.deletionContact}</a>.`}</p>`;

/** What a visitor of the open page agrees to, as the page puts it in `agreedTo`. */
export function agreement(settings) {
  const page = readFileSync(new URL('index.html', folder), 'utf8');
  const terms = {
    operator: settings.operator,
    host: new URL(settings.endpoint).hostname,
    keep: days(settings),
    contact: settings.deletionContact,
  };
  const [, told] = page.match(/<div [^>]*id="terms"[^>]*>([^]*?)<\/div>/);
  const [, agreed] = page.match(/<span id="agreement">([^]*?)<\/span>/);
  return `${told.trim()} ${agreed}`
    .split(/<\w+ data-term="(\w+)">/)
    .map((part, i) => (i % 2 ? terms[part] : part.replace(/<[^>]*>/g, '').replace(/\s+/g, ' ')))
    .join('');
}

async function listen(handler, port = 0) {
  const server = createServer((request, reply) => {
    handler(request, reply).catch(() => reply.destroy());
  });
  await new Promise((resolve, reject) => server.on('error', reject).listen(port, '127.0.0.1', resolve));
  return {
    origin: `http://127.0.0.1:${server.address().port}`,
    close: () => {
      server.closeAllConnections();
      return new Promise(resolve => server.close(resolve));
    },
  };
}

// The name in front of the @ picks a fault. Any other address is saved.
export const faults = {
  refused: reply => reply(400, 'invalid'),
  unfit: reply => reply(422, 'invalid'),
  unavailable: reply => reply(503, 'unavailable'),
  busy: reply => reply(429, 'unavailable'),
  broken: (_, raw) => raw.writeHead(500, { 'Content-Type': 'text/html' }).end('<h1>Error</h1>'),
  page: (_, raw) => raw.writeHead(200, { 'Content-Type': 'text/html' }).end('<h1>Welcome</h1>'),
  liar: reply => reply(500, 'received'),
  odd: reply => reply(200, 'toString'),
  list: reply => reply(200, ['received']),
  none: (_, raw) => raw.writeHead(200, { 'Content-Type': 'application/json' }).end('null'),
  moved: (_, raw) => raw.writeHead(307, { Location: '/elsewhere' }).end(),
  silent: () => {},
};

/** The endpoint of README.md. `saved` holds the requests, `seen` what each call looked like.
 *  With `agreedTo` it refuses a request that agrees to anything else. */
export async function startEndpoint(agreedTo) {
  const saved = [];
  const seen = [];
  const lost = new Set();
  const server = await listen(async (request, raw) => {
    let body = '';
    for await (const part of request) body += part;
    seen.push({ method: request.method, url: request.url, headers: request.headers, body });
    raw.setHeader('Access-Control-Allow-Origin', request.headers.origin ?? 'null');
    raw.setHeader('Access-Control-Allow-Headers', 'Content-Type');
    const reply = (code, status) =>
      raw.writeHead(code, { 'Content-Type': 'application/json' }).end(JSON.stringify({ status }));
    if (request.method === 'OPTIONS') return raw.writeHead(204).end();
    if (request.method !== 'POST' || request.url !== '/interest') return raw.writeHead(404).end();
    const sent = JSON.parse(body);
    const name = sent.email.split('@')[0];
    if (Object.hasOwn(faults, name)) return faults[name](reply, raw);
    if (agreedTo !== undefined && sent.agreedTo !== agreedTo) return reply(422, 'invalid');
    // The names "conflict" and "stored" get the other status that README.md allows with a word.
    if (saved.some(({ id }) => id === sent.id)) {
      return reply(name === 'conflict' ? 409 : 200, 'duplicate');
    }
    saved.push(sent);
    // Saved, but a proxy in between gives up before the first answer gets back.
    if (['lost', 'conflict'].includes(name) && !lost.has(sent.id)) {
      lost.add(sent.id);
      return raw.writeHead(504, { 'Content-Type': 'text/html' }).end('<h1>Gateway timeout</h1>');
    }
    return reply(name === 'stored' ? 200 : 201, 'received');
  });
  return { ...server, endpoint: `${server.origin}/interest`, saved, seen };
}

/** An endpoint that gives its answers to `OPTIONS` and to the first, second, third and fourth
 *  `POST` from a list, whatever is asked. */
export async function startScript(answers) {
  let posts = 0;
  const server = await listen(async (request, raw) => {
    request.resume();
    const { code, body, headers } = answers[request.method === 'OPTIONS' ? 0 : ++posts];
    raw.writeHead(code, headers).end(body);
  });
  return { ...server, endpoint: `${server.origin}/interest` };
}

const types = {
  '.html': 'text/html', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.png': 'image/png',
};

/** Serves site/ with these settings, and with a policy that lets the page reach their endpoint.
 *  `policy` stands in for the connect-src that would allow it. */
export async function startSite(settings, policy, port) {
  const connect = policy ?? (URL.canParse(settings.endpoint) ? new URL(settings.endpoint).origin : "'none'");
  return listen(async (request, reply) => {
    let path = normalize(decodeURIComponent(new URL(request.url, 'http://site').pathname));
    if (path.endsWith('/')) path += 'index.html';
    const [, own] = path.match(/^\/early-access\/([^/]*)$/) ?? [];
    let file;
    try {
      file = await readFile(own ? new URL(own, folder) : join(site, path));
    } catch {
      return reply.writeHead(404).end();
    }
    if (path === '/early-access/index.html') {
      file = file.toString().replace(/connect-src [^;]*/, () => `connect-src ${connect}`)
        .replace(/<p id="kept">.*<\/p>/, () => kept(settings));
    }
    if (path === '/early-access/settings.js') file = `export const settings = ${JSON.stringify(settings)};`;
    return reply.writeHead(200, { 'Content-Type': types[extname(path)] ?? 'text/plain' }).end(file);
  }, port);
}
