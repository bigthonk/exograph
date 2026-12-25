// Checks what README.md asks of an endpoint and the preview cannot show. It sends requests with an
// invented address, as the page at exograph.ai would, so run it before the form opens:
//   node site/early-access/tests/check-endpoint.mjs /path/to/settings.mjs
import { randomUUID } from 'node:crypto';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { agreement, problems, understood } from './mock.mjs';

const origin = 'https://exograph.ai';

/** What is wrong with the endpoint of these settings, as sentences. */
export async function check(settings, email) {
  const wrong = new Set();
  const ask = async (method, headers, body) => {
    const reply = await fetch(settings.endpoint, {
      method, body, redirect: 'manual', signal: AbortSignal.timeout(15_000), headers: { Origin: origin, ...headers },
    });
    const text = await reply.text();
    // The browser hides an answer without this from the page.
    if (![origin, '*'].includes(reply.headers.get('access-control-allow-origin'))) {
      wrong.add(`the page at ${origin} may not read every answer`);
    }
    return { ok: reply.ok, code: reply.status, headers: reply.headers, text };
  };
  const send = async id => {
    const { code, text } = await ask('POST', { 'Content-Type': 'application/json' },
      JSON.stringify({ id, email, agreedTo: agreement(settings) }));
    return { code, text, word: understood(code, text) };
  };

  const preflight = await ask('OPTIONS', {
    'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'content-type',
  });
  const names = (preflight.headers.get('access-control-allow-headers') ?? '').split(',').map(name => name.trim().toLowerCase());
  if (!preflight.ok || !(names.includes('content-type') || names.includes('*'))) {
    wrong.add('the OPTIONS request is not answered so that the page may send JSON');
  }

  const id = randomUUID();
  const first = await send(id);
  if (first.word !== 'received') wrong.add('a new request is not "received"');
  if ((await send(id)).word !== 'duplicate') wrong.add('the same id again is not a "duplicate"');

  // Both at once, as when a visitor tries again while the first request is still being stored.
  const other = randomUUID();
  const pair = await Promise.all([send(other), send(other)]);
  if (pair.map(({ word }) => word).sort().join() !== 'duplicate,received') {
    wrong.add('two requests with one id at the same time are not one "received" and one "duplicate"');
  }
  // By now the address is known. Nobody may be able to tell.
  const known = pair.find(({ word }) => word === 'received');
  if (known && first.word === 'received' && (known.code !== first.code || known.text !== first.text)) {
    wrong.add('the answer to a known address differs from the answer to a new one');
  }
  return [...wrong];
}

async function main(file) {
  if (!file) return ['give the path of a settings file'];
  const { settings } = await import(pathToFileURL(resolve(file)).href);
  // The policy is written when the form opens, so here it fits.
  const policy = URL.canParse(settings.endpoint) ? `connect-src ${new URL(settings.endpoint).origin}` : '';
  const unfit = problems(settings, policy);
  if (unfit.length) return unfit;
  const email = `endpoint-test-${randomUUID()}@example.com`;
  console.log(`After this, look in every store: it should hold exactly two requests from ${email}. Delete them.`);
  return check(settings, email);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const wrong = await main(process.argv[2]).catch(error => [`no answer: ${error.cause?.message ?? error.message}`]);
  for (const what of wrong) console.error(`WRONG: ${what}`);
  if (!wrong.length) console.log('The endpoint answers as README.md asks.');
  process.exitCode = wrong.length ? 1 : 0;
}
