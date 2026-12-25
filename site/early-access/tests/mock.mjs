// A stand-in for the owner's private endpoint, and a copy of site/ whose form is open and sends
// to it. Both listen on this machine only. Requests are kept in memory and never printed.
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize } from 'node:path';
import { fileURLToPath } from 'node:url';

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

/** The endpoint of README.md. `saved` holds the requests, `seen` what each call looked like. */
export async function startEndpoint() {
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
    if (saved.some(({ id }) => id === sent.id)) return reply(200, 'duplicate');
    saved.push(sent);
    // Saved, but a proxy in between gives up before the first answer gets back.
    if (name === 'lost' && !lost.has(sent.id)) {
      lost.add(sent.id);
      return raw.writeHead(504, { 'Content-Type': 'text/html' }).end('<h1>Gateway timeout</h1>');
    }
    return reply(201, 'received');
  });
  return { ...server, endpoint: `${server.origin}/interest`, saved, seen };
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
    let file;
    try {
      file = await readFile(join(site, path));
    } catch {
      return reply.writeHead(404).end();
    }
    if (path === '/early-access/index.html') {
      file = file.toString().replace(/connect-src [^;]*/, `connect-src ${connect}`);
    }
    if (path === '/early-access/settings.js') file = `export const settings = ${JSON.stringify(settings)};`;
    return reply.writeHead(200, { 'Content-Type': types[extname(path)] ?? 'text/plain' }).end(file);
  }, port);
}
