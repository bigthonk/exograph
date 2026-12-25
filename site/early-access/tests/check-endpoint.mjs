// Checks what README.md asks of an endpoint and the preview cannot show. It stores two invented
// requests there, so run it on an endpoint of your own, before the form opens:
//   node site/early-access/tests/check-endpoint.mjs https://interest.example.org/v1/requests
import { randomUUID } from 'node:crypto';
import { pathToFileURL } from 'node:url';

const origin = 'https://exograph.ai';

/** What is wrong with the endpoint, as sentences. */
export async function check(endpoint, email) {
  const wrong = [];
  const ask = (method, more) => fetch(endpoint, {
    method, redirect: 'manual', signal: AbortSignal.timeout(15_000), ...more, headers: { Origin: origin, ...more.headers },
  });
  const send = async id => {
    const reply = await ask('POST', {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, email, agreedTo: 'A test of the endpoint' }),
    });
    const body = await reply.text();
    let status;
    try {
      ({ status } = JSON.parse(body));
    } catch {
      // Not the JSON of README.md. The comparison below says so.
    }
    return { code: reply.status, body, status, allowed: reply.headers.get('access-control-allow-origin') };
  };

  const preflight = await ask('OPTIONS', {
    headers: { 'Access-Control-Request-Method': 'POST', 'Access-Control-Request-Headers': 'content-type' },
  });
  await preflight.arrayBuffer();
  const headers = (preflight.headers.get('access-control-allow-headers') ?? '').toLowerCase();
  if (!preflight.ok || !headers.includes('content-type')) wrong.push('the OPTIONS request is not answered');

  const id = randomUUID();
  const first = await send(id);
  if (first.status !== 'received' || ![200, 201].includes(first.code)) wrong.push('a new request is not "received"');
  for (const allowed of [preflight.headers.get('access-control-allow-origin'), first.allowed]) {
    if (![origin, '*'].includes(allowed)) wrong.push(`the page at ${origin} may not read an answer`);
  }
  const again = await send(id);
  if (again.status !== 'duplicate' || ![200, 409].includes(again.code)) wrong.push('the same id again is not a "duplicate"');

  // Both at once, as when a visitor tries again while the first request is still being stored.
  const other = randomUUID();
  const pair = await Promise.all([send(other), send(other)]);
  if (pair.map(({ status }) => status).sort().join() !== 'duplicate,received') {
    wrong.push('of two requests with one id at the same time, not exactly one is "received"');
  }
  // By now the address is known. Nobody may be able to tell.
  const known = pair.find(({ status }) => status === 'received');
  if (known && (known.code !== first.code || known.body !== first.body)) {
    wrong.push('the answer to a known address differs from the answer to a new one');
  }
  return [...new Set(wrong)];
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const email = `endpoint-test-${randomUUID()}@example.com`;
  const wrong = await check(process.argv[2], email)
    .catch(error => [`no answer from ${process.argv[2]}: ${error.cause?.message ?? error.message}`]);
  for (const what of wrong) console.error(`WRONG: ${what}`);
  if (!wrong.length) console.log('The endpoint answers as README.md asks.');
  console.log(`Now look in every store: it should hold exactly two requests from ${email}. Delete them.`);
  process.exitCode = wrong.length ? 1 : 0;
}
