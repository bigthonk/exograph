// Serves a folder on this machine the way the public host does: folders by their index
// page, a redirect to the trailing slash, a 404 for the rest.
import { readFile, readdir, stat } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, sep } from 'node:path';

const types = {
  '.css': 'text/css; charset=utf-8',
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json',
  '.md': 'text/markdown; charset=utf-8',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.txt': 'text/plain; charset=utf-8',
  '.xml': 'application/xml',
};

/** Whether a file of site/ belongs on the public site: READMEs and tests do not. */
export function published(path) {
  const parts = path.split('/');
  const file = parts.pop();
  return (
    file !== 'README.md' && !file.endsWith('.test.mjs') && !parts.some((p) => p.endsWith('-tests'))
  );
}

/** The addresses, relative to the site's root, of every page in the folder. */
export async function pagesIn(folder) {
  const files = await readdir(folder, { recursive: true });
  return files
    .map((file) => file.split(sep).join('/'))
    .filter((file) => published(file) && file.endsWith('.html'))
    .map((file) => file.replace(/(^|\/)index\.html$/, '$1'))
    .sort();
}

export async function serve(folder) {
  const server = createServer(async (request, response) => {
    const send = (status, headers, body) => response.writeHead(status, headers).end(body);
    const missing = () => send(404, { 'content-type': types['.html'] }, 'Not found');
    try {
      const { pathname, search } = new URL(request.url, 'http://localhost');
      let path = decodeURIComponent(pathname).slice(1);
      if (path.split(/[/\\]/).includes('..')) return missing();
      const found = await stat(join(folder, path));
      if (found.isDirectory()) {
        if (path && !path.endsWith('/')) return send(301, { location: `${pathname}/${search}` });
        path += 'index.html';
      }
      if (!published(path)) return missing();
      const type = types[extname(path)] ?? 'application/octet-stream';
      return send(200, { 'content-type': type }, await readFile(join(folder, path)));
    } catch {
      return missing();
    }
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  return {
    base: `http://127.0.0.1:${server.address().port}/`,
    close() {
      server.close();
      server.closeAllConnections();
    },
  };
}
