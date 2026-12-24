// Does the check fail on each defect it is there to catch, and only on that one?
// Offline: every page comes from fixtures/site, served on this machine.
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { cp, mkdtemp, readFile, rm, symlink, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { describe, test } from 'node:test';
import { fileURLToPath } from 'node:url';
import { baseOf, run, runLocal } from './run.mjs';
import { checkRedirects, isPrivate, judge, look, production, redirectsOf } from './links.mjs';
import { Report } from './report.mjs';
import { published, serve } from './serve.mjs';

const fixture = fileURLToPath(new URL('fixtures/site', import.meta.url));
const command = fileURLToPath(new URL('check', import.meta.url));

/** A copy of the fixture with `edits`, each `[file, text to replace, new text]`. */
async function copyOf(t, edits = [], place = '') {
  const folder = await mkdtemp(join(tmpdir(), 'public-site-'));
  t.after(() => rm(folder, { recursive: true, force: true }));
  await cp(fixture, join(folder, place), { recursive: true });
  for (const [file, from, to] of edits) {
    const path = join(folder, place, file);
    if (from === '') {
      await writeFile(path, to);
      continue;
    }
    const text = await readFile(path, 'utf8');
    assert.equal(text.split(from).length, 2, `"${from}" must be in ${file} once`);
    await writeFile(
      path,
      text.replace(from, () => to),
    );
  }
  return folder;
}

const start = (path, args) =>
  new Promise((resolve) => {
    execFile(path, args, (error, stdout, stderr) =>
      resolve({ code: error?.code ?? 0, stdout, stderr }),
    );
  });
const check = (...args) => start(command, args);

const failuresOf = (report) =>
  [...report.failures.values()].map((f) => ({ ...f, path: f.url.replace(report.base, '/') }));

/** A server that answers with `reply(request, response)`, and its address. */
async function server(t, reply) {
  const listening = createServer(reply);
  await new Promise((resolve) => listening.listen(0, '127.0.0.1', resolve));
  t.after(() => {
    listening.close();
    listening.closeAllConnections();
  });
  return `http://127.0.0.1:${listening.address().port}/`;
}

const shutMarkdown = [
  ['index.html', '<details>', '<details id="markdown">'],
  ['index.html', '<div id="markdown">', '<div>'],
];

test('the command passes the corrected fixture and fails the one that hides a section', async (t) => {
  const corrected = await check('--local', fixture);
  assert.equal(corrected.code, 0, corrected.stdout + corrected.stderr);
  assert.match(corrected.stdout, /^PASSED: 0 failures/m);
  assert.match(corrected.stdout, /3 pages/);
  assert.match(corrected.stdout, /^note: a defect of issue #\d+ in known-defects\.json was not/m);
  assert.match(corrected.stdout, /2 links to other sites were not read/);

  // The page answers 200 and holds the lines, but neither the link nor the address shows them.
  const hidden = await check('--local', await copyOf(t, shutMarkdown));
  assert.equal(hidden.code, 1, hidden.stdout + hidden.stderr);
  for (const name of ['section-opened', 'section-clicked', 'markdown-opened', 'markdown-clicked']) {
    assert.match(hidden.stdout, new RegExp(`${name}: http://127\\.0\\.0\\.1:\\d+/#markdown\\n`));
  }
  assert.match(hidden.stdout, /expected: the section #markdown in view\n/);
  assert.match(hidden.stdout, /observed: the section is inside a closed disclosure\n/);
  assert.match(hidden.stdout, /seen in: {2}phone, light, desktop, light\n/);
});

// Each defect: the checks to run, the edits, then what must be reported, as
// `[check, address, what was observed]`. Nothing else may be.
const home = '</main>';
const defects = {
  'a link to a page that is not there': [
    'crawl',
    [['index.html', home, `<a href="experience/">Our story</a>${home}`]],
    [['link', '/experience/', /^HTTP 404$/]],
  ],
  'a page that nothing links to, with a broken link': [
    'crawl',
    [['agents.html', '', '<!doctype html><title>Agents</title><a href="gone.txt">Text</a>']],
    [['link', '/gone.txt', /^HTTP 404$/]],
  ],
  'a link by the real address of the site to a page that is not there': [
    'crawl',
    [['index.html', home, `<a href="${production}mission/">Mission</a>${home}`]],
    [['link', '/mission/', /^HTTP 404$/]],
  ],
  'a page only the sitemap names, and an address of another site': [
    'crawl',
    [
      [
        'sitemap.xml',
        '',
        `<urlset><url><loc>${production}engineering/</loc></url><url><loc>https://example.test/</loc></url></urlset>`,
      ],
    ],
    [
      ['link', '/engineering/', /^HTTP 404$/],
      ['sitemap', '/sitemap.xml', /^https:\/\/example\.test\/$/],
    ],
  ],
  'an icon that is not there': [
    'crawl',
    [['index.html', 'href="favicon.svg"', 'href="icon.svg"']],
    [['link', '/icon.svg', /^HTTP 404$/]],
  ],
  'addresses of a former host': [
    'crawl',
    [
      [
        'index.html',
        'rel="canonical" href="https://exograph.ai/',
        'rel="canonical" href="https://old.test/',
      ],
      ['index.html', 'og:url" content="https://exograph.ai/', 'og:url" content="https://old.test/'],
      ['index.html', '"url": "https://exograph.ai/"', '"url": "https://old.test/"'],
      [
        'index.html',
        'og:image" content="https://exograph.ai/',
        'og:image" content="https://old.test/',
      ],
    ],
    [
      ['canonical', '/', /^https:\/\/old\.test\/$/],
      ['canonical', '/', /^https:\/\/old\.test\/$/],
      ['canonical', '/', /^https:\/\/old\.test\/$/],
      ['canonical', '/', /^https:\/\/old\.test\/social\/card\.png$/],
    ],
  ],
  'a shared link without its picture, and no canonical link': [
    'crawl',
    [
      ['index.html', 'social/card.png', 'social/gone.png'],
      ['index.html', '<link rel="canonical" href="https://exograph.ai/">', ''],
    ],
    [
      ['canonical', '/', /^HTTP 404, .*social\/gone\.png$/],
      ['canonical', '/', /^no a canonical link$/],
    ],
  ],
  'a canonical link of another page': [
    'crawl',
    [['demo/index.html', '</head>', `<link rel="canonical" href="${production}"></head>`]],
    [['canonical', '/demo/', /^https:\/\/exograph\.ai\/$/]],
  ],
  'a link to a section that is not there': [
    'sections',
    [['demo/index.html', home, `<a href="../index.html#limits">Limits</a>${home}`]],
    [
      ['section-opened', '/#limits', /no such section/],
      ['section-clicked', '/index.html#limits', /no such section/],
    ],
  ],
  'a section that is not displayed': [
    'sections',
    [['index.html', '<section id="install">', '<section id="install" hidden>']],
    [
      ['section-opened', '/#install', /the section is hidden/],
      ['section-clicked', '/#install', /the section is hidden/],
    ],
  ],
  'a section of a page linked without its slash': [
    'sections',
    [['demo/index.html', home, `<p><a href="../scenarios#gone">Gone</a></p>${home}`]],
    [
      ['section-opened', '/scenarios/#gone', /no story is shown/],
      ['section-clicked', '/scenarios/#gone', /no story is shown/],
    ],
  ],
  'a story link that selects nothing': [
    'sections',
    [['scenarios/stories.js', "'stale-decision':", "'stale':"]],
    [
      ['section-opened', '/scenarios/#stale-decision', /no story is shown/],
      ['section-clicked', '/scenarios/#stale-decision', /no story is shown/],
    ],
  ],
  'a link that something covers': [
    'sections',
    [['index.html', '<body>', '<body><div style="position: fixed; inset: 0; z-index: 1"></div>']],
    [
      ['section-clicked', '/', /Timeout/],
      ['section-clicked', '/', /Timeout/],
    ],
  ],
  'text wider than a phone': [
    'pages',
    [['demo/index.html', home, `<p style="width: 500px">A long line</p>${home}`]],
    [['overflow', '/demo/', /^<p> spans 16 to 516 px: "A long line"$/, 'phone']],
  ],
  'text wider than a phone inside a disclosure': [
    'pages',
    [
      [
        'demo/index.html',
        home,
        `<details><summary>More</summary><p style="width: 500px">A long line</p></details>${home}`,
      ],
    ],
    [['overflow', '/demo/', /^<p> spans 16 to 516 px/, 'phone']],
  ],
  'text wider than a desktop window only': [
    'pages',
    [
      [
        'demo/index.html',
        '</head>',
        '<style>@media (min-width: 1000px) { h1 { width: 1300px } }</style></head>',
      ],
    ],
    [['overflow', '/demo/', /^<h1> spans 16 to 1316 px/, 'desktop']],
  ],
  'a line that does not break, in a box that fits': [
    'pages',
    [['demo/index.html', home, `<p style="white-space: nowrap">${'Long. '.repeat(20)}</p>${home}`]],
    [['overflow', '/demo/', /^the page is \d+ px wide$/, 'phone']],
  ],
  'a page not made for phones': [
    'pages',
    [
      [
        'demo/index.html',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '',
      ],
    ],
    [['overflow', '/demo/', /^<header> spans 16 to 964 px/, 'phone']],
  ],
  'a dark mode that keeps the light colours': [
    'pages',
    [['style.css', '@media (prefers-color-scheme: dark)', '@media print']],
    ['', 'demo/', 'scenarios/'].map((route) => ['colours', `/${route}`, /^dark text$/, 'dark']),
  ],
  'text too faint to read in light mode': [
    'pages',
    [['demo/index.html', home, `<p style="color: #888888">Faint</p>${home}`]],
    [['colours', '/demo/', /^color-contrast at /, 'light']],
  ],
  'a script that throws, a console error and a missing file': [
    'pages',
    [
      ['demo/index.html', home, `<img src="gone.png" alt="Gone">${home}`],
      [
        'demo/demo.js',
        'let fresh = false;',
        'let fresh = false;\nconsole.error("Lost");\nsetTimeout(() => gone(), 0);',
      ],
    ],
    [
      ['console', '/demo/', /^Lost$/],
      ['console', '/demo/', /gone is not defined/],
      ['request', '/demo/', /^HTTP 404 for .*\/demo\/gone\.png$/],
    ],
  ],
  'a page without a heading': [
    'pages',
    [['demo/index.html', '<h1>When do we launch?</h1>', '']],
    [['page', '/demo/', /^no visible h1$/]],
  ],
  'a focus nobody can see': [
    'pages',
    [['demo/index.html', '</head>', '<style>#before { outline: none }</style></head>']],
    [['keyboard', '/demo/', /^no visible focus on "Before correction"$/]],
  ],
  'a transparent outline, in a section that is always light': [
    'pages',
    [
      [
        'demo/index.html',
        '</head>',
        `<style>
main { background: #f2f2f2; color: #101010 }
main :focus-visible { outline-color: #101010 }
main #before:focus-visible { outline-color: transparent }
</style></head>`,
      ],
    ],
    [['keyboard', '/demo/', /^no visible focus on "Before correction"$/]],
  ],
  'an outline that the focus takes away': [
    'pages',
    [
      [
        'demo/index.html',
        '</head>',
        '<style>#before { outline: 3px solid } #before:focus { outline: none }</style></head>',
      ],
    ],
    [['keyboard', '/demo/', /^no visible focus on "Before correction"$/]],
  ],
  'an outline that is there with or without the focus': [
    'pages',
    [
      [
        'demo/index.html',
        '</head>',
        '<style>#before { outline: 3px solid var(--ink) }</style></head>',
      ],
    ],
    [['keyboard', '/demo/', /^no visible focus on "Before correction"$/]],
  ],
  'a focus nobody can see in light mode': [
    'pages',
    [
      [
        'style.css',
        '.skip {',
        `@media (prefers-color-scheme: light) {
  #before:focus-visible {
    outline-color: #eeeeee;
  }
}
.skip {`,
      ],
    ],
    [['keyboard', '/demo/', /^no visible focus on "Before correction"$/, 'light']],
  ],
  'a control that swallows Tab': [
    'pages',
    [
      [
        'demo/demo.js',
        "find('before').onclick",
        "find('before').onkeydown = (event) => event.preventDefault();\nfind('before').onclick",
      ],
    ],
    [['keyboard', '/demo/', /^never reached "Reset"$/]],
  ],
  'the removed call to try the demo': [
    'journeys',
    [['index.html', home, `<p><a href="demo/index.html">See it work</a></p>${home}`]],
    [['removed-cta', '/', /^"See it work" leading to .*\/demo\/index\.html$/]],
  ],
  'the removed call by the real address of the site': [
    'journeys',
    [['index.html', home, `<p><a href="${production}demo">See it work</a></p>${home}`]],
    [['removed-cta', '/', /^"See it work" leading to https:\/\/exograph\.ai\/demo$/]],
  ],
  'the removed call under another address': [
    'journeys',
    [['index.html', home, `<button>Try it in your browser</button>${home}`]],
    [['removed-cta', '/', /^"Try it in your browser" leading to nothing$/]],
  ],
  'a homepage without the Markdown lines': [
    'journeys',
    [['index.html', '- [supersedes] The launch is Friday', 'Nothing']],
    [
      ['markdown-clicked', '/#markdown', /does not have those lines/],
      ['markdown-opened', '/#markdown', /does not have those lines/],
    ],
  ],
  'a client with the command of another': [
    'journeys',
    [['index.html', 'exograph init --client cursor', 'exograph init --client codex']],
    [['instructions', '/#install', /does not have them together/]],
  ],
  'a button that copies something else': [
    'journeys',
    [['copy.js', 'pre.textContent.trim()', "pre.textContent.trim() + ' --yes'"]],
    [['instructions', '/#install', /^copied "curl .* --yes" after "curl .* sh"$/]],
  ],
  'buttons that copy the command of another': [
    'journeys',
    [
      [
        'copy.js',
        'pre.textContent.trim()',
        "document.querySelectorAll('#install pre')[1].textContent",
      ],
    ],
    [['instructions', '/#install', /^copied "exograph init" after "curl .* sh"$/]],
  ],
  'a command that cannot be copied': [
    'journeys',
    [['copy.js', "querySelectorAll('#install pre')", "querySelectorAll('#install h2 + pre')"]],
    [['instructions', '/#install', /^1 buttons for 2 commands$/]],
  ],
  'a homepage that no longer leads to the stories': [
    'journeys',
    [['index.html', '<a href="scenarios/index.html">decision stories</a>', 'decision stories']],
    [['stories', '/', /^no link here leads to \/scenarios\/$/]],
  ],
  'a story that lost its link': [
    'journeys',
    [['scenarios/index.html', '<a href="#stale-decision">Stale</a>', '']],
    [['stories', '/scenarios/index.html#disputed-inference', /no link here/]],
  ],
  'a replay that does not start over': [
    'journeys',
    [
      [
        'scenarios/stories.js',
        '(index + 1) % steps.length',
        'Math.min(index + 1, steps.length - 1)',
      ],
    ],
    [['stories', '/scenarios/index.html#disputed-inference', /Replay shows another step/]],
  ],
  'a story that stands still': [
    'journeys',
    [['scenarios/stories.js', 'index = (index + 1) % steps.length;', '']],
    [['stories', '/scenarios/index.html#disputed-inference', /step 2 repeats an earlier one/]],
  ],
  'a correction that changes nothing': [
    'journeys',
    [['demo/demo.js', 'else corrected = true;', '']],
    [['handoff', '/demo/index.html', /^"ORIGINAL SESSION\. Thursday\./]],
  ],
  'a handoff that ends nowhere': [
    'journeys',
    [['demo/demo.js', "find('install').hidden = !(corrected && fresh);", '']],
    [['handoff', '/demo/index.html', /^no link to it is shown$/]],
  ],
  'a comparison that keeps the correction': [
    'journeys',
    [
      [
        'demo/demo.js',
        "find('before').onclick = () => {\n  corrected = false;",
        "find('before').onclick = () => {",
      ],
    ],
    [['handoff', '/demo/index.html', /^"FRESH SESSION\. Friday, moved from Thursday by Alice\./]],
  ],
  'a Reset that stays in the new session': [
    'journeys',
    [['demo/demo.js', 'corrected = fresh = false;', 'corrected = false;']],
    [['handoff', '/demo/index.html', /^"FRESH SESSION\. Thursday\./]],
  ],
  'story links that leave nothing to go back to': [
    'journeys',
    [
      [
        'scenarios/stories.js',
        "addEventListener('hashchange', select);",
        `addEventListener('hashchange', select);
document.querySelector('nav').onclick = (event) => {
  event.preventDefault();
  location.replace(event.target.href);
};`,
      ],
    ],
    [['stories', '/', /^the visitor is at http:\/\/127\.0\.0\.1:\d+\/$/]],
  ],
  'a header that does not lead home': [
    'journeys',
    [['demo/index.html', '<a href="../index.html">Home</a>', '<a href="index.html">Home</a>']],
    [['way-home', '/demo/index.html', /^the visitor is at .*\/demo\/index\.html$/]],
  ],
  'a skip link that leads nowhere': [
    'journeys',
    [['index.html', '<main id="main" tabindex="-1">', '<main>']],
    [['skip-link', '/#main', /the focus is not in the main part/]],
  ],
};

describe('each defect is reported, and nothing else', { concurrency: 4 }, () => {
  for (const [name, [part, edits, expected]] of Object.entries(defects)) {
    test(name, async (t) => {
      const report = await runLocal(await copyOf(t, edits), { only: [part] });
      const told = failuresOf(report);
      const all = JSON.stringify(told, (key, value) => (key === 'modes' ? [...value] : value), 1);
      for (const [kind, path, observed, seenIn] of expected) {
        const index = told.findIndex(
          (f) => f.check === kind && f.path === path && observed.test(f.observed),
        );
        assert.ok(index >= 0, `${kind} at ${path} is not in ${all}`);
        const [{ modes }] = told.splice(index, 1);
        // A defect of phones, or of dark mode, is seen in both such windows and in no other.
        if (part === 'pages') {
          assert.ok(
            [...modes].every((mode) => mode.includes(seenIn ?? '')),
            all,
          );
          assert.equal(modes.size, seenIn ? 2 : 4, all);
        } else if (part !== 'crawl') {
          assert.equal(modes.size, kind === 'skip-link' ? 1 : 2, all);
        }
      }
      assert.deepEqual(told, [], all);
      assert.equal(report.finish().code, 1);
    });
  }
});

test('a page that writes, or reaches for a server on this machine, is stopped and told', async (t) => {
  let hits = 0;
  const vault = await server(t, (request, response) => {
    hits += 1;
    response.end();
  });
  const script = `fetch('${vault}mcp', { method: 'POST' }).catch(() => {});
    fetch('${vault}status').catch(() => {});
    fetch('write', { method: 'POST' }).catch(() => {});
    new WebSocket('${vault.replace('http', 'ws')}live');`;
  const edits = [['demo/index.html', home, `<script>${script}</script>${home}`]];
  const report = await runLocal(await copyOf(t, edits), { only: ['pages'] });
  const told = new Set(failuresOf(report).map((f) => `${f.check} ${f.observed}`));
  for (const observed of [
    `request POST ${vault}mcp`,
    `request GET ${vault}status`,
    `request POST ${report.base}demo/write`,
    `request a WebSocket to ${vault.replace('http', 'ws')}live`,
  ]) {
    assert.ok(told.has(observed), `${observed} is not in ${[...told].join('\n')}`);
  }
  assert.equal(hits, 0);
});

test('a site below the root of its host is checked by the address it is served at', async (t) => {
  const served = await serve(await copyOf(t, [], 'project'));
  t.after(() => served.close());
  const { code, stdout, stderr } = await check(
    '--base-url',
    `${served.base}project`,
    '--no-external',
  );
  assert.equal(code, 0, stdout + stderr);
  assert.match(stdout, new RegExp(`Checked ${served.base}project/: 3 pages`));
});

test('a site that is down, or that answers 200 for every address, fails', async (t) => {
  const closed = await serve(fixture);
  closed.close();
  const down = await run({ base: closed.base, options: { pause: 0 }, only: ['crawl'] });
  assert.match(down.finish().text, /observed: no answer \(ECONNREFUSED\)/);
  assert.equal(down.finish().code, 1);

  const lenient = await server(t, (request, response) =>
    response.writeHead(200, { 'content-type': 'text/html' }).end('<h1>Welcome</h1>'),
  );
  const report = await run({ base: lenient, only: ['crawl'] });
  const wrong = failuresOf(report).find((f) => f.expected === 'HTTP 404 for a wrong address');
  assert.equal(wrong?.observed, 'HTTP 200');
});

test('another site that refuses is not a broken link', async (t) => {
  let busy = 0;
  const pages = {
    '/fine': [200],
    '/gone': [404],
    '/removed': [410],
    '/limited': [429],
    '/private': [401],
    '/robots-only': [403],
    '/failing': [503],
    '/account': [302, { location: '/login?next=/account' }],
    '/login': [200],
    '/moved': [301, { location: '/fine' }],
    '/lost': [301, { location: '/gone' }],
    '/headings': [200, {}, '<h2 id="user-content-setup">Setup</h2><h2 id="plain">Plain</h2>'],
  };
  const address = await server(t, (request, response) => {
    const { pathname } = new URL(request.url, 'http://localhost');
    if (pathname === '/get-only' && request.method === 'HEAD') return response.writeHead(404).end();
    if (pathname === '/get-only') return response.end('Here');
    if (pathname === '/recovers') {
      busy += 1;
      return response.writeHead(busy < 3 ? 503 : 200).end();
    }
    if (pathname === '/drops') return request.socket.destroy();
    const [status, headers = {}, body = ''] = pages[pathname];
    return response.writeHead(status, headers).end(body);
  });
  const expected = {
    fine: ['ok', 'HTTP 200'],
    moved: ['ok', 'HTTP 200'],
    login: ['ok', 'HTTP 200'],
    'get-only': ['ok', 'HTTP 200'],
    recovers: ['ok', 'HTTP 200'],
    gone: ['broken', 'HTTP 404'],
    lost: ['broken', 'HTTP 404'],
    removed: ['broken', 'HTTP 410'],
    limited: ['unverified', 'HTTP 429'],
    private: ['unverified', 'HTTP 401'],
    'robots-only': ['unverified', 'HTTP 403'],
    failing: ['unverified', 'HTTP 503'],
    account: ['unverified', 'asks for a login'],
    'headings#setup': ['ok', 'HTTP 200'],
    'headings#plain': ['ok', 'HTTP 200'],
    'headings#other': ['unverified', 'found no section #other'],
    drops: ['unverified', /^no answer \((UND_ERR_SOCKET|ECONNRESET)\)$/],
  };
  for (const [path, [state, reason]] of Object.entries(expected)) {
    const found = await judge(address + path, { pause: 0, privateHosts: true });
    assert.equal(found.state, state, `${path}: ${JSON.stringify(found)}`);
    if (reason instanceof RegExp) assert.match(found.reason, reason);
    else assert.equal(found.reason, reason, path);
  }
  const closed = await serve(fixture);
  closed.close();
  const refused = await judge(closed.base, { pause: 0, privateHosts: true });
  assert.deepEqual(refused, { state: 'broken', reason: 'no answer (ECONNREFUSED)' });
});

test('the links and the installer of a live site are read, and told apart', async (t) => {
  const asked = [];
  const other = await server(t, (request, response) => {
    asked.push(`${request.method} ${request.url}`);
    response.writeHead(request.url === '/guide' ? 404 : 429).end();
  });
  const folder = await copyOf(t, [
    ['index.html', 'https://example.test/guide', `${other}guide`],
    ['index.html', 'https://example.test/install.sh', `${other}install.sh`],
    // An example of a server the reader runs. It is not one to look for.
    ['index.html', '<table>', `<pre>curl ${other}health</pre><table>`],
  ]);
  const served = await serve(folder);
  t.after(() => served.close());
  const report = await run({
    base: served.base,
    online: true,
    options: { pause: 0, privateHosts: true },
    only: ['others'],
  });
  assert.deepEqual(
    failuresOf(report).map((f) => [f.check, f.url, f.observed]),
    [['link', `${other}guide`, 'HTTP 404']],
  );
  const from = `${served.base} (a command it prints)`;
  assert.deepEqual(report.unverified, [{ url: `${other}install.sh`, reason: 'HTTP 429', from }]);
  assert.match(report.finish().text, /^UNVERIFIED .*install\.sh$/m);
  assert.ok(!asked.some((line) => line.includes('/health')));
  assert.ok(asked.includes('HEAD /install.sh') && !asked.includes('GET /install.sh'));
});

test('the redirects of the real site cover http, www and the former address', async (t) => {
  assert.deepEqual(redirectsOf('http://127.0.0.1:8000/'), [
    ['http://127.0.0.1:8000/scenarios', 'http://127.0.0.1:8000/scenarios/'],
  ]);
  const owed = Object.fromEntries(redirectsOf(production));
  for (const from of [
    'http://exograph.ai/',
    'https://www.exograph.ai/',
    'http://www.exograph.ai/',
    'https://bigthonk.github.io/exograph/',
  ]) {
    assert.equal(owed[from], production);
    assert.equal(owed[`${from}scenarios/`], `${production}scenarios/`);
  }
  assert.equal(owed[`${production}scenarios`], `${production}scenarios/`);

  const address = await server(t, (request, response) => {
    if (request.url === '/old') return response.writeHead(301, { location: '/new' }).end();
    return response.writeHead(request.url === '/gone' ? 404 : 200).end();
  });
  const site = { report: new Report(address), options: {} };
  const pairs = [
    ['old', 'new'],
    ['stays', 'new'],
    ['gone', 'gone'],
  ];
  await checkRedirects(
    site,
    pairs.map(([from, to]) => [address + from, address + to]),
  );
  assert.deepEqual(
    failuresOf(site.report).map((f) => [f.path, f.observed]),
    [
      ['/stays', `HTTP 200 at ${address}stays`],
      ['/gone', `HTTP 404 at ${address}gone`],
    ],
  );
});

test('a known defect is told apart, and passes only when asked and unchanged', () => {
  const defects = [{ check: 'section-opened', path: '#notes', observed: 'shut', issue: 7 }];
  const reportOf = (...failure) => {
    const report = new Report('https://example.test/');
    report.fail(...failure);
    return report;
  };
  const known = ['section-opened', 'https://example.test/#notes', 'open', 'shut'];
  const strict = reportOf(...known).finish({ defects });
  assert.match(strict.text, /^KNOWN DEFECT \(issue #7\) section-opened: https:.*#notes$/m);
  assert.equal(strict.code, 1);
  assert.equal(reportOf(...known).finish({ defects, allowKnown: true }).code, 0);

  for (const [index, other] of [
    'section-clicked',
    'https://example.test/#other',
    null,
    'gone',
  ].entries()) {
    if (other === null) continue;
    const changed = known.with(index, other);
    const { code, text } = reportOf(...changed).finish({ defects, allowKnown: true });
    assert.equal(code, 1, text);
    assert.match(text, /^FAIL /m);
  }
});

test('no link or redirect reaches a server on the reader’s own machine or network', async (t) => {
  let hits = 0;
  const vault = await server(t, (request, response) => {
    hits += 1;
    response.end();
  });
  const found = await judge(vault, { pause: 0 });
  assert.equal(found.state, 'unverified');
  assert.match(found.reason, /^not read/);
  const site = await server(t, (request, response) =>
    response.writeHead(302, { location: request.url === '/loop' ? '/loop' : vault }).end(),
  );
  assert.deepEqual(await look(site, { pause: 0 }), {
    problem: `no answer (it redirects to ${vault})`,
  });
  assert.deepEqual(await look(`${site}loop`, { pause: 0 }), {
    problem: 'no answer (it redirects without end)',
  });
  assert.equal(hits, 0);
  for (const url of [
    'http://localhost:8080/',
    'http://localhost./',
    'http://vault.localhost/',
    'http://10.0.0.7/',
    'http://[::1]/',
    'http://server/',
    'http://server.local/',
    // The parser writes these in the usual way.
    'http://2130706433/',
    'http://0x7f.1/',
  ]) {
    assert.equal(isPrivate(url), true, url);
  }
  assert.equal(isPrivate('https://github.com/'), false);
});

test('a redirect of the site to another host is told, and goes nowhere', async (t) => {
  let hits = 0;
  const other = await server(t, (request, response) => {
    hits += 1;
    response.end();
  });
  // The same machine by another name.
  const elsewhere = other.replace('127.0.0.1', 'localhost');
  const site = await server(t, (request, response) => {
    if (request.url === '/away') return response.writeHead(302, { location: elsewhere }).end();
    response.writeHead(200, { 'content-type': 'text/html' }).end('<img src="/away" alt="">');
  });
  const report = await run({ base: site, options: { pause: 0 }, only: ['crawl'] });
  const told = failuresOf(report).filter((f) => f.check === 'request');
  assert.deepEqual([...new Set(told.map((f) => f.observed))], [`a redirect to ${elsewhere}`]);
  assert.equal(hits, 0);
});

test('a checkout reached through a link is checked all the same', async (t) => {
  const folder = await mkdtemp(join(tmpdir(), 'public-site-'));
  t.after(() => rm(folder, { recursive: true, force: true }));
  await symlink(fileURLToPath(new URL('.', import.meta.url)), join(folder, 'link'));
  const { code, stderr } = await start(join(folder, 'link', 'check'), []);
  assert.equal(code, 2);
  assert.match(stderr, /^Usage:/);
});

test('what stays out of the public site is not served', () => {
  for (const path of ['README.md', 'demo/README.md', 'demo/demo.test.mjs', 'layout-tests/a.html']) {
    assert.equal(published(path), false, path);
  }
  for (const path of ['index.html', 'agents/guide.md', 'demo/demo.js']) {
    assert.equal(published(path), true, path);
  }
});

test('a command that cannot run says so and exits with 2', async () => {
  for (const args of [
    [],
    ['--local', '--base-url', production],
    ['--base-url', production, 'extra'],
    ['--base-url', 'exograph.ai'],
    ['--base-url', 'http://exograph.ai/'],
    ['--base-url', `${production}?a=b`],
    ['--local', fileURLToPath(new URL('fixtures/none', import.meta.url))],
    ['--unknown'],
  ]) {
    const { code, stdout, stderr } = await check(...args);
    assert.equal(code, 2, args.join(' '));
    assert.equal(stdout, '');
    assert.notEqual(stderr, '');
  }
  assert.equal(baseOf('https://exograph.ai'), production);
  assert.equal(baseOf('https://example.test/project'), 'https://example.test/project/');
});
