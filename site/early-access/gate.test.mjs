// Does the form stay closed until every setting is there, and do the settings in the
// repository fit the page beside them?
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';
import { problems, unnamed } from './gate.js';
import { settings } from './settings.js';
import { check } from './tests/check-endpoint.mjs';
import { example, kept, startEndpoint } from './tests/mock.mjs';

const read = file => readFileSync(new URL(file, import.meta.url), 'utf8');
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

test('the check of an endpoint passes the mock, and finds each flaw', async t => {
  const flaws = {
    none: [],
    forgetful: ['the same id again', 'of two requests'],
    racy: ['of two requests'],
    telling: ['the answer to a known address'],
    foreign: ['the page at https://exograph.ai may not read'],
  };
  for (const [flaw, starts] of Object.entries(flaws)) {
    const endpoint = await startEndpoint(flaw);
    t.after(() => endpoint.close());
    const wrong = await check(endpoint.endpoint, 'reader@example.test');
    assert.equal(wrong.length, starts.length, `${flaw}: ${wrong}`);
    starts.forEach((start, i) => assert.ok(wrong[i].startsWith(start), `${flaw}: ${wrong[i]}`));
    if (flaw === 'none') assert.equal(endpoint.saved.length, 2);
  }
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
  const scripts = readdirSync(new URL('.', import.meta.url)).filter(name => name.endsWith('.js'));
  assert.deepEqual(scripts.sort(), ['gate.js', 'interest.js', 'settings.js']);
  // The settings hold names, which may contain any word.
  for (const script of ['gate.js', 'interest.js']) {
    assert.doesNotMatch(read(script), /console|storage|cookie|indexedDB|history|sendBeacon|searchParams|innerHTML|location\.(?!href\))/i, script);
  }
});
