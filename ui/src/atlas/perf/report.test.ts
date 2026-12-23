// The benchmark's report (issue 423): cold and warm p50 and p95 with the size and the
// revision, the sizes side by side, the regressions, and what the page visibly leaves out.

import { describe, expect, it } from 'vitest';

import type { Displacement } from './displacement';
import {
  BUDGETS,
  bottlenecks,
  measures,
  ms,
  regressions,
  renderReport,
  truncations,
  type Results,
  type Scenarios,
  type SizeResult,
} from './report';
import { summarize, type Summary } from './stats';

const stat = (p50: number, p95: number): Summary => ({ n: 5, p50, p95, min: p50, max: p95 });

const still: Displacement = {
  compared: 600,
  moved: 0,
  movedOffPlace: 0,
  median: 0,
  p95: 0,
  max: 0,
  added: 1,
  removed: 0,
};

const shown = (held: number, notices: string[] = []) => ({
  held,
  summary: `${String(held)} notes loaded`,
  notices,
  vaults: ['team/platform, 600 notes'],
  foldersNotLoaded: notices.length > 0 ? 6 : 0,
  error: null,
});

/** A size whose every time is `scale` times the smallest root's. */
function size(notes: number, scale: number, patch: Partial<Scenarios> = {}): SizeResult {
  const t = (p50: number, p95: number) => stat(p50 * scale, p95 * scale);
  const link = {
    text: t(400, 450),
    panel: t(500, 600),
    firstNotes: t(520, 610),
    firstDiscs: stat(180, 180),
    drawnAfterText: t(90, 140),
    settled: t(700, 800),
    answersBeforePanel: t(110, 130),
    requestsBeforePanel: stat(4, 4),
    answers: t(200, 250),
    requests: stat(8, 8),
    bytes: stat(800_000, 800_000),
  };
  return {
    notes,
    lines: notes * 4,
    sources: 48,
    vaults: [{ id: 'team/platform', notes: notes * 0.6 }],
    bigVault: { id: 'team/platform', notes: notes * 0.6 },
    seed: { files: notes + 48, writeMs: 40, syncMs: 90, vaultBytes: 570_000, indexBytes: 2 ** 21 },
    scenarios: {
      open: {
        cold: { shell: t(380, 400), text: t(420, 440), fit: t(410, 430) },
        warm: { shell: t(340, 350), text: t(380, 390), fit: t(370, 380) },
      },
      link: {
        note: 'decisions/note-000000.md',
        held: 1000,
        cold: link,
        // A warm load that asked for one request fewer in most samples.
        warm: { ...link, requests: stat(7, 8) },
        truncation: shown(1000),
      },
      switch: {
        rounds: 3,
        first: [
          {
            vault: 'team/platform',
            ms: 150 * scale,
            engineMs: 140 * scale,
            requests: 3,
            heldByPage: 600,
            row: 'team/platform, 600 notes',
          },
          {
            vault: 'team/payments',
            ms: 60 * scale,
            engineMs: 50 * scale,
            requests: 1,
            heldByPage: 800,
            row: 'team/payments, 200 notes',
          },
        ],
        repeat: { ms: stat(18, 30), engineMs: stat(2, 3), requests: stat(0, 0) },
        heldAfter: 800,
        rows: {
          'team/platform': 'team/platform, 600 notes',
          'team/payments': 'team/payments, 200 notes',
        },
        truncation: shown(800),
      },
      frames: {
        budgetMs: 16.7,
        levels: [
          {
            label: 'discs',
            zoom: 0.4,
            swept: [0.4, 0.65],
            discs: 412,
            held: 1000,
            all: stat(1, 1.5),
            crisp: stat(1, 1.5),
            interval: stat(16.7, 16.8),
            dragInterval: stat(16.7, 16.7),
            zoomInterval: stat(33.3, 50),
            paintedInterval: stat(33.3, 50),
            afterSlow: { slow: 3, reused: 1, afterUpdate: 2, other: 0 },
          },
        ],
      },
      write: {
        writeMs: t(9, 10),
        listing: {
          pages: 3,
          steadyMs: t(140, 170),
          pageMs: t(35, 43),
          overviewMs: t(25, 30),
          afterWrite: { firstPageMs: 72 * scale, slowPageMs: null, recoveredAfterMs: 2400 },
        },
        openPage: {
          vaultBefore: 'team/platform, 600 notes',
          vaultLater: 'team/platform, 600 notes',
          laterMs: 4210,
          vaultAfterReload: 'team/platform, 601 notes',
          shownWithoutReload: false,
          reloadPanelMs: 580,
        },
        moved: {
          sortsFirst: {
            production: { ...still, moved: 104, p95: 215, max: 387 },
            prototypeReloaded: { ...still, moved: 5, max: 224 },
          },
          sortsLast: { production: still, prototypeReloaded: still },
        },
        pageByPage: {
          production: {
            steps: 2,
            notes: 600,
            drawnBefore: 400,
            movedAtLeastOnce: 399,
            worstStep: { ...still, moved: 396 },
          },
          prototype: {
            steps: 2,
            notes: 600,
            drawnBefore: 400,
            movedAtLeastOnce: 0,
            worstStep: still,
          },
        },
        outgrown: {
          folder: 'runbooks',
          notesBefore: 72,
          capacityBefore: 91,
          capacityAfter: 128,
          writes: 1,
          moved: { ...still, compared: 602, moved: 590, p95: 310, max: 420 },
        },
        prototype: { pollSeconds: 2, shownAfterMs: 1300, moved: still },
      },
      concurrent: {
        clients: 3,
        writeEveryMs: 400,
        writtenTo: 'person/ada',
        readersOnly: {
          loads: 15,
          outcomes: { complete: 15 },
          panel: t(570, 640),
          settled: t(780, 920),
          requests: stat(8, 9),
          details: [],
        },
        withWriter: {
          loads: 15,
          outcomes: { complete: 9, restarted: 6 },
          panel: t(780, 1000),
          settled: t(1100, 1400),
          requests: stat(8, 11),
          details: [],
        },
        writer: { writes: 20, refused: 0, refusals: [], ms: stat(3, 4) },
        prototype: {
          loads: 5,
          outcomes: { restarted: 5 },
          firstNotes: t(220, 270),
          ready: t(620, 750),
          restarts: stat(1, 1),
          held: 600,
        },
      },
      profile: {
        vault: 'team/platform',
        notes: 600,
        pages: 3,
        pageMs: stat(38, 41),
        stages: [
          {
            stage: 'scene built, production layout (buildScene)',
            notes: 600,
            ms: 1.9,
            runs: 20,
            out: 600,
          },
          {
            stage: 'frame planned and painted at 0.7 (titles and edges)',
            notes: 600,
            ms: 1.4,
            runs: 30,
            out: 590,
          },
          {
            stage: 'frame planned, painted and drawn by the browser at 0.7 (titles and edges)',
            notes: 600,
            ms: 69,
            runs: 1,
            out: 590,
          },
        ],
      },
      prototype: {
        held: 600,
        cold: {
          text: t(130, 140),
          firstHeld: t(170, 180),
          firstNotes: t(200, 210),
          firstDiscs: stat(150, 160),
          drawnAfterText: t(70, 80),
          allNotes: t(330, 360),
          answers: t(150, 160),
          requests: stat(4, 4),
        },
        warm: {
          text: t(90, 95),
          firstHeld: t(110, 115),
          firstNotes: t(120, 130),
          firstDiscs: stat(150, 150),
          drawnAfterText: t(30, 40),
          allNotes: t(240, 250),
          answers: t(140, 150),
          requests: stat(4, 4),
        },
        status: 'team/platform: 600 of 600 notes shown.',
        rows: { listed: 615, inDocument: 41 },
      },
      ...patch,
    },
  };
}

function results(sizes: SizeResult[], commit = 'a'.repeat(40)): Results {
  return {
    schema: 1,
    date: '2026-12-23T08:00:00.000Z',
    revision: { commit, dirty: false },
    binary: {
      version: 'exograph 0.1.0',
      sha256: '0123456789abcdef'.repeat(4),
      built: '2026-12-23T07:00:00.000Z',
      servesCheckoutUi: true,
    },
    browser: 'Chromium 161 (headless)',
    machine: {
      cpu: 'Test CPU',
      cores: 8,
      memoryGb: 32,
      freeMemoryGb: 20,
      os: 'linux 6 x64',
      loadAverage: [1.25, 1, 0.5],
    },
    options: {
      samples: 5,
      warm: 10,
      clients: 3,
      writeEveryMs: 400,
      viewport: '1440x900',
      memoryCap: 2000,
      scenarios: ['open'],
    },
    sizes,
  };
}

describe('the report', () => {
  it('writes milliseconds with one decimal under ten and none above', () => {
    expect(ms(0.04)).toBe('0.0');
    expect(ms(9.94)).toBe('9.9');
    expect(ms(16.7)).toBe('17');
    expect(ms(3804.2)).toBe('3,804');
    expect(ms(null)).toBe('n/a');
    expect(ms(undefined)).toBe('n/a');
    expect(ms(Number.NaN)).toBe('n/a');
  });

  it('states the revision, the machine and its load, and how many samples each timing has', () => {
    const text = renderReport(results([size(1000, 1)]));
    expect(text).toContain(
      `- Revision of the checkout the benchmark ran from: \`${'a'.repeat(40)}\`\n`,
    );
    expect(text).not.toContain('uncommitted');
    expect(text).toContain(
      "- Server: `exograph 0.1.0`, the binary the run was given (sha256 `0123456789abcdef`, built 2026-12-23T07:00:00.000Z); the page it serves is the build in this checkout's `ui/dist`. Neither the binary nor that build names the revision it was made from.\n",
    );
    expect(text).toContain(
      '- Roots: 1,000 notes. The opt-in root of 100,000 notes (`--with-100k`) was not part of this run\n',
    );
    expect(renderReport(results([size(1000, 1), size(100_000, 1)]))).toContain(
      '- Roots: 1,000 notes, 100,000 notes\n',
    );
    const other = results([size(1000, 1)]);
    if (other.binary) other.binary.servesCheckoutUi = false;
    expect(renderReport(other)).toContain(
      "the page it serves is NOT the build in this checkout's `ui/dist`",
    );
    expect(text).toContain('- Machine: Test CPU, 8 cores, 32 GB memory, linux 6 x64');
    expect(text).toContain('Load average when the run began: 1.3, 1.0, 0.5');
    expect(text).toContain('5 cold samples');
    expect(text).toContain('10 warm samples');
    const dirty = results([size(1000, 1)]);
    dirty.revision.dirty = true;
    expect(renderReport(dirty)).toContain('with uncommitted changes');
  });

  it('gives cold and warm p50 and p95 for each size, side by side', () => {
    const text = renderReport(results([size(1000, 1), size(10_000, 6)]));
    expect(text).toContain('| 1,000 | cold | 380 / 400 | 420 / 440 | 410 / 430 |');
    expect(text).toContain('| 1,000 | warm | 340 / 350 | 380 / 390 | 370 / 380 |');
    expect(text).toContain('| 10,000 | cold | 2,280 / 2,400 | 2,520 / 2,640 | 2,460 / 2,580 |');
    expect(text).toContain(
      '| 1,000 | cold | 400 / 450 | 500 / 600 | 110 / 130 (4) | 700 / 800 | 8 | 781 KiB | 1,000 |',
    );
    expect(text).toContain(
      '| 1,000 | warm | 400 / 450 | 500 / 600 | 110 / 130 (4) | 700 / 800 | 7 (7 to 8) | 781 KiB | 1,000 |',
    );
    expect(text).toContain(
      '| 1,000 | 4,000 | team/platform, 600 | 1,048 | 557 KiB | 2.0 MiB | 40 ms | 90 ms |',
    );
    expect(text).toContain(
      '| 1,000 | 150 (3 requests) | 60 (1 request) | 18 / 30 | 2.0 / 3.0 | 5 | 0 | 800 |',
    );
    expect(text).toContain(
      '| 1,000 | discs | 0.40 to 0.65 | 1,000 | 412 | 1.0 / 1.5 | 1.5 | 1.5 | 17 / 17 (5) | 33 / 50 (5) | 17 |',
    );
    expect(text).toContain('| 9.0 / 10 | 35 / 43 | 140 / 170 (the overview and 3 pages) |');
    expect(text).toContain(
      '- 1,000 notes: `runbooks` had 72 notes and room for 91; one more note takes it to room for 128. Once written, 590 of 602 (p95 310, most 420 px) of the notes drawn before were somewhere else.\n',
    );
    expect(text).toContain(
      '- 1,000 notes, the row of `team/payments`: "team/payments, 200 notes"\n',
    );
    expect(text).toContain(
      '| 1,000 | with the writer | production | 15 | 9 complete, 6 restarted | 780 / 1,000 | 1,100 / 1,400 | 8 / 11 |',
    );
    expect(text).toContain(
      '| 1,000 | with the writer | prototype, one page alone | 5 | 5 restarted | first notes 220 / 270 | 620 / 750 | started again 1 / 1 times |',
    );
    expect(text).toContain(
      '| 1,000 | sorts first in its folder | 104 of 600 (p95 215, most 387 px) | 5 of 600 (p95 0.0, most 224 px) |',
    );
    // The open prototype page's own figures end the write's row.
    expect(text).toContain('| no | 580 | 1,300 ms | 0 of 600 (p95 0.0, most 0.0 px) |');
    expect(text).toContain(
      '| 1,000 | production | 3 | 399 of 400 | 396 of 600 (p95 0.0, most 0.0 px) |',
    );
    expect(text).toContain(
      '| frame planned, painted and drawn by the browser at 0.7 (titles and edges) | 69 (590 drawn) |',
    );
    expect(text).toContain(
      '| 1,000 | cold | 130 / 140 | 170 / 180 | 200 / 210 (150 (150 to 160)) | 330 / 360 | 70 / 80 | 90 / 140 | 4 | 600 | 41 of 615 |',
    );
    for (const heading of [
      '## Regressions',
      '## Visible truncation',
      '## Bottlenecks',
      '## Seeded roots',
      '## Opening the Atlas',
      '## Repeated scope switches',
      '## Frames while the camera moves',
      '## One new write',
      '## Persistent clients and concurrent edits',
      '## Rendering profile',
      '## The progressive prototype',
    ]) {
      expect(text).toContain(`\n${heading}\n`);
    }
  });

  it('reports nothing over budget or grown when nothing is', () => {
    const one = results([size(1000, 1), size(10_000, 1.5)]);
    expect(regressions(one)).toEqual([]);
    const text = renderReport(one);
    expect(text).toContain('### Over a budget of the design spec (section 12)\n\nNone.');
    expect(text).toContain('### Slower on a larger root than on the smallest\n\nNone.');
    expect(text).toContain('No older run was given to compare with');
    expect(text).not.toContain('### Slower than the older run');
  });

  it('lists what is over a budget of the design spec', () => {
    const slow = size(10_000, 8);
    const found = regressions(results([size(1000, 1), slow])).filter((r) => r.kind === 'budget');
    expect(found.map((r) => [r.notes, r.text])).toEqual([
      [10_000, 'Shell, opened cold: p95 3,200 ms, over the budget of 1,500 ms.'],
      [10_000, 'Fit view drawn, opened cold: p95 3,440 ms, over the budget of 3,000 ms.'],
      [
        10_000,
        "A note's link, opened cold, until its panel shows: p95 4,800 ms, over the 3,000 ms the spec gives the fit view. The spec has no budget for a link; this report holds it to that one.",
      ],
    ]);
    const janky = size(1000, 1, {
      switch: {
        repeat: {
          ms: stat(40, BUDGETS.interaction + 1),
          // Under the budget on the engine's clock, which stops before the browser draws.
          engineMs: stat(2, 3),
          requests: stat(0, 0),
        },
      },
      frames: {
        levels: [
          {
            label: 'discs',
            zoom: 0.4,
            swept: [0.4, 0.65],
            discs: 412,
            held: 1000,
            all: stat(1, 2),
            crisp: stat(1, 2),
            interval: stat(16.7, 33.4),
            dragInterval: stat(16.7, 16.7),
            zoomInterval: stat(33.3, 50),
            paintedInterval: stat(33.3, 50),
            afterSlow: { slow: 0, reused: 0, afterUpdate: 0, other: 0 },
          },
          // Within a millisecond of the budget: the display's own rounding, not a missed frame.
          {
            label: 'glyphs',
            zoom: 1.3,
            swept: [1.3, 2.1],
            discs: 60,
            held: 1000,
            all: stat(1, 2),
            crisp: stat(1, 2),
            interval: stat(16.7, 17.6),
            dragInterval: stat(16.7, 17.6),
            zoomInterval: stat(16.7, 17.6),
            paintedInterval: stat(16.7, 17.6),
            afterSlow: { slow: 0, reused: 0, afterUpdate: 0, other: 0 },
          },
        ],
      },
    });
    expect(regressions(results([janky])).map((r) => r.text)).toEqual([
      "A repeated scope switch, to the browser's next frame: p95 101 ms, over the budget of 100 ms.",
      'A frame of the map while the camera moves (discs): p95 33 ms, over the budget of 17 ms.',
    ]);
  });

  it('lists what grew with the root, against the smallest root of the run', () => {
    const found = regressions(results([size(10_000, 6), size(1000, 1)])).filter(
      (r) => r.kind === 'growth',
    );
    expect(found.every((r) => r.notes === 10_000)).toBe(true);
    expect(found.map((r) => r.text)).toContain(
      'note link opened cold: note panel shown: p95 3,600 ms, 6.0 times the 600 ms at 1,000 notes.',
    );
    expect(found.map((r) => r.text)).toContain(
      'one page of a listing: p95 258 ms, 6.0 times the 43 ms at 1,000 notes.',
    );
    // Measured once in a run: no percentile is named.
    expect(found.map((r) => r.text)).toContain(
      'first focus of the largest vault (measured once): 900 ms, 6.0 times the 150 ms at 1,000 notes.',
    );
    expect(found.map((r) => r.text)).toContain(
      'first page of a listing after a write (measured once): 432 ms, 6.0 times the 72 ms at 1,000 notes.',
    );
    // Six times ten milliseconds is not a hundred more: too small to count.
    expect(found.some((r) => r.text.startsWith('one write by an assistant'))).toBe(false);
    // The frame interval did not change with the size.
    expect(found.some((r) => r.text.startsWith('a frame of the map'))).toBe(false);
  });

  it('lists what got slower than an older run of the same size', () => {
    const older = results([size(1000, 1), size(10_000, 6)], 'b'.repeat(40));
    const newer = results([size(1000, 1.3), size(10_000, 6)]);
    const found = regressions(newer, older).filter((r) => r.kind === 'baseline');
    expect(found.every((r) => r.notes === 1000)).toBe(true);
    expect(found.map((r) => r.text)).toContain(
      'Atlas opened cold: fit view drawn: p95 559 ms, was 430 ms at bbbbbbbbb.',
    );
    // 13 ms against 10 ms is under the 50 ms that counts.
    expect(found.some((r) => r.text.startsWith('one write by an assistant'))).toBe(false);
    expect(regressions(older, older).filter((r) => r.kind === 'baseline')).toEqual([]);
    const text = renderReport(newer, older);
    expect(text).toContain('### Slower than the older run\n\n- 1,000 notes. ');
    expect(text).not.toContain('No older run was given');
  });

  it('publishes what the page leaves out or leaves old', () => {
    const capped = size(10_000, 6, {
      link: {
        held: 2000,
        truncation: shown(2000, ['team/platform has 6,000 notes; 2,000 are drawn.']),
        beyondCap: {
          note: 'services/note-000001.md',
          shown: false,
          held: 2000,
          truncation: shown(2000),
        },
      },
      switch: {
        ...size(10_000, 6).scenarios.switch,
        truncation: shown(2000, ['team/payments has 2,000 notes; 0 are drawn. Pick a folder.']),
      },
      concurrent: {
        writeEveryMs: 400,
        writtenTo: 'person/ada',
        readersOnly: {
          loads: 15,
          outcomes: { complete: 15 },
          panel: null,
          settled: null,
          requests: null,
          details: [],
        },
        withWriter: {
          loads: 15,
          outcomes: { failed: 15 },
          panel: null,
          settled: null,
          requests: null,
          details: ['200 notes held; The server refused this'],
        },
        prototype: {
          loads: 5,
          outcomes: { stale: 5 },
          firstNotes: null,
          ready: null,
          restarts: stat(8, 8),
          held: 200,
        },
      },
      prototype: {
        status: 'team/platform: 2,000 of 6,000 notes shown. The map keeps at most 2,000 notes.',
      },
    });
    const lines = truncations(results([size(1000, 1), capped]));
    expect(lines).toEqual([
      '- 1,000 notes, one new write: 4.2 seconds later the open page still read "team/platform, 600 notes"; after a reload it read "team/platform, 601 notes". The page does not look for changes.',
      '- 10,000 notes, a note\'s link open: the page holds 2,000 of 10,000 notes, and 6 folders of the focused vault are named in the tree as not loaded. It says: "2000 notes loaded" "team/platform has 6,000 notes; 2,000 are drawn."',
      "- 10,000 notes: a link to `services/note-000001.md`, past the first 2,000 notes of its vault by path, opened no note panel. The page held 2,000 notes and the note was not among them; nothing on the page says the link's note is missing.",
      '- 10,000 notes, after switching scope to a second vault with the first still in view: "team/payments has 2,000 notes; 0 are drawn. Pick a folder."',
      '- 10,000 notes, one new write: 4.2 seconds later the open page still read "team/platform, 600 notes"; after a reload it read "team/platform, 601 notes". The page does not look for changes.',
      "- 10,000 notes, pages reloading while an assistant writes every 400 ms: 15 of 15 loads ended without the vault's listing (200 notes held; The server refused this).",
      '- 10,000 notes, the prototype under the same stream of writes: 5 of 5 loads stopped listing after starting again 8 times and kept the 200 notes they had, marked as possibly out of date.',
      '- 10,000 notes, the prototype on the same vault says: "team/platform: 2,000 of 6,000 notes shown. The map keeps at most 2,000 notes."',
    ]);
    const text = renderReport(results([size(1000, 1), capped]));
    expect(text).toContain(lines[2]);
    // The switch table's own notes say what a switch to a vault with no room shows.
    expect(text).toContain(
      '- 10,000 notes, a notice: "team/payments has 2,000 notes; 0 are drawn. Pick a folder."\n',
    );
  });

  it('says where the time goes, from what was measured', () => {
    const lines = bottlenecks(results([size(1000, 1), size(10_000, 6)]));
    expect(lines).toHaveLength(7);
    expect(lines[0]).toContain(
      '35 ms a page and 25 ms for the overview at 1,000 notes; 210 ms a page and 150 ms for the overview at 10,000 notes',
    );
    // The overview checks no cursor: the cursor's digest is not named as the cost.
    expect(lines[0]).toContain('The overview, which checks no cursor, costs as much as a page.');
    expect(lines[0]).toContain('it cannot say which of these the time is in');
    expect(lines[0]).not.toContain('not in paging');
    // Only what the panel waited for, and both pages from the same moment.
    expect(lines[1]).toContain('110 of 500 ms (22%) over 4 requests at 1,000 notes');
    // The fixture's first discs come before its listing is whole.
    expect(lines[2]).toContain(
      '70 ms against 90 ms at 1,000 notes (its listing was whole 130 ms later)',
    );
    expect(lines[3]).toContain(
      'the first page after a write took 72 ms against 35 ms before, and answers were as quick as before 2,400 ms after the write',
    );
    expect(lines[4]).toContain(
      'at 1,000 notes 9 complete, 6 restarted of 15 loads (without the writer: 15 complete)',
    );
    expect(lines[5]).toContain(
      "one new note moved 104 of 600 drawn notes in the production layout (0 of 600 in the open prototype page, 5 in the prototype's layout after a reload), and drawing page by page would have moved 399 of the 400 drawn before the last page (prototype: 0)",
    );
    expect(lines[6]).toContain(
      "with 590 of 600 held notes in view on a 1,000-note root, 1.4 ms on the engine's clock and 69 ms once the browser has drawn it",
    );
    // Each size's one level ran five frames and painted them all, and says what
    // followed its three slow frames.
    expect(lines[6]).toContain(
      'in the drives of the frame table it painted 10 of 10 frames afresh. 6 frames of the drives and of the rests between them took more than 8 ms to plan and paint. The frame after was a moved picture 2 times. It was painted afresh 4 times with new inputs from the page in between, and new inputs drop the kept picture',
    );
    expect(lines[6]).toContain(
      'It was painted afresh 0 times without them, or no frame followed: the engine also paints afresh when the camera has come to rest, the picture is older than 200 ms, the zoom has since doubled or halved, a pulse is on the map, or the canvas was resized or its theme or motion setting changed. This browser draws in software',
    );
    expect(
      bottlenecks(
        results([
          size(1000, 1, { write: {}, link: {}, concurrent: {}, profile: {}, prototype: {} }),
        ]),
      ),
    ).toEqual([]);
  });

  it('reads results written before the benchmark counted what followed slow frames', () => {
    const small = size(1000, 1);
    const levels = (small.scenarios.frames?.levels ?? []).map(({ afterSlow, ...level }) => {
      expect(afterSlow).toBeDefined();
      return level;
    });
    const lines = bottlenecks(
      results([
        { ...small, scenarios: { ...small.scenarios, frames: { budgetMs: 16.7, levels } } },
      ]),
    );
    // The count it has, and nothing about what it does not know.
    expect(lines.at(-1)).toContain(
      'it painted 5 of 5 frames afresh. This browser draws in software',
    );
  });

  it('says so when no frame was slow enough for the engine to keep its picture', () => {
    const small = size(1000, 1);
    const levels = (small.scenarios.frames?.levels ?? []).map((level) => ({
      ...level,
      afterSlow: { slow: 0, reused: 0, afterUpdate: 0, other: 0 },
    }));
    const lines = bottlenecks(
      results([
        { ...small, scenarios: { ...small.scenarios, frames: { budgetMs: 16.7, levels } } },
      ]),
    );
    expect(lines.at(-1)).toContain(
      'it painted 5 of 5 frames afresh. No frame of the drives or of the rests between them took more than 8 ms to plan and paint, so it kept no picture. This browser draws in software',
    );
  });

  it('says so when a written note is past the cap, instead of comparing nothing', () => {
    const base = size(10_000, 6).scenarios.write;
    const none = { ...still, added: 0 };
    const capped = size(10_000, 6, {
      write: {
        ...base,
        moved: {
          sortsFirst: { production: still, prototypeReloaded: still },
          sortsLast: { production: none, prototypeReloaded: none },
        },
      },
    });
    expect(renderReport(results([capped]))).toContain(
      '| 10,000 | sorts last in the vault | not drawn: the note is past the cap | not drawn: the note is past the cap |',
    );
    const far = size(10_000, 6, {
      write: {
        ...base,
        outgrown: {
          folder: 'runbooks',
          notesBefore: 600,
          capacityBefore: 1024,
          capacityAfter: 1448,
          writes: 220,
          moved: null,
        },
      },
    });
    expect(renderReport(results([far]))).toContain(
      '- 10,000 notes: `runbooks` had 600 notes and room for 1,024; 220 more notes take it to room for 1,448. That is more than the benchmark writes, so this root has no figure.\n',
    );
  });

  it('names the scenarios that did not finish, and leaves their tables out', () => {
    const broken = size(1000, 1, {
      open: { failed: 'the page kept asking for the graph' },
      frames: { failed: 'no canvas' },
    });
    const text = renderReport(results([broken]));
    expect(text).toContain(
      '## Scenarios that did not finish\n\n- 1,000 notes, open: the page kept asking for the graph\n- 1,000 notes, frames: no canvas\n',
    );
    expect(text).toContain(
      'The fit view: every vault as an island, no notes asked for.\n\nNot measured in this run.',
    );
    expect(renderReport(results([size(1000, 1)]))).not.toContain('did not finish');
  });

  it('compares the same measures between sizes and runs', () => {
    const found = measures(size(1000, 1).scenarios);
    expect(found.get('Atlas opened cold: fit view drawn')).toBe(430);
    expect(found.get('a frame of the map while moving, discs')).toBe(16.8);
    expect(found.get('first focus of the largest vault (measured once)')).toBe(150);
    expect(found.get('first page of a listing after a write (measured once)')).toBe(72);
    expect(found.get('scope switch, repeated')).toBe(30);
    expect(found.get('note link opened cold: first notes painted')).toBe(610);
    expect(found.size).toBe(19);
    expect(measures({}).size).toBe(0);
    expect(summarize([1, 2, 3])?.p95).toBe(3);
  });
});
