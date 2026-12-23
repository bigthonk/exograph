// The Atlas benchmark (issue 423): will a year of memory make the app unusable?
//
// It writes synthetic roots of 1,000 and 10,000 notes (100,000 when asked), starts the
// real `exograph ui` on each, and drives the production build of the Atlas in a real
// browser: opening it cold and warm, opening a link to a note, switching scope again
// and again, one new write, and persistent pages reloading while an assistant writes.
// It then runs the read-only rendering profile and the progressive prototype
// (progressive/) on the same root. Nothing is mocked. README.md says what each number
// means; write-report.mjs turns the results into RESULTS.md.
//
//   npm run build
//   cargo build --manifest-path ../rattle/rust/Cargo.toml --locked --release -p exograph --features ui
//   node src/atlas/perf/bench.mjs --binary <path to that exograph> [--with-100k]
//
//   --sizes 1000,10000   notes in each root (default); --with-100k adds 100000
//   --samples 5          cold samples of each timing (a new server and a new browser profile)
//   --warm 10            warm samples (the same server and profile)
//   --clients 3          persistent pages in the concurrent phase
//   --write-every 400    milliseconds between the assistant's writes in that phase
//   --only open,link     run only these scenarios
//   --out <file>         where the results go (default target/atlas-perf/results.json)
//   --headed             show the browser
//
// Nothing here is part of the build or the tests.

import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { cpus, freemem, loadavg, totalmem, release, platform, arch } from 'node:os';
import { dirname, join, resolve } from 'node:path';

import { chromium } from '@playwright/test';
import { format } from 'prettier';

import {
  REPO,
  binaryFrom,
  buildPrototype,
  loadModules,
  run,
  seedRoot,
  servePrototype,
  startAgent,
  startUi,
} from './harness.mjs';

const argv = process.argv.slice(2);
const flag = (name) => argv.includes(name);
const option = (name, fallback) => {
  const at = argv.indexOf(name);
  return at >= 0 && argv[at + 1] !== undefined ? argv[at + 1] : fallback;
};
// In this order: the scenarios that write come last, because for some seconds after a
// write the server answers more slowly (the write scenario measures for how long).
const SCENARIOS = [
  'open',
  'link',
  'switch',
  'frames',
  'profile',
  'prototype',
  'write',
  'concurrent',
];
const only = option('--only', null)?.split(',') ?? SCENARIOS;
for (const name of only) {
  if (!SCENARIOS.includes(name)) throw new Error(`no scenario ${name}: ${SCENARIOS.join(', ')}`);
}
const sizes = option('--sizes', '1000,10000').split(',').map(Number);
if (flag('--with-100k') && !sizes.includes(100_000)) sizes.push(100_000);
const SAMPLES = Number(option('--samples', '5'));
const WARM = Number(option('--warm', '10'));
const CLIENTS = Number(option('--clients', '3'));
const WRITE_EVERY = Number(option('--write-every', '400'));
const out = resolve(option('--out', join(REPO, 'target', 'atlas-perf', 'results.json')));
const binary = binaryFrom(option('--binary', null));
/** How long a page may take to show what a step waits for. */
const WAIT = 600_000;

const modules = await loadModules();
const plan = await modules.load('/src/atlas/perf/seed-plan.ts');
const { summarize } = await modules.load('/src/atlas/perf/stats.ts');
const placement = await modules.load('/src/atlas/perf/placement.ts');
const { displacement } = await modules.load('/src/atlas/perf/displacement.ts');
const { MEMORY_CAP } = await modules.load('/src/atlas/data.ts');
const { BIG_VAULT: BIG, OTHER_VAULT: OTHER, PERSON, AGENT } = plan;

const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const log = (text) => console.error(`[bench] ${text}`);

// ---- in the page ----

/**
 * Runs in every page before its scripts: when the things the benchmark waits for first
 * appear and are painted, every change of the count of notes held, and the time of
 * each input. It only reads.
 */
function probe() {
  const bench = { marks: {}, held: [], states: [], inputs: [] };
  window.__bench = bench;
  performance.setResourceTimingBufferSize(100_000);
  const WATCH = {
    // The page's own frame around the map.
    shell: '#atlas-side-panel, [data-progressive-held]',
    // The readable vaults, named as text.
    text: '[role="treeitem"], [data-row="vault"]',
    // The selected note's panel.
    panel: 'aside[aria-labelledby="atlas-note-title"]',
  };
  const afterPaint = (then) => {
    requestAnimationFrame(() => {
      setTimeout(() => {
        then(performance.now());
      }, 0);
    });
  };
  let lastHeld = null;
  let lastState = null;
  const look = () => {
    const now = performance.now();
    for (const [name, selector] of Object.entries(WATCH)) {
      if (bench.marks[name] || !document.querySelector(selector)) continue;
      const mark = { seen: now, painted: null };
      bench.marks[name] = mark;
      afterPaint((at) => {
        mark.painted = at;
      });
    }
    const root = document.querySelector('[data-atlas-held], [data-progressive-held]');
    if (!root) return;
    const held = Number(
      root.getAttribute('data-atlas-held') ?? root.getAttribute('data-progressive-held'),
    );
    if (held !== lastHeld) {
      lastHeld = held;
      bench.held.push({ at: now, held });
    }
    const state = root.getAttribute('data-progressive-state');
    if (state !== null && state !== lastState) {
      lastState = state;
      bench.states.push({ at: now, state });
    }
  };
  new MutationObserver(look).observe(document, {
    subtree: true,
    childList: true,
    attributes: true,
    attributeFilter: ['data-atlas-held', 'data-progressive-held', 'data-progressive-state'],
  });
  for (const type of ['click', 'focusin']) {
    window.addEventListener(
      type,
      (event) => {
        bench.inputs.push(event.timeStamp);
      },
      true,
    );
  }
}

/** What a page load came to, in milliseconds from the navigation. */
function gather(page) {
  return page.evaluate(() => {
    const bench = window.__bench;
    const perf = window.__exographAtlasPerf;
    // The first frame of the map that finished at or after `at`.
    const frame = (at) =>
      at === null || at === undefined || !perf ? null : (perf.ends.find((e) => e >= at) ?? null);
    const graph = performance
      .getEntriesByType('resource')
      .filter((e) => e.name.includes('/api/graph'));
    const firstHeld = bench.held.find((h) => h.held > 0);
    const lastHeld = bench.held[bench.held.length - 1];
    // The answers the note's panel waited for: those that had arrived when it showed.
    const panelSeen = bench.marks.panel?.seen ?? null;
    const waited = panelSeen === null ? [] : graph.filter((e) => e.responseEnd <= panelSeen);
    // The prototype's listing ended: whole, or kept as far as it got, or refused.
    const ended = ['ready', 'stale', 'error'];
    const ready = [...bench.states].reverse().find((s) => ended.includes(s.state));
    const root = document.querySelector('[data-progressive-held]');
    return {
      shell: bench.marks.shell?.painted ?? null,
      text: bench.marks.text?.painted ?? null,
      fit: frame(bench.marks.text?.seen),
      panel: bench.marks.panel?.painted ?? null,
      panelDrawn: frame(bench.marks.panel?.seen),
      panelTitle: document.querySelector('#atlas-note-title')?.textContent ?? null,
      firstNotes: firstHeld ? frame(firstHeld.at) : null,
      allNotes: lastHeld && lastHeld.held > 0 ? frame(lastHeld.at) : null,
      ready: ready ? frame(ready.at) : null,
      held: lastHeld?.held ?? 0,
      requests: graph.length,
      bytes: graph.reduce((sum, e) => sum + e.transferSize, 0),
      // From each request leaving to its answer having arrived, summed: the server's part.
      answerMs: graph.reduce((sum, e) => sum + (e.responseEnd - e.requestStart), 0),
      requestsBeforePanel: panelSeen === null ? null : waited.length,
      answerMsBeforePanel:
        panelSeen === null
          ? null
          : waited.reduce((sum, e) => sum + (e.responseEnd - e.requestStart), 0),
      lastResponse: graph.length ? Math.max(...graph.map((e) => e.responseEnd)) : null,
      heap: performance.memory?.usedJSHeapSize ?? null,
      restarts: root ? Number(root.getAttribute('data-progressive-restarts')) : null,
      state: root ? root.getAttribute('data-progressive-state') : null,
    };
  });
}

/** What the production page says about notes it does not draw. */
function truncation(page) {
  return page.evaluate(() => {
    const panel = document.querySelector('#atlas-side-panel');
    const rows = [...document.querySelectorAll('[role="treeitem"]')];
    return {
      held: Number(document.querySelector('[data-atlas-held]')?.getAttribute('data-atlas-held')),
      summary:
        [...(panel?.querySelectorAll('span') ?? [])]
          .map((e) => e.textContent ?? '')
          .find((t) => /notes (loaded|shown)$/.test(t)) ?? null,
      notices: [...(panel?.querySelectorAll('[role="status"] p') ?? [])].map(
        (p) => p.textContent ?? '',
      ),
      vaults: rows
        .filter((row) => row.getAttribute('aria-level') === '1')
        .map((row) => row.getAttribute('aria-label') ?? ''),
      foldersNotLoaded: rows.filter((row) =>
        (row.getAttribute('aria-label') ?? '').includes(', not loaded, '),
      ).length,
      // The alert's words, element by element: its message and its code are neighbours.
      error: (() => {
        const alert = document.querySelector('[role="alert"]');
        if (!alert) return null;
        const words = [];
        const walker = document.createTreeWalker(alert, NodeFilter.SHOW_TEXT);
        while (walker.nextNode()) words.push(walker.currentNode.textContent.trim());
        return words.filter(Boolean).join(' ');
      })(),
    };
  });
}

// ---- pages ----

/** Counts the page's graph requests in flight, to know when it has stopped asking. */
function trackGraph(page) {
  const net = { inflight: 0, last: Date.now(), statuses: {} };
  const ours = (request) => request.url().includes('/api/graph');
  page.on('request', (request) => {
    if (ours(request)) net.inflight += 1;
  });
  const done = (request) => {
    if (!ours(request)) return;
    net.inflight -= 1;
    net.last = Date.now();
  };
  page.on('requestfinished', done);
  page.on('requestfailed', done);
  page.on('response', (response) => {
    if (!response.url().includes('/api/graph')) return;
    const status = String(response.status());
    net.statuses[status] = (net.statuses[status] ?? 0) + 1;
  });
  return net;
}

/** Waits until the page has had no graph request in flight for `ms`. */
async function quiet(page, net, ms = 400) {
  const from = Date.now();
  for (;;) {
    if (net.inflight === 0 && Date.now() - Math.max(net.last, from) >= ms) return;
    if (Date.now() - from > WAIT) throw new Error('the page kept asking for the graph');
    await page.waitForTimeout(50);
  }
}

async function openPage(browser) {
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 },
    deviceScaleFactor: 1,
  });
  await context.addInitScript(probe);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (error) => errors.push(String(error)));
  return { context, page, net: trackGraph(page), errors };
}

/** Loads `url` (or reloads the page) and waits until `mark` is painted and the page is quiet. */
async function load(tab, url, mark = 'text') {
  if (url === null) await tab.page.reload({ waitUntil: 'commit' });
  else await tab.page.goto(url, { waitUntil: 'commit' });
  await tab.page.waitForFunction(
    (name) => typeof window.__bench?.marks[name]?.painted === 'number',
    mark,
    { timeout: WAIT },
  );
  await quiet(tab.page, tab.net);
  // The frame after the last answer.
  await tab.page.waitForTimeout(150);
  return gather(tab.page);
}

const pick = (samples, key) =>
  summarize(samples.map((s) => s[key]).filter((v) => typeof v === 'number'));
/** From one moment of a load to a later one, sample by sample. */
const span = (samples, from, to) =>
  summarize(
    samples
      .filter((s) => typeof s[from] === 'number' && typeof s[to] === 'number')
      .map((s) => s[to] - s[from]),
  );

// ---- scenarios ----

/** A new server and a new browser profile for each cold sample; then the same ones, reloaded. */
async function coldAndWarm(env, path, mark, keep) {
  const cold = [];
  for (let i = 0; i < SAMPLES; i++) {
    await env.restart();
    const tab = await openPage(env.browser);
    cold.push({ ...(await load(tab, env.ui.link(path), mark)), serverStart: env.ui.startMs });
    await tab.context.close();
  }
  const tab = await openPage(env.browser);
  await load(tab, env.ui.link(path), mark);
  const warm = [];
  for (let i = 0; i < WARM; i++) warm.push(await load(tab, null, mark));
  if (keep) return { cold, warm, tab };
  await tab.context.close();
  return { cold, warm };
}

async function scenarioOpen(env) {
  const { cold, warm } = await coldAndWarm(env, '/atlas?perf=1', 'text');
  const report = (samples) => ({
    shell: pick(samples, 'shell'),
    text: pick(samples, 'text'),
    fit: pick(samples, 'fit'),
  });
  return { cold: report(cold), warm: report(warm) };
}

async function scenarioLink(env) {
  const big = env.size.bigVault;
  const first = plan.firstNoteOf(BIG, big.notes, 'decisions');
  const path = `/atlas?perf=1&vault=${encodeURIComponent(BIG)}&folder=decisions&note=${encodeURIComponent(first)}`;
  const { cold, warm, tab } = await coldAndWarm(env, path, 'panel', true);
  // The note's panel shows only once its whole vault is listed: that is what is timed.
  const title = plan.titleOfPath(BIG, first);
  for (const sample of [...cold, ...warm]) {
    if (sample.panelTitle !== title) {
      throw new Error(`the page showed ${String(sample.panelTitle)}, not ${title}`);
    }
  }
  const report = (samples) => ({
    text: pick(samples, 'text'),
    panel: pick(samples, 'panel'),
    drawn: pick(samples, 'panelDrawn'),
    // From the vaults being named as text to the frame that first drew the vault's notes.
    drawnAfterText: span(samples, 'text', 'panelDrawn'),
    // With the note framed, the map also lists the other vaults in view.
    settled: pick(samples, 'allNotes'),
    // What the panel waited for, and everything the load asked for until it settled.
    answersBeforePanel: pick(samples, 'answerMsBeforePanel'),
    requestsBeforePanel: pick(samples, 'requestsBeforePanel'),
    answers: pick(samples, 'answerMs'),
    requests: pick(samples, 'requests'),
    bytes: pick(samples, 'bytes'),
  });
  const result = {
    note: first,
    held: warm[warm.length - 1]?.held ?? 0,
    cold: report(cold),
    warm: report(warm),
    heapMb: summarize(warm.map((s) => s.heap / 2 ** 20).filter(Number.isFinite)),
    truncation: await truncation(tab.page),
  };
  // A note the cap keeps out of memory: the last folder's first note.
  if (big.notes > MEMORY_CAP) {
    const beyond = plan.firstNoteOf(BIG, big.notes, 'services');
    const other = await openPage(env.browser);
    await other.page.goto(
      env.ui.link(
        `/atlas?perf=1&vault=${encodeURIComponent(BIG)}&folder=services&note=${encodeURIComponent(beyond)}`,
      ),
      { waitUntil: 'commit' },
    );
    await other.page.waitForFunction(() => (window.__bench?.held.length ?? 0) > 0, null, {
      timeout: WAIT,
    });
    await quiet(other.page, other.net, 1500);
    const got = await gather(other.page);
    result.beyondCap = {
      note: beyond,
      shown: got.panel !== null,
      held: got.held,
      settled: got.allNotes,
      truncation: await truncation(other.page),
    };
    await other.context.close();
  }
  env.linkTab = tab;
  return result;
}

/**
 * Focuses a vault's row in the tree and times the map settling on it: from the input to
 * the end of the first frame that drew what the switch handed to the map (the engine
 * counts the updates each frame has drawn), and that came after the last answer and the
 * last change of the notes held.
 */
async function focusVault(tab, vault) {
  const row = tab.page.locator(`[role="treeitem"][aria-level="1"][aria-label^="${vault}, "]`);
  const before = await tab.page.evaluate(() => ({
    inputs: window.__bench.inputs.length,
    graph: performance.getEntriesByType('resource').length,
    updates: window.__exographAtlasPerf.updates.length,
  }));
  await row.focus();
  await quiet(tab.page, tab.net, 350);
  await tab.page.waitForTimeout(100);
  return tab.page.evaluate(
    ([from, id]) => {
      const bench = window.__bench;
      const perf = window.__exographAtlasPerf;
      const start = bench.inputs[from.inputs];
      if (start === undefined) return null;
      const graph = performance
        .getEntriesByType('resource')
        .slice(from.graph)
        .filter((e) => e.name.includes('/api/graph'));
      const held = bench.held.filter((h) => h.at >= start);
      // The last thing the switch brought: an answer, or a change of the notes held.
      const last = Math.max(start, ...graph.map((e) => e.responseEnd), ...held.map((h) => h.at));
      // The first frame that drew an update made after the input, at or after `last`.
      let end = null;
      for (let i = 0; i < perf.ends.length; i++) {
        if (perf.drawn[i] > from.updates && perf.ends[i] >= last) {
          end = perf.ends[i];
          break;
        }
      }
      // What the tree says of the vault now: its row's name holds its counts.
      const label =
        [...document.querySelectorAll('[role="treeitem"][aria-level="1"]')]
          .map((item) => item.getAttribute('aria-label') ?? '')
          .find((name) => name.startsWith(`${id}, `)) ?? null;
      return {
        ms: end === null ? null : end - start,
        // Whether the page handed the map anything new at all.
        updates: perf.updates.length - from.updates,
        requests: graph.length,
        heldByPage: bench.held[bench.held.length - 1]?.held ?? 0,
        focused: new URL(location.href).searchParams.get('vault'),
        row: label,
      };
    },
    [before, vault],
  );
}

async function scenarioSwitch(env) {
  const tab = await openPage(env.browser);
  await load(tab, env.ui.link('/atlas?perf=1'), 'text');
  const first = [];
  const repeat = [];
  const rounds = WARM + 1;
  let last = null;
  for (let round = 0; round < rounds; round++) {
    for (const vault of [BIG, OTHER]) {
      const step = await focusVault(tab, vault);
      if (!step || step.ms === null) {
        throw new Error(
          `focusing ${vault} drew no frame of its own (${String(step?.updates ?? 0)} updates)`,
        );
      }
      if (step.focused !== vault) {
        throw new Error(`focusing ${vault} left the page on ${String(step.focused)}`);
      }
      (round === 0 ? first : repeat).push({ vault, ...step });
      last = step;
    }
  }
  const result = {
    rounds,
    first: first.map((s) => ({
      vault: s.vault,
      ms: s.ms,
      requests: s.requests,
      heldByPage: s.heldByPage,
      row: s.row,
    })),
    repeat: {
      ms: summarize(repeat.map((s) => s.ms)),
      requests: summarize(repeat.map((s) => s.requests)),
    },
    // What the tree says of each vault at the end: a vault the cap left no room for
    // has no notes drawn, and a switch to it shows its island only.
    rows: Object.fromEntries(repeat.slice(-2).map((s) => [s.vault, s.row])),
    heldAfter: last?.heldByPage ?? 0,
    truncation: await truncation(tab.page),
  };
  await tab.context.close();
  return result;
}

function stats(values) {
  return summarize(values.map((v) => Math.round(v * 100) / 100));
}

/** Frame times while the camera moves, at each level of detail (design spec 8.1, 12). */
async function scenarioFrames(env) {
  const tab = env.linkTab;
  if (!tab) throw new Error('frames needs the page of the link scenario');
  const page = tab.page;
  const canvas = page.getByTestId('atlas-canvas');
  const box = await canvas.boundingBox();
  if (!box) throw new Error('no canvas');
  const centre = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  const wheel = async (times, deltaY) => {
    await page.mouse.move(centre.x, centre.y);
    for (let i = 0; i < times; i++) {
      await page.mouse.wheel(0, deltaY);
      await page.waitForTimeout(16);
    }
  };
  const drag = async (dx, dy, steps = 60) => {
    await page.mouse.move(centre.x, centre.y);
    await page.mouse.down();
    for (let i = 1; i <= steps; i++) {
      await page.mouse.move(centre.x + (dx * i) / steps, centre.y + (dy * i) / steps);
      await page.waitForTimeout(16);
    }
    await page.mouse.up();
  };
  const zoomNow = () =>
    page.evaluate(() => {
      const text = [...document.querySelectorAll('span')].find((s) =>
        /^\d+%$/.test(s.textContent ?? ''),
      );
      return text ? Number.parseInt(text.textContent ?? '0', 10) / 100 : 0;
    });
  // Fit, then zoom in with the toolbar until the readout reaches `target`.
  const zoomTo = async (target) => {
    await page.getByRole('button', { name: 'Fit the atlas' }).click();
    await page.waitForTimeout(500);
    for (let i = 0; i < 40; i++) {
      if ((await zoomNow()) >= target) break;
      await page.getByRole('button', { name: 'Zoom in' }).click();
      await page.waitForTimeout(380);
    }
    await quiet(page, tab.net, 600);
    await page.waitForTimeout(600);
    return zoomNow();
  };
  const measure = async (label, zoom, drive) => {
    await page.evaluate(() => {
      const perf = window.__exographAtlasPerf;
      perf.frames.length = 0;
      perf.crisp.length = 0;
      perf.ends.length = 0;
      perf.drawn.length = 0;
      // The browser's own frames while the camera moves: the time between two of them
      // holds everything a frame costs, painting and compositing included.
      const gaps = [];
      window.__benchGaps = gaps;
      window.__benchGapsOn = true;
      let last = performance.now();
      const tick = (now) => {
        gaps.push(now - last);
        last = now;
        if (window.__benchGapsOn) requestAnimationFrame(tick);
      };
      requestAnimationFrame(tick);
    });
    await drive();
    const got = await page.evaluate(() => {
      window.__benchGapsOn = false;
      return {
        frames: window.__exographAtlasPerf.frames,
        crisp: window.__exographAtlasPerf.crisp,
        gaps: window.__benchGaps.slice(1),
      };
    });
    await page.waitForTimeout(300);
    return {
      label,
      zoom,
      held: (await truncation(page)).held,
      all: stats(got.frames),
      crisp: stats(got.crisp),
      interval: stats(got.gaps),
    };
  };
  const levels = [];
  for (const [target, label] of [
    [0, 'fit view, below 0.35: islands'],
    [0.5, '0.35 to 0.70: discs'],
    [0.9, '0.70 to 1.20: titles and edges'],
    [1.5, 'above 1.20: glyphs'],
  ]) {
    const zoom = await zoomTo(target);
    levels.push(
      await measure(label, zoom, async () => {
        await drag(400, 200, 90);
        await drag(-400, -200, 90);
        await wheel(10, -30);
        await wheel(10, 30);
      }),
    );
  }
  return { budgetMs: 16.7, levels };
}

/** The whole listing of a vault as the page asks for it, up to the cap, from this process. */
async function listVault(ui, vault) {
  for (let attempt = 0; ; attempt++) {
    const from = performance.now();
    const overview = await ui.graph();
    const pages = [];
    const times = [];
    let cursor;
    let held = 0;
    let expired = false;
    for (;;) {
      const page = await ui.graph(cursor === undefined ? { vault } : { vault, cursor });
      if (page.status === 410) {
        expired = true;
        break;
      }
      if (page.status !== 200) throw new Error(`GET /api/graph answered ${page.status}`);
      pages.push(page.body);
      times.push(page.ms);
      const listed = page.body.vaults.find((v) => v.id === vault);
      for (const folder of listed?.folders ?? []) held += folder.notes.length;
      if (!page.body.more || page.body.cursor === undefined || held >= MEMORY_CAP) break;
      cursor = page.body.cursor;
    }
    if (expired && attempt < 5) continue;
    if (expired) throw new Error(`the listing of ${vault} kept expiring`);
    return {
      overview: {
        vaults: overview.body.vaults.map((v) => ({ id: v.id, notes: v.notes })),
        reefs: overview.body.reefs.map((r) => r.repo),
      },
      overviewMs: overview.ms,
      pages,
      pageMs: times,
      ms: performance.now() - from,
    };
  }
}

/**
 * How far the notes drawn before a write are from where they were, once the write is
 * drawn. Computed here from the two listings with each page's own layout code: the
 * production layout after the reload that shows the write, and the prototype's after a
 * reload (a page that starts with no memory of its seats). The prototype's open page is
 * measured in the page itself (`openPrototype`).
 */
function compareLayouts(before, after) {
  const listing = (listed) => placement.mergePages(BIG, listed.pages);
  return {
    production: displacement(
      placement.productionPlaces(before.overview, listing(before)),
      placement.productionPlaces(after.overview, listing(after)),
    ),
    prototypeReloaded: displacement(
      placement.stablePlaces(before.overview, listing(before)),
      placement.stablePlaces(after.overview, listing(after)),
    ),
  };
}

/** Where the open prototype page has drawn each note, as its own scene says. */
async function placesOf(page) {
  const places = await page.evaluate(() => window.__exographProgressive?.places() ?? null);
  if (!places) throw new Error('the prototype page gave no places');
  return new Map(places.map(([key, x, y, r]) => [key, { x, y, r }]));
}

/**
 * After a write the server answers more slowly until its index has caught up. Asks for
 * one page again and again and says how long it took to answer as fast as before.
 */
async function recovery(ui, steadyPageMs) {
  const from = performance.now();
  const slow = [];
  let first = null;
  let quick = 0;
  let recoveredAfterMs = null;
  while (performance.now() - from < 60_000) {
    const asked = performance.now() - from;
    const page = await ui.graph({ vault: BIG });
    first ??= page.ms;
    if (page.ms <= steadyPageMs * 1.5) {
      quick += 1;
      // Twice in a row: one quick answer may be luck.
      if (quick === 1) recoveredAfterMs = asked;
      if (quick === 2) break;
    } else {
      quick = 0;
      recoveredAfterMs = null;
      slow.push(page.ms);
    }
    await sleep(100);
  }
  return {
    firstPageMs: first === null ? null : Math.round(first * 100) / 100,
    slowPageMs: stats(slow),
    recoveredAfterMs: quick < 2 || recoveredAfterMs === null ? null : Math.round(recoveredAfterMs),
  };
}

async function scenarioWrite(env) {
  // A page open on a note of the vault before anything is written.
  const first = plan.firstNoteOf(BIG, env.size.bigVault.notes, 'decisions');
  const tab = await openPage(env.browser);
  await load(
    tab,
    env.ui.link(
      `/atlas?perf=1&vault=${encodeURIComponent(BIG)}&folder=decisions&note=${encodeURIComponent(first)}`,
    ),
    'panel',
  );
  const steady = [];
  for (let i = 0; i < SAMPLES; i++) steady.push(await listVault(env.ui, BIG));
  const before = steady[steady.length - 1];
  const steadyPage = stats(steady.flatMap((s) => s.pageMs));
  const shownBefore = await truncation(tab.page);
  const row = (shown) => shown.vaults.find((v) => v.startsWith(`${BIG}, `)) ?? null;
  const agent = await startAgent(binary, env.seeded.root, AGENT, PERSON);
  try {
    // A note that sorts first in its folder, the vault's first: every later note's rank moves.
    const firstWrite = await agent.call('note_append', plan.newNoteArgs(BIG, 1));
    const wrote = Date.now();
    const recovered = await recovery(env.ui, steadyPage.p50);
    const afterFirst = await listVault(env.ui, BIG);
    const total = afterFirst.overview.vaults.find((v) => v.id === BIG)?.notes;
    if (total !== env.size.bigVault.notes + 1) {
      throw new Error(`after one write ${BIG} has ${total} notes`);
    }
    // The page that was open all along: does it show the write without being asked?
    await tab.page.waitForTimeout(Math.max(0, 3000 - (Date.now() - wrote)));
    const shownAfter = await truncation(tab.page);
    const lookedAfterMs = Date.now() - wrote;
    const reload = await load(tab, null, 'panel');
    const shownReloaded = await truncation(tab.page);
    // A note that sorts last in the vault's last folder.
    const lastWrite = await agent.call(
      'note_append',
      plan.newNoteArgs(BIG, 1, { tag: 'zz', folder: 'services' }),
    );
    const afterLast = await listVault(env.ui, BIG);
    const pageByPage = (layout) =>
      placement.arrival(before.overview, BIG, before.pages, layout, MEMORY_CAP);
    const result = {
      writeMs: stats([firstWrite.ms, lastWrite.ms]),
      listing: {
        pages: before.pages.length,
        steadyMs: stats(steady.map((s) => s.ms)),
        pageMs: steadyPage,
        overviewMs: stats(steady.map((s) => s.overviewMs)),
        // After the write: the first page asked for, the pages slower than half as
        // long again as before, and when the answers were as quick as before again.
        afterWrite: recovered,
      },
      openPage: {
        vaultBefore: row(shownBefore),
        vaultLater: row(shownAfter),
        // How long after the write the open page was read.
        laterMs: lookedAfterMs,
        vaultAfterReload: row(shownReloaded),
        shownWithoutReload: row(shownAfter) !== row(shownBefore),
        reloadPanelMs: reload.panel,
      },
      moved: {
        sortsFirst: compareLayouts(before, afterFirst),
        sortsLast: compareLayouts(afterFirst, afterLast),
      },
      pageByPage: {
        production: pageByPage(placement.productionPlaces),
        prototype: pageByPage(placement.stablePlaces),
      },
      prototype: null,
    };
    // The prototype, open on the same vault and looking for changes every two seconds.
    if (env.proto) {
      const page = await openPage(env.browser);
      await page.page.goto(
        `${env.proto.origin}/?perf=1&poll=2&vault=${encodeURIComponent(BIG)}#token=${env.ui.token}`,
        { waitUntil: 'commit' },
      );
      await page.page.waitForFunction(
        () => window.__bench?.states.some((s) => s.state === 'ready'),
        null,
        { timeout: WAIT },
      );
      await quiet(page.page, page.net);
      // Like the first write: a note that sorts first in its folder, the vault's first.
      const args = plan.newNoteArgs(BIG, 2);
      const placedBefore = await placesOf(page.page);
      await agent.call('note_append', args);
      const from = Date.now();
      await page.page.waitForFunction(
        ([vault, note]) => window.__exographProgressive?.has(vault, note) === true,
        [BIG, args.note],
        { timeout: WAIT, polling: 'raf' },
      );
      const shownAfterMs = Date.now() - from;
      // The listing behind the notes shown may still be replacing them.
      await page.page.waitForFunction(
        () => window.__bench?.states[window.__bench.states.length - 1]?.state === 'ready',
        null,
        { timeout: WAIT },
      );
      await quiet(page.page, page.net);
      result.prototype = {
        pollSeconds: 2,
        shownAfterMs,
        // Read from the open page: where its notes were before the write and are now.
        moved: displacement(placedBefore, await placesOf(page.page)),
      };
      await page.context.close();
      await recovery(env.ui, steadyPage.p50);
    }
    return result;
  } finally {
    await agent.stop();
    await tab.context.close();
  }
}

/** An assistant that keeps writing to a vault until stopped. */
function startWriter(agent, vault, everyMs) {
  let stopped = false;
  const times = [];
  let writes = 0;
  const refused = [];
  const loop = (async () => {
    while (!stopped) {
      const from = performance.now();
      try {
        const done = await agent.call(
          'note_append',
          plan.newNoteArgs(vault, writes, { tag: 'stream' }),
        );
        times.push(done.ms);
      } catch (error) {
        refused.push(String(error?.message ?? error).slice(0, 200));
      }
      writes += 1;
      const wait = everyMs - (performance.now() - from);
      if (wait > 0) await sleep(wait);
    }
  })();
  return {
    async stop() {
      stopped = true;
      await loop;
      return {
        writes,
        refused: refused.length,
        refusals: [...new Set(refused)].slice(0, 3),
        ms: stats(times),
      };
    },
  };
}

/**
 * How a production page's load of a note's link ended. A page whose listing was refused
 * draws the notes it had and says so; the note's panel can still show, so the refusal is
 * looked for first.
 */
async function outcomeOf(tab, got, title) {
  const shown = await truncation(tab.page);
  // The page drew what it had and said the listing was refused.
  if (shown.error) {
    return {
      outcome: 'failed',
      detail: `${shown.held} notes held; ${shown.error.replace(/\s+/g, ' ').trim().slice(0, 160)}`,
    };
  }
  if (got.panelTitle !== title) {
    return { outcome: 'incomplete', detail: `${shown.held} notes held, the note not shown` };
  }
  const restarted = shown.notices.some((text) => text.includes('listed again from the start'));
  return { outcome: restarted ? 'restarted' : 'complete' };
}

async function scenarioConcurrent(env) {
  const big = env.size.bigVault;
  const first = plan.firstNoteOf(BIG, big.notes, 'decisions');
  const path = `/atlas?perf=1&vault=${encodeURIComponent(BIG)}&folder=decisions&note=${encodeURIComponent(first)}`;
  const tabs = [];
  for (let i = 0; i < CLIENTS; i++) {
    const tab = await openPage(env.browser);
    await load(tab, env.ui.link(path), 'panel');
    tabs.push(tab);
  }
  const title = plan.titleOfPath(BIG, first);
  // Each persistent page reloads `SAMPLES` times; all of them at once.
  const phase = async () => {
    const loads = [];
    await Promise.all(
      tabs.map(async (tab) => {
        for (let i = 0; i < SAMPLES; i++) {
          await tab.page.reload({ waitUntil: 'commit' });
          await tab.page.waitForFunction(() => (window.__bench?.held.length ?? 0) > 0, null, {
            timeout: WAIT,
          });
          await quiet(tab.page, tab.net, 1200);
          const got = await gather(tab.page);
          loads.push({ ...got, ...(await outcomeOf(tab, got, title)) });
        }
      }),
    );
    const outcomes = {};
    for (const one of loads) outcomes[one.outcome] = (outcomes[one.outcome] ?? 0) + 1;
    return {
      loads: loads.length,
      outcomes,
      panel: pick(
        loads.filter((l) => l.outcome === 'complete' || l.outcome === 'restarted'),
        'panel',
      ),
      settled: pick(loads, 'allNotes'),
      requests: pick(loads, 'requests'),
      details: [...new Set(loads.map((l) => l.detail).filter(Boolean))].slice(0, 3),
    };
  };
  const readersOnly = await phase();
  const agent = await startAgent(binary, env.seeded.root, AGENT, PERSON);
  let withWriter;
  let writer;
  let prototype = null;
  try {
    const stream = startWriter(agent, 'person/ada', WRITE_EVERY);
    try {
      withWriter = await phase();
      // The prototype on the same root, under the same writes.
      if (env.proto) {
        const tab = await openPage(env.browser);
        const loads = [];
        const url = `${env.proto.origin}/?perf=1&poll=0&vault=${encodeURIComponent(BIG)}#token=${env.ui.token}`;
        for (let i = 0; i < SAMPLES; i++) {
          if (i === 0) await tab.page.goto(url, { waitUntil: 'commit' });
          else await tab.page.reload({ waitUntil: 'commit' });
          await tab.page.waitForFunction(
            () => window.__bench?.states.some((s) => ['ready', 'stale', 'error'].includes(s.state)),
            null,
            { timeout: WAIT },
          );
          await quiet(tab.page, tab.net, 600);
          loads.push(await gather(tab.page));
        }
        const outcomes = {};
        for (const one of loads) {
          const key =
            one.state === 'ready'
              ? one.restarts > 0
                ? 'restarted'
                : 'complete'
              : one.state === 'stale'
                ? 'stale'
                : 'failed';
          outcomes[key] = (outcomes[key] ?? 0) + 1;
        }
        prototype = {
          loads: loads.length,
          outcomes,
          firstNotes: pick(loads, 'firstNotes'),
          ready: pick(loads, 'ready'),
          restarts: pick(loads, 'restarts'),
          held: loads[loads.length - 1]?.held ?? 0,
        };
        await tab.context.close();
      }
    } finally {
      writer = await stream.stop();
    }
  } finally {
    await agent.stop();
  }
  for (const tab of tabs) await tab.context.close();
  return {
    clients: CLIENTS,
    writeEveryMs: WRITE_EVERY,
    writtenTo: 'person/ada',
    readersOnly,
    withWriter,
    writer,
    prototype,
  };
}

async function scenarioProfile(env) {
  if (!env.proto) throw new Error('profile needs the prototype build');
  const tab = await openPage(env.browser);
  await tab.page.goto(
    `${env.proto.origin}/?profile=${encodeURIComponent(BIG)}#token=${env.ui.token}`,
    { waitUntil: 'commit' },
  );
  await tab.page.waitForSelector('[data-profile="done"], [data-profile="error"]', {
    timeout: WAIT * 3,
  });
  const result = await tab.page.evaluate(() => window.__exographAtlasProfile ?? null);
  if (!result) {
    throw new Error(`the profile failed: ${await tab.page.locator('[role="alert"]').innerText()}`);
  }
  await tab.context.close();
  return {
    vault: result.vault,
    notes: result.notes,
    pages: result.pages.length,
    pageMs: stats(result.pages),
    stages: result.stages.map((s) => ({ ...s, ms: Math.round(s.ms * 1000) / 1000 })),
  };
}

async function scenarioPrototype(env) {
  if (!env.proto) throw new Error('the prototype was not built');
  const big = env.size.bigVault;
  const url = () =>
    `${env.proto.origin}/?perf=1&poll=0&vault=${encodeURIComponent(BIG)}#token=${env.ui.token}`;
  const ready = async (tab, target) => {
    if (target === null) await tab.page.reload({ waitUntil: 'commit' });
    else await tab.page.goto(target, { waitUntil: 'commit' });
    await tab.page.waitForFunction(
      () => window.__bench?.states.some((s) => ['ready', 'stale', 'error'].includes(s.state)),
      null,
      { timeout: WAIT },
    );
    await quiet(tab.page, tab.net);
    await tab.page.waitForTimeout(150);
    return gather(tab.page);
  };
  const cold = [];
  for (let i = 0; i < SAMPLES; i++) {
    await env.restart();
    const tab = await openPage(env.browser);
    cold.push(await ready(tab, url()));
    await tab.context.close();
  }
  const tab = await openPage(env.browser);
  await ready(tab, url());
  const warm = [];
  for (let i = 0; i < WARM; i++) warm.push(await ready(tab, null));
  const expected = Math.min(big.notes, MEMORY_CAP);
  for (const sample of [...cold, ...warm]) {
    if (sample.state !== 'ready' || sample.held !== expected) {
      throw new Error(
        `the prototype held ${sample.held} notes of ${BIG} (${String(sample.state)}), not ${expected}`,
      );
    }
  }
  const report = (samples) => ({
    text: pick(samples, 'text'),
    firstNotes: pick(samples, 'firstNotes'),
    // From the vaults being named as text to the frame that first drew notes.
    drawnAfterText: span(samples, 'text', 'firstNotes'),
    allNotes: pick(samples, 'ready'),
    answers: pick(samples, 'answerMs'),
    requests: pick(samples, 'requests'),
  });
  const status = await tab.page.locator('[role="status"]').first().innerText();
  const rows = await tab.page.evaluate(() => {
    const list = document.querySelector('[data-testid="progressive-text"] ul');
    return {
      // Rows the list says it has, and rows in the document: only those in view.
      listed: Number(list?.querySelector('li')?.getAttribute('aria-setsize') ?? 0),
      inDocument: list?.querySelectorAll('li').length ?? 0,
    };
  });
  await tab.context.close();
  return { held: expected, cold: report(cold), warm: report(warm), status, rows };
}

// ---- the run ----

/** The checkout the benchmark ran from. The binary is whatever `--binary` named. */
function revision() {
  const git = (args) => execFileSync('git', args, { cwd: REPO, encoding: 'utf8' }).trim();
  return {
    commit: git(['rev-parse', 'HEAD']),
    // Whether the working tree differed from that commit.
    dirty: git(['status', '--porcelain']) !== '',
  };
}

/**
 * What can be said of the binary: it names its version but not its revision, so the
 * results carry its digest, when it was built, and whether the page it serves is the
 * checkout's own build of the UI (`ui/dist`, by the name of its entry script, which
 * holds a hash of its content).
 */
async function binaryIdentity(origin) {
  const entry = (html) => /assets\/index-[\w-]+\.js/.exec(html)?.[0] ?? null;
  const built = join(REPO, 'ui', 'dist', 'index.html');
  const served = entry(await (await fetch(`${origin}/`)).text());
  return {
    version: run(binary, ['--version']).trim(),
    sha256: createHash('sha256').update(readFileSync(binary)).digest('hex'),
    built: statSync(binary).mtime.toISOString(),
    servesCheckoutUi:
      served !== null && existsSync(built) ? served === entry(readFileSync(built, 'utf8')) : null,
  };
}

const browser = await chromium.launch({ headless: !flag('--headed') });
const results = {
  schema: 1,
  date: new Date().toISOString(),
  revision: revision(),
  binary: null,
  browser: `Chromium ${browser.version()}${flag('--headed') ? '' : ' (headless)'}`,
  machine: {
    cpu: cpus()[0]?.model ?? 'unknown',
    cores: cpus().length,
    memoryGb: Math.round(totalmem() / 2 ** 30),
    freeMemoryGb: Math.round(freemem() / 2 ** 30),
    // The kernel's version without the builder's suffix.
    os: `${platform()} ${/^[\d.]+/.exec(release())?.[0] ?? ''} ${arch()}`,
    // The machine's load when the run began: other work on it slows every number here.
    loadAverage: loadavg().map((n) => Math.round(n * 10) / 10),
  },
  options: {
    samples: SAMPLES,
    warm: WARM,
    clients: CLIENTS,
    writeEveryMs: WRITE_EVERY,
    viewport: '1440x900',
    memoryCap: MEMORY_CAP,
    scenarios: only,
  },
  sizes: [],
};

async function save() {
  mkdirSync(dirname(out), { recursive: true });
  // As `npm run lint` wants a file under ui/.
  writeFileSync(out, await format(JSON.stringify(results), { parser: 'json', printWidth: 100 }));
}

let proto = null;
if (only.some((name) => ['profile', 'prototype', 'write', 'concurrent'].includes(name))) {
  log('building the prototype page');
  const dir = join(REPO, 'target', 'atlas-perf', 'prototype');
  proto = await servePrototype(dir, await buildPrototype(dir));
}

let failed = false;
for (const notes of sizes) {
  log(`seeding a root of ${notes} notes`);
  const seeded = seedRoot(binary, plan, notes);
  const env = {
    size: plan.seedSize(notes),
    seeded,
    browser,
    proto,
    ui: await startUi(binary, seeded.root, PERSON),
    linkTab: null,
    async restart() {
      await this.ui.stop();
      this.ui = await startUi(binary, seeded.root, PERSON);
      proto?.use(this.ui.origin);
    },
  };
  proto?.use(env.ui.origin);
  results.binary ??= await binaryIdentity(env.ui.origin);
  const scenarios = {};
  const runners = {
    open: scenarioOpen,
    link: scenarioLink,
    switch: scenarioSwitch,
    frames: scenarioFrames,
    write: scenarioWrite,
    concurrent: scenarioConcurrent,
    profile: scenarioProfile,
    prototype: scenarioPrototype,
  };
  try {
    for (const name of SCENARIOS) {
      if (!only.includes(name)) continue;
      const from = Date.now();
      try {
        // The frames are measured on the page the link scenario leaves open.
        if (name === 'frames' && !env.linkTab) await scenarioLink(env);
        scenarios[name] = await runners[name](env);
        log(`${notes}: ${name} in ${((Date.now() - from) / 1000).toFixed(1)} s`);
      } catch (error) {
        failed = true;
        // A failed navigation names its address: the link's token stays out of the results.
        const said = String(error?.message ?? error).split('\n')[0];
        scenarios[name] = { failed: said.replace(/#token=\S+/g, '#token=<redacted>') };
        log(`${notes}: ${name} FAILED: ${scenarios[name].failed}`);
      }
    }
  } finally {
    await env.linkTab?.context.close().catch(() => {});
    await env.ui.stop();
    results.sizes.push({
      ...env.size,
      seed: {
        files: seeded.files,
        writeMs: Math.round(seeded.writeMs),
        syncMs: Math.round(seeded.syncMs),
        vaultBytes: seeded.vaultBytes,
        indexBytes: seeded.indexBytes,
      },
      scenarios,
    });
    seeded.remove();
  }
  // After each size: a later one that fails takes nothing with it.
  await save();
}

await browser.close();
await proto?.close();
await modules.close();
log(`results in ${out}; write-report.mjs turns them into RESULTS.md`);
process.exit(failed ? 1 : 0);
