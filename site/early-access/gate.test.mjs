// Does the form stay closed until every setting is there, and do the settings in the
// repository fit the page beside them?
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { check } from './tests/check-endpoint.mjs';
import {
  agreement, committed as settings, example, folder, kept, problems, startEndpoint, startScript, understood, unnamed,
} from './tests/mock.mjs';

const read = file => readFileSync(new URL(file, folder), 'utf8');
const policyOf = html => html.match(/http-equiv="Content-Security-Policy" content="([^"]*)"/)[1];
const endpoint = 'https://interest.example.test/v1/requests';
const policy = "default-src 'none'; connect-src https://interest.example.test; form-action 'none'";
const complete = { ...example, endpoint };
const day = offset => new Date(Date.now() + offset * 86_400_000).toISOString().slice(0, 10);

test('the settings in the repository fit the page', () => {
  const committed = policyOf(read('index.html'));
  if (settings.endpoint === null) assert.match(committed, /; connect-src 'none';/);
  else assert.deepEqual(problems(settings, committed), []);
  assert.match(committed, /; form-action 'none'$/);
  assert.deepEqual(Object.keys(settings), Object.keys(example));
  // Who keeps the answers, how long, and who deletes them: all three or none, and in the page itself.
  const named = [settings.operator, settings.deletionContact, settings.keepDays].filter(value => value !== null);
  assert.ok([0, 3].includes(named.length));
  assert.equal(unnamed(settings).length, 3 - named.length);
  assert.ok(read('index.html').includes(kept(settings)), `index.html needs this line: ${kept(settings)}`);
});

test('complete settings open the form, with an amount to ask about or without', () => {
  assert.deepEqual(problems(complete, policy), []);
  assert.deepEqual(problems({ ...complete, priceToAskAbout: null }, policy), []);
  assert.deepEqual(problems({ ...complete, deletionTested: day(0), keepDays: 1 }, policy), []);
});

test('the words for people who sent answers show any name as it is', () => {
  assert.match(kept({ ...complete, operator: 'Example <Europe> & Co' }), /open, Example &#60;Europe&#62; &#38; Co keeps them for 90 days/);
});

test('Pages includes only the early-access page and its assets', t => {
  const out = mkdtempSync(join(tmpdir(), 'exograph-export-'));
  t.after(() => rmSync(out, { recursive: true }));
  const { status, stderr } = spawnSync('python3', ['scripts/pages/pages.py', 'export', 'HEAD', out],
    { cwd: fileURLToPath(new URL('../../', import.meta.url)), encoding: 'utf8' });
  assert.equal(status, 0, stderr);
  assert.ok(existsSync(join(out, 'style.css')));
  assert.deepEqual(readdirSync(join(out, 'early-access')).sort(),
    ['answers.js', 'early-access.css', 'gate.js', 'index.html', 'interest.js', 'settings.js']);
});

test('an answer counts when its word and its HTTP status belong together', () => {
  const pairs = { received: [200, 201], duplicate: [200, 409], invalid: [400, 422], unavailable: [429, 503] };
  for (const [word, codes] of Object.entries(pairs)) {
    for (const code of [200, 201, 202, 307, 400, 404, 409, 422, 429, 500, 503]) {
      const wanted = codes.includes(code) ? word : 'unknown';
      assert.equal(understood(code, JSON.stringify({ status: word })), wanted, `${code} ${word}`);
      assert.equal(understood(code, JSON.stringify({ status: [word] })), 'unknown', `${code} [${word}]`);
    }
  }
  for (const body of ['', '<h1>Welcome</h1>', 'null', '{}', '"received"', '{"status":"toString"}', '{"status":null}']) {
    assert.equal(understood(200, body), 'unknown', body);
  }
});

const agreedTo = 'What happens to your answers Who gets them: Example Operator, through interest.example.test. '
  + 'What for: deciding whether to offer managed hosting, and writing to you about a pilot. Nothing else. '
  + 'How long: 90 days at most, then they are deleted. To have them deleted sooner: write to privacy@example.test. '
  + 'I agree that my answers are kept and that you may write to me about a managed-hosting pilot.';

test('the check of an endpoint sends the words that the page would, and passes the mock', async t => {
  assert.equal(agreement(complete), agreedTo);
  assert.ok(agreement({ ...complete, operator: 'A <B> & Co', keepDays: 1 }).includes('A <B> & Co, through'));
  // browser.test.mjs sends the page's own request to an endpoint that is as strict.
  const strict = { ...example, endpoint: 'http://127.0.0.1/' };
  const endpoint = await startEndpoint(agreement(strict));
  t.after(() => endpoint.close());
  assert.deepEqual(await check({ ...strict, endpoint: endpoint.endpoint }, 'reader@example.test'), []);
  assert.equal(endpoint.saved.length, 2);
  assert.deepEqual(await check({ ...strict, endpoint: endpoint.endpoint, keepDays: 30 }, 'reader@example.test'),
    ['a new request is not "received"', 'the same id again is not a "duplicate"',
      'two requests with one id at the same time are not one "received" and one "duplicate"']);
});

const reads = { 'Access-Control-Allow-Origin': 'https://exograph.ai' };
const say = (code, status, headers = reads) => ({ code, headers, body: JSON.stringify({ status }) });
const allow = names => ({ code: 204, headers: { ...reads, 'Access-Control-Allow-Headers': names } });
/** The answers to OPTIONS, a new request, the same again, and two at once. */
const good = [allow('Content-Type'), say(201, 'received'), say(200, 'duplicate'), say(201, 'received'), say(200, 'duplicate')];
async function checked(t, answers) {
  const endpoint = await startScript(answers);
  t.after(() => endpoint.close());
  return check({ ...example, endpoint: endpoint.endpoint }, 'reader@example.test');
}

test('the check of an endpoint takes everything that the page can use', async t => {
  const [, first, again, one, two] = good;
  for (const names of ['content-type', 'X-Other, cOnTeNt-TyPe ,X-More', '*']) {
    assert.deepEqual(await checked(t, [allow(names), first, again, one, two]), [], names);
  }
  // Either of the two requests at the same time may be the one that is stored.
  assert.deepEqual(await checked(t, [good[0], first, again, two, one]), []);
  assert.deepEqual(await checked(t, [good[0], first, say(409, 'duplicate'), one, say(409, 'duplicate')]), []);
  const any = { 'Access-Control-Allow-Origin': '*' };
  assert.deepEqual(await checked(t, good.map(answer => ({ ...answer, headers: { ...answer.headers, ...any } }))), []);
});

test('the check of an endpoint finds each fault in each answer', async t => {
  const said = [
    [/OPTIONS request is not answered/], [/new request is not/], [/same id again is not/], [/two requests with one id/], [/two requests with one id/],
  ];
  const unreadable = [/may not read every answer/];
  for (const [i, answer] of good.entries()) {
    const word = answer.body && JSON.parse(answer.body).status;
    const spoiled = [
      [{ ...answer, code: 500 }, said[i]],
      ...['https://example.test', 'null', undefined].map(origin => {
        const headers = { ...answer.headers, 'Access-Control-Allow-Origin': origin };
        if (!origin) delete headers['Access-Control-Allow-Origin'];
        return [{ ...answer, headers }, unreadable];
      }),
      ...(word ? [[say(answer.code, [word]), said[i]], [say(answer.code, 'invalid'), said[i]]] : []),
    ];
    for (const [bad, wanted] of spoiled) {
      const wrong = await checked(t, good.with(i, bad));
      const what = `answer ${i}: ${JSON.stringify(bad)}: ${wrong}`;
      assert.equal(wrong.length, wanted.length, what);
      wanted.forEach((pattern, n) => assert.match(wrong[n], pattern, what));
    }
  }
  for (const names of ['X-Content-Type-Options', 'Content-Type-Other', '', 'Content']) {
    assert.match((await checked(t, good.with(0, allow(names)))).join(), /^the OPTIONS request is not answered[^,]*$/, names);
  }
  // Stored twice, and an address given away.
  assert.match((await checked(t, good.with(2, good[1]))).join(), /^the same id again/);
  assert.match((await checked(t, good.with(4, good[1]))).join(), /^two requests with one id/);
  assert.match((await checked(t, good.with(3, say(200, 'received')))).join(), /^the answer to a known address/);
});

test('an ordinary mailbox can be the deletion contact', () => {
  for (const deletionContact of ['privacy@example.test', 'First.Last+exograph@mail.my-example.co.uk', 'a_b@example.test']) {
    assert.deepEqual(unnamed({ ...complete, deletionContact }), []);
  }
});

test('without an endpoint the form is closed, whatever else is set', () => {
  assert.equal(problems({ ...complete, endpoint: null }, policy).length, 1);
});

const bad = {
  endpoint: [undefined, '', 7, 'interest', 'http://interest.example.test/v1/requests', 'http://127.0.0.1/interest',
    'https://user:secret@interest.example.test/', 'https://interest.example.test/?key=secret',
    'https://interest.example.test/#secret', 'https://interest.example.test/?', ' https://interest.example.test/',
    'mailto:a@example.test', 'javascript:alert(1)',
    'https:interest.example.test/v1/requests', 'https:/interest.example.test/', 'https:\\\\interest.example.test/',
    '//interest.example.test/'],
  operator: [null, undefined, '', '  ', ' Someone', 'x'.repeat(81), 3],
  deletionContact: [null, undefined, '', 'someone', 'https://github.com/bigthonk/exograph/issues', 'a@b',
    'a@example.test?subject=x', 'a b@example.test', 'mailto:a@example.test', 'a@example..test', 'a..b@example.test',
    'a@example.test,b@example.test', 'a@-example.test'],
  keepDays: [null, undefined, 0, -1, 1.5, 366, '90', NaN, Infinity],
  deletionTested: [null, undefined, '', 'yes', true, '2026-2-1', '2026-02-30', '2026-13-01', day(2)],
  priceToAskAbout: [undefined, '', ' ', 10, {}, 'x'.repeat(81)],
};
for (const [name, values] of Object.entries(bad)) {
  test(`one wrong setting keeps the form closed: ${name}`, () => {
    for (const value of values) {
      const wrong = problems({ ...complete, [name]: value }, policy);
      assert.equal(wrong.length, 1, `${String(value)}: ${wrong}`);
      assert.ok(wrong[0].startsWith(name), wrong[0]);
    }
  });
}

test('a setting that the page does not know, such as a key, keeps the form closed', () => {
  assert.match(problems({ ...complete, apiKey: 'secret' }, policy).join(), /no setting named apiKey/);
});

test('the policy has to name the origin of the endpoint, and nothing more', () => {
  for (const sources of ["'none'", '*', 'https:', 'https://other.example.test', 'https://interest.example.test:8443',
    'https://interest.example.test https://other.example.test']) {
    const wrong = problems(complete, policy.replace(/connect-src [^;]*/, `connect-src ${sources}`));
    assert.equal(wrong.length, 1, sources);
  }
  assert.equal(problems(complete, "default-src 'none'").length, 1);
});

test('a public page never sends to the machine of its visitor', () => {
  for (const origin of ['https://localhost:8443', 'https://127.0.0.1', 'https://127.1.2.3', 'https://[::1]:8443',
    'https://api.localhost', 'https://localhost.', 'http://localhost']) {
    const allows = policy.replace(/connect-src [^;]*/, `connect-src ${origin}`);
    const setting = { ...complete, endpoint: `${origin}/interest` };
    assert.equal(problems(setting, allows).length, 1, origin);
    assert.deepEqual(problems(setting, allows, 'http://localhost:8758/early-access/'), [], origin);
  }
});

test('an unencrypted endpoint works on this machine only, for a page on this machine', () => {
  const mock = { ...complete, endpoint: 'http://127.0.0.1:9/interest' };
  const allows = policy.replace(/connect-src [^;]*/, 'connect-src http://127.0.0.1:9');
  assert.deepEqual(problems(mock, allows, 'http://127.0.0.1:8/early-access/'), []);
  assert.equal(problems(mock, allows, 'https://exograph.ai/early-access/').length, 1);
  assert.equal(problems({ ...complete, endpoint: 'http://192.0.2.1/interest' },
    policy.replace(/connect-src [^;]*/, 'connect-src http://192.0.2.1'), 'http://127.0.0.1:8/').length, 1);
});

test('the published scripts have nothing that stores, logs or adds to an address', () => {
  const scripts = readdirSync(folder).filter(name => name.endsWith('.js'));
  assert.deepEqual(scripts.sort(), ['answers.js', 'gate.js', 'interest.js', 'settings.js']);
  // The settings hold names, which may contain any word.
  for (const script of ['answers.js', 'gate.js', 'interest.js']) {
    assert.doesNotMatch(read(script), /console|storage|cookie|indexedDB|history|sendBeacon|searchParams|innerHTML|location\.(?!href\))/i, script);
  }
});
