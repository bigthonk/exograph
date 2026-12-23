// The benchmark's results as a report (issue 423): cold and warm p50 and p95 with the
// size and the revision, 1,000 against 10,000 notes (and 100,000 when it was run), the
// regressions, and what the page visibly leaves out. Pure: bench.mjs measures,
// write-report.mjs writes what this returns to RESULTS.md.

import type { Displacement } from './displacement';
import type { AfterSlow } from './frames';
import type { Arrival } from './placement';
import type { Summary } from './stats';

type Stat = Summary | null;

interface Failed {
  failed?: string;
}

interface Shown {
  held: number;
  summary: string | null;
  notices: string[];
  vaults: string[];
  foldersNotLoaded: number;
  error: string | null;
}

interface OpenTimes {
  shell: Stat;
  text: Stat;
  fit: Stat;
}

interface LinkTimes {
  text: Stat;
  panel: Stat;
  /** The first frame that painted a note's disc, and how many discs it painted. */
  firstNotes: Stat;
  firstDiscs: Stat;
  /** From the vaults named as text to that frame. */
  drawnAfterText: Stat;
  settled: Stat;
  /** Waiting for the answers that had arrived when the panel showed, and how many. */
  answersBeforePanel: Stat;
  requestsBeforePanel: Stat;
  /** Until the map settled: every request of the load. */
  answers: Stat;
  requests: Stat;
  bytes: Stat;
}

/** Computed from the listings before and after a write, with each page's layout code. */
interface Moved {
  production: Displacement;
  prototypeReloaded: Displacement;
}

interface Phase {
  loads: number;
  outcomes: Record<string, number>;
  panel: Stat;
  settled: Stat;
  requests: Stat;
  details: string[];
}

interface PrototypeTimes {
  text: Stat;
  /** When the page first held notes: its text list names them from then on. */
  firstHeld: Stat;
  /** The first frame that painted a note's disc, and how many discs it painted. */
  firstNotes: Stat;
  firstDiscs: Stat;
  /** From the vaults named as text to that frame. */
  drawnAfterText: Stat;
  allNotes: Stat;
  answers: Stat;
  requests: Stat;
}

export interface Scenarios {
  open?: Failed & { cold?: OpenTimes; warm?: OpenTimes };
  link?: Failed & {
    note?: string;
    held?: number;
    cold?: LinkTimes;
    warm?: LinkTimes;
    truncation?: Shown;
    beyondCap?: { note: string; shown: boolean; held: number; truncation: Shown };
  };
  switch?: Failed & {
    rounds?: number;
    first?: Array<{
      vault: string;
      /** To the browser's next frame after the one that drew the switch. */
      ms: number;
      /** To the end of that frame's script. */
      engineMs: number;
      requests: number;
      heldByPage: number;
      row: string | null;
    }>;
    repeat?: { ms: Stat; engineMs: Stat; requests: Stat };
    heldAfter?: number;
    /** What the tree's row says of each vault switched between, at the end. */
    rows?: Record<string, string | null>;
    truncation?: Shown;
  };
  frames?: Failed & {
    budgetMs?: number;
    levels?: Array<{
      label: string;
      zoom: number;
      /** The zooms the drive went between, and the most discs one frame painted. */
      swept: [number, number];
      discs: number;
      held: number;
      all: Stat;
      crisp: Stat;
      /**
       * From a frame's start to the browser's next frame: of every frame the engine ran
       * in the drive, and of those it planned and painted.
       */
      interval: Stat;
      /** The same, of the frames of the drag and of the zoom apart. */
      dragInterval: Stat;
      zoomInterval: Stat;
      paintedInterval: Stat;
      /** What followed each frame slow enough for the engine to keep its picture. */
      afterSlow?: AfterSlow;
    }>;
  };
  write?: Failed & {
    writeMs?: Stat;
    listing?: {
      pages: number;
      steadyMs: Stat;
      pageMs: Stat;
      overviewMs: Stat;
      afterWrite: {
        firstPageMs: number | null;
        slowPageMs: Stat;
        recoveredAfterMs: number | null;
      };
    };
    openPage?: {
      vaultBefore: string | null;
      vaultLater: string | null;
      laterMs: number;
      vaultAfterReload: string | null;
      shownWithoutReload: boolean;
      reloadPanelMs: number | null;
    };
    moved?: { sortsFirst: Moved; sortsLast: Moved };
    pageByPage?: { production: Arrival; prototype: Arrival };
    /** A folder written to until it outgrew its capacity; `moved` null when not written. */
    outgrown?: {
      folder: string;
      notesBefore: number;
      capacityBefore: number;
      capacityAfter: number;
      writes: number;
      moved: Displacement | null;
    } | null;
    /** The open prototype page: when it showed a write, and how far its notes moved. */
    prototype?: { pollSeconds: number; shownAfterMs: number; moved: Displacement } | null;
  };
  concurrent?: Failed & {
    clients?: number;
    writeEveryMs?: number;
    writtenTo?: string;
    readersOnly?: Phase;
    withWriter?: Phase;
    writer?: { writes: number; refused: number; refusals: string[]; ms: Stat };
    prototype?: {
      loads: number;
      outcomes: Record<string, number>;
      firstNotes: Stat;
      ready: Stat;
      restarts: Stat;
      held: number;
    } | null;
  };
  profile?: Failed & {
    vault?: string;
    notes?: number;
    pages?: number;
    pageMs?: Stat;
    stages?: Array<{ stage: string; notes: number; ms: number; runs: number; out: number }>;
  };
  prototype?: Failed & {
    held?: number;
    cold?: PrototypeTimes;
    warm?: PrototypeTimes;
    status?: string;
    rows?: { listed: number; inDocument: number };
  };
}

export interface SizeResult {
  notes: number;
  lines: number;
  sources: number;
  vaults: Array<{ id: string; notes: number }>;
  bigVault: { id: string; notes: number };
  seed: { files: number; writeMs: number; syncMs: number; vaultBytes: number; indexBytes: number };
  scenarios: Scenarios;
}

export interface Results {
  schema: number;
  date: string;
  revision: { commit: string; dirty: boolean };
  binary: {
    version: string;
    sha256: string;
    built: string;
    /** Whether the page it serves is the checkout's own build of the UI; null: unknown. */
    servesCheckoutUi: boolean | null;
  } | null;
  browser: string;
  machine: {
    cpu: string;
    cores: number;
    memoryGb: number;
    freeMemoryGb: number;
    os: string;
    loadAverage: number[];
  };
  options: {
    samples: number;
    warm: number;
    clients: number;
    writeEveryMs: number;
    viewport: string;
    memoryCap: number;
    scenarios: string[];
  };
  sizes: SizeResult[];
}

/** The design spec's budgets (docs/ui/DESIGN.md 12), in milliseconds. */
export const BUDGETS = { shell: 1500, fitView: 3000, interaction: 100, frame: 16.7 } as const;
/** A frame interval this far over the budget is a missed frame, not a rounding. */
const FRAME_SLACK = 1;
/** Against an older run: this much slower, and by at least this many milliseconds. */
const SLOWER = 1.25;
const SLOWER_BY_MS = 50;
/** Against the smallest root: this many times slower, and by at least this much. */
const GROWN = 2;
const GROWN_BY_MS = 100;

const int = (value: number) => Math.round(value).toLocaleString('en-US');

/** Milliseconds as text: one decimal under ten, none above. */
export function ms(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return 'n/a';
  return value < 10 ? value.toFixed(1) : int(value);
}

const pair = (stat: Stat | undefined) => (stat ? `${ms(stat.p50)} / ${ms(stat.p95)}` : 'n/a');
/** As `pair`, for counts. */
const counts = (stat: Stat | undefined) => (stat ? `${int(stat.p50)} / ${int(stat.p95)}` : 'n/a');
/** A count that is mostly the same in every sample: its median, and its range when it varies. */
const steady = (stat: Stat | undefined, show: (value: number) => string = int) =>
  !stat
    ? 'n/a'
    : stat.min === stat.max
      ? show(stat.p50)
      : `${show(stat.p50)} (${show(stat.min)} to ${show(stat.max)})`;

function bytes(value: number): string {
  if (value >= 2 ** 20) return `${(value / 2 ** 20).toFixed(1)} MiB`;
  if (value >= 1024) return `${(value / 1024).toFixed(0)} KiB`;
  return `${int(value)} B`;
}

function table(head: string[], rows: string[][]): string[] {
  if (rows.length === 0) return ['Not measured in this run.', ''];
  const line = (cells: string[]) => `| ${cells.join(' | ')} |`;
  return [line(head), line(head.map(() => '---')), ...rows.map(line), ''];
}

const outcomes = (tally: Record<string, number>) =>
  Object.entries(tally)
    .sort(([a], [b]) => (a < b ? -1 : 1))
    .map(([name, count]) => `${String(count)} ${name}`)
    .join(', ') || 'none';

/**
 * The measures compared between sizes and between runs, in milliseconds: the p95, or the
 * one value of a measure taken once in a run.
 */
export function measures(scenarios: Scenarios): Map<string, number> {
  const found = new Map<string, number>();
  const put = (name: string, stat: Stat | undefined) => {
    if (stat) found.set(name, stat.p95);
  };
  put('Atlas opened cold: shell', scenarios.open?.cold?.shell);
  put('Atlas opened cold: vaults listed as text', scenarios.open?.cold?.text);
  put('Atlas opened cold: fit view drawn', scenarios.open?.cold?.fit);
  put('Atlas opened warm: fit view drawn', scenarios.open?.warm?.fit);
  put('note link opened cold: note panel shown', scenarios.link?.cold?.panel);
  put('note link opened warm: note panel shown', scenarios.link?.warm?.panel);
  put('scope switch, repeated', scenarios.switch?.repeat?.ms);
  // Measured once in a run.
  const once = (name: string, value: number | null | undefined) => {
    if (value !== null && value !== undefined) found.set(name, value);
  };
  once('first focus of the largest vault (measured once)', scenarios.switch?.first?.[0]?.ms);
  put('one write by an assistant', scenarios.write?.writeMs);
  put('one page of a listing', scenarios.write?.listing?.pageMs);
  put('the overview', scenarios.write?.listing?.overviewMs);
  put('a vault listed up to the cap', scenarios.write?.listing?.steadyMs);
  once(
    'first page of a listing after a write (measured once)',
    scenarios.write?.listing?.afterWrite.firstPageMs,
  );
  put('note link reloaded by persistent pages', scenarios.concurrent?.readersOnly?.panel);
  put('writes while pages reload', scenarios.concurrent?.writer?.ms);
  put('note link opened cold: first notes painted', scenarios.link?.cold?.firstNotes);
  put('prototype opened cold: first notes painted', scenarios.prototype?.cold?.firstNotes);
  put('prototype opened cold: whole listing held', scenarios.prototype?.cold?.allNotes);
  for (const level of scenarios.frames?.levels ?? []) {
    put(`a frame of the map while moving, ${level.label}`, level.interval);
  }
  return found;
}

export interface Regression {
  notes: number;
  kind: 'budget' | 'growth' | 'baseline';
  text: string;
}

/**
 * What got worse: against the design spec's budgets, against the smallest root of the
 * same run, and against an older run when one is given.
 */
export function regressions(results: Results, baseline?: Results): Regression[] {
  const found: Regression[] = [];
  // A measure taken once has no percentile to name.
  const once = (name: string) => (name.endsWith('(measured once)') ? '' : 'p95 ');
  const smallest = results.sizes.reduce<SizeResult | undefined>(
    (least, size) => (!least || size.notes < least.notes ? size : least),
    undefined,
  );
  for (const size of results.sizes) {
    const { scenarios, notes } = size;
    const budget = (what: string, stat: Stat | undefined, limit: number, slack = 0) => {
      if (stat && stat.p95 > limit + slack) {
        found.push({
          notes,
          kind: 'budget',
          text: `${what}: p95 ${ms(stat.p95)} ms, over the budget of ${ms(limit)} ms.`,
        });
      }
    };
    budget('Shell, opened cold', scenarios.open?.cold?.shell, BUDGETS.shell);
    budget('Fit view drawn, opened cold', scenarios.open?.cold?.fit, BUDGETS.fitView);
    const link = scenarios.link?.cold?.panel;
    if (link && link.p95 > BUDGETS.fitView) {
      found.push({
        notes,
        kind: 'budget',
        text: `A note's link, opened cold, until its panel shows: p95 ${ms(link.p95)} ms, over the ${ms(BUDGETS.fitView)} ms the spec gives the fit view. The spec has no budget for a link; this report holds it to that one.`,
      });
    }
    budget(
      "A repeated scope switch, to the browser's next frame",
      scenarios.switch?.repeat?.ms,
      BUDGETS.interaction,
    );
    for (const level of scenarios.frames?.levels ?? []) {
      budget(
        `A frame of the map while the camera moves (${level.label})`,
        level.interval,
        BUDGETS.frame,
        FRAME_SLACK,
      );
    }
    if (smallest && size !== smallest) {
      const small = measures(smallest.scenarios);
      for (const [name, p95] of measures(scenarios)) {
        const was = small.get(name);
        if (was === undefined || was <= 0) continue;
        if (p95 > was * GROWN && p95 - was > GROWN_BY_MS) {
          found.push({
            notes,
            kind: 'growth',
            text: `${name}: ${once(name)}${ms(p95)} ms, ${(p95 / was).toFixed(1)} times the ${ms(was)} ms at ${int(smallest.notes)} notes.`,
          });
        }
      }
    }
    const old = baseline?.sizes.find((s) => s.notes === notes);
    if (old) {
      const before = measures(old.scenarios);
      for (const [name, p95] of measures(scenarios)) {
        const was = before.get(name);
        if (was === undefined) continue;
        if (p95 > was * SLOWER && p95 - was > SLOWER_BY_MS) {
          found.push({
            notes,
            kind: 'baseline',
            text: `${name}: ${once(name)}${ms(p95)} ms, was ${ms(was)} ms at ${baseline?.revision.commit.slice(0, 9) ?? 'the older run'}.`,
          });
        }
      }
    }
  }
  return found;
}

function failures(results: Results): string[] {
  const lines: string[] = [];
  for (const size of results.sizes) {
    for (const [name, scenario] of Object.entries(size.scenarios)) {
      const failed = (scenario as Failed | undefined)?.failed;
      if (failed !== undefined) {
        lines.push(`- ${int(size.notes)} notes, ${name}: ${failed}`);
      }
    }
  }
  return lines;
}

/** What the page visibly leaves out or leaves old, in its own words where it has them. */
export function truncations(results: Results): string[] {
  const lines: string[] = [];
  const cap = int(results.options.memoryCap);
  for (const size of results.sizes) {
    const { scenarios } = size;
    const at = `${int(size.notes)} notes`;
    const link = scenarios.link;
    const shown = link?.truncation;
    if (shown && (shown.held < size.notes || shown.notices.length > 0)) {
      const said = [shown.summary, ...shown.notices].filter((t): t is string => !!t);
      lines.push(
        `- ${at}, a note's link open: the page holds ${int(shown.held)} of ${int(size.notes)} notes` +
          (shown.foldersNotLoaded > 0
            ? `, and ${String(shown.foldersNotLoaded)} folders of the focused vault are named in the tree as not loaded`
            : '') +
          (said.length > 0 ? `. It says: ${said.map((t) => `"${t}"`).join(' ')}` : '.'),
      );
    }
    if (link?.beyondCap) {
      const beyond = link.beyondCap;
      lines.push(
        beyond.shown
          ? `- ${at}: a link to \`${beyond.note}\`, past the first ${cap} notes of its vault, opened its panel.`
          : `- ${at}: a link to \`${beyond.note}\`, past the first ${cap} notes of its vault by path, opened no note panel. The page held ${int(beyond.held)} notes and the note was not among them; nothing on the page says the link's note is missing.`,
      );
    }
    const starved = scenarios.switch?.truncation?.notices.filter((t) => /; 0 are drawn/.test(t));
    for (const notice of starved ?? []) {
      lines.push(
        `- ${at}, after switching scope to a second vault with the first still in view: "${notice}"`,
      );
    }
    const open = scenarios.write?.openPage;
    if (open && !open.shownWithoutReload) {
      lines.push(
        `- ${at}, one new write: ${(open.laterMs / 1000).toFixed(1)} seconds later the open page still read "${open.vaultLater ?? 'nothing'}"; after a reload it read "${open.vaultAfterReload ?? 'nothing'}". The page does not look for changes.`,
      );
    }
    const phase = scenarios.concurrent?.withWriter;
    const lost = phase ? (phase.outcomes.failed ?? 0) + (phase.outcomes.incomplete ?? 0) : 0;
    if (phase && lost > 0) {
      lines.push(
        `- ${at}, pages reloading while an assistant writes every ${int(scenarios.concurrent?.writeEveryMs ?? 0)} ms: ${String(lost)} of ${String(phase.loads)} loads ended without the vault's listing` +
          (phase.details[0] !== undefined ? ` (${phase.details[0]})` : '') +
          '.',
      );
    }
    const stale = scenarios.concurrent?.prototype;
    if (stale && (stale.outcomes.stale ?? 0) > 0) {
      lines.push(
        `- ${at}, the prototype under the same stream of writes: ${String(stale.outcomes.stale)} of ${String(stale.loads)} loads stopped listing after starting again ${int(stale.restarts?.p50 ?? 0)} times and kept the ${int(stale.held)} notes they had, marked as possibly out of date.`,
      );
    }
    if (
      scenarios.prototype?.status !== undefined &&
      size.bigVault.notes > results.options.memoryCap
    ) {
      lines.push(`- ${at}, the prototype on the same vault says: "${scenarios.prototype.status}"`);
    }
  }
  return lines;
}

/** Where the time goes, as far as these numbers show it. */
export function bottlenecks(results: Results): string[] {
  const lines: string[] = [];
  const sizes = results.sizes;
  const each = (text: (size: SizeResult) => string | null) =>
    sizes
      .map(text)
      .filter((t): t is string => t !== null)
      .join('; ');
  const pages = each((size) => {
    const listing = size.scenarios.write?.listing;
    return listing?.pageMs && listing.overviewMs
      ? `${ms(listing.pageMs.p50)} ms a page and ${ms(listing.overviewMs.p50)} ms for the overview at ${int(size.notes)} notes`
      : null;
  });
  if (pages) {
    lines.push(
      `- **Every answer of \`/api/graph\` costs the server time in proportion to the whole root, not to what it returns.** A page of at most 200 notes, and the overview, which returns no notes: ${pages} (p50). The overview, which checks no cursor, costs as much as a page. Both start alike (\`answer\` in \`rattle/rust/crates/exo_tools/src/graph.rs\` brings the notes up to date with the files, takes a snapshot of the index and builds the reader's gate), and each then walks the whole root in its own way: the overview counts every readable note, a page digests every readable note for its cursor and scans its vault. This benchmark does not profile the server, so it cannot say which of these the time is in; issue 407 is the backend baseline.`,
    );
  }
  const waiting = each((size) => {
    const cold = size.scenarios.link?.cold;
    if (!cold?.answersBeforePanel || !cold.requestsBeforePanel || !cold.panel) return null;
    const share = Math.round((cold.answersBeforePanel.p50 / cold.panel.p50) * 100);
    return `${ms(cold.answersBeforePanel.p50)} of ${ms(cold.panel.p50)} ms (${String(share)}%) over ${int(cold.requestsBeforePanel.p50)} requests at ${int(size.notes)} notes`;
  });
  if (waiting) {
    lines.push(
      `- **Opening a note's link is waiting for those answers,** the overview and then the vault's pages one after another, until the panel shows: ${waiting} (p50, cold; only the requests answered before the panel showed).`,
    );
  }
  const first = each((size) => {
    const production = size.scenarios.link?.cold?.drawnAfterText;
    const times = size.scenarios.prototype?.cold;
    if (!production || !times?.drawnAfterText) return null;
    // Whether the prototype's first discs came before its listing was whole.
    const early =
      times.firstNotes && times.allNotes && times.firstNotes.p50 < times.allNotes.p50
        ? `its listing was whole ${ms(times.allNotes.p50 - times.firstNotes.p50)} ms later`
        : 'its listing was already whole, so this shows a shorter flight and not progressive drawing';
    return `${ms(times.drawnAfterText.p50)} ms against ${ms(production.p50)} ms at ${int(size.notes)} notes (${early})`;
  });
  if (first) {
    lines.push(
      `- **The production map draws a vault only when its whole listing has arrived,** because its layout would move every note with each page. The prototype puts the first page's notes on the map when they arrive, and paints them once its camera is close enough to draw discs (it flies to the vault, then zooms in). From the vaults being named as text to the first frame that painted a note's disc, in both pages: ${first} (p50, cold; prototype first). The two pages are not compared from the navigation, because the prototype has no app shell to load.`,
    );
  }
  const slow = each((size) => {
    const listing = size.scenarios.write?.listing;
    const after = listing?.afterWrite;
    if (!listing?.pageMs || !after || after.firstPageMs === null) return null;
    const until =
      after.recoveredAfterMs === null
        ? 'and had not recovered when the benchmark stopped waiting'
        : `and answers were as quick as before ${ms(after.recoveredAfterMs)} ms after the write`;
    return `at ${int(size.notes)} notes the first page after a write took ${ms(after.firstPageMs)} ms against ${ms(listing.pageMs.p50)} ms before, ${until}`;
  });
  if (slow) {
    lines.push(`- **A write slows the next readers for a while:** ${slow}.`);
  }
  const expired = each((size) => {
    const concurrent = size.scenarios.concurrent;
    if (!concurrent?.withWriter || !concurrent.readersOnly) return null;
    return `at ${int(size.notes)} notes ${outcomes(concurrent.withWriter.outcomes)} of ${String(concurrent.withWriter.loads)} loads (without the writer: ${outcomes(concurrent.readersOnly.outcomes)})`;
  });
  if (expired) {
    const some = sizes.find((size) => size.scenarios.concurrent?.writtenTo !== undefined);
    lines.push(
      `- **Any write to any readable vault expires every listing in flight.** With an assistant writing to \`${some?.scenarios.concurrent?.writtenTo ?? 'another vault'}\`, a vault the pages were not listing: ${expired}. The page lists again once and then gives up. A listing that takes longer than the time between two writes cannot finish, in production or in the prototype: the cursor's scope is every readable note.`,
    );
  }
  const moved = each((size) => {
    const first = size.scenarios.write?.moved?.sortsFirst;
    const arrival = size.scenarios.write?.pageByPage;
    if (!first || !arrival) return null;
    const open = size.scenarios.write?.prototype?.moved;
    return `at ${int(size.notes)} notes one new note moved ${int(first.production.moved)} of ${int(first.production.compared)} drawn notes in the production layout (${open ? `${int(open.moved)} of ${int(open.compared)} in the open prototype page, ` : ''}${int(first.prototypeReloaded.moved)} in the prototype's layout after a reload), and drawing page by page would have moved ${int(arrival.production.movedAtLeastOnce)} of the ${int(arrival.production.drawnBefore)} drawn before the last page (prototype: ${int(arrival.prototype.movedAtLeastOnce)})`;
  });
  if (moved) {
    lines.push(
      `- **The production layout places notes by rank,** so a note that sorts early moves the notes after it: ${moved}.`,
    );
  }
  const raster = each((size) => {
    const stages = size.scenarios.profile?.stages ?? [];
    // The most notes the page can hold of this vault.
    const held = Math.max(
      0,
      ...stages.map((s) => s.notes).filter((count) => count <= results.options.memoryCap),
    );
    const at = stages.filter((s) => s.notes === held && s.stage.includes('titles and edges'));
    const recorded = at.find((s) => s.stage.startsWith('frame planned and painted'));
    const drawn = at.find((s) => s.stage.startsWith('frame planned, painted and drawn'));
    if (!recorded || !drawn) return null;
    return `with ${int(drawn.out)} of ${int(held)} held notes in view on a ${int(size.notes)}-note root, ${ms(recorded.ms)} ms on the engine's clock and ${ms(drawn.ms)} ms once the browser has drawn it`;
  });
  if (raster) {
    // The engine keeps a picture to move while the camera moves only after a frame
    // whose plan and paint took more than 8 ms (engine.ts, SLOW_FRAME_MS), and drops it
    // when the page hands it new inputs.
    let ran = 0;
    let painted = 0;
    // Null when a level does not say (results written before the benchmark counted it).
    let kept: AfterSlow | null = { slow: 0, reused: 0, afterUpdate: 0, other: 0 };
    for (const size of sizes) {
      for (const level of size.scenarios.frames?.levels ?? []) {
        ran += level.interval?.n ?? 0;
        painted += level.paintedInterval?.n ?? 0;
        if (!level.afterSlow) kept = null;
        else if (kept) {
          kept.slow += level.afterSlow.slow;
          kept.reused += level.afterSlow.reused;
          kept.afterUpdate += level.afterSlow.afterUpdate;
          kept.other += level.afterSlow.other;
        }
      }
    }
    const times = (count: number) => (count === 1 ? 'once' : `${int(count)} times`);
    const followed = !kept
      ? ''
      : kept.slow === 0
        ? ' No frame of the drives or of the rests between them took more than 8 ms to plan and paint, so it kept no picture.'
        : ` ${kept.slow === 1 ? 'One frame' : `${int(kept.slow)} frames`} of the drives and of the rests between them took more than 8 ms to plan and paint. The frame after was a moved picture ${times(kept.reused)}. It was painted afresh ${times(kept.afterUpdate)} with new inputs from the page in between, and new inputs drop the kept picture (\`update\` in \`engine.ts\`; the canvas hands them over with every render of the page, and the page renders when the engine reports a new whole percent of zoom or other vaults in view). It was painted afresh ${times(kept.other)} without them, or no frame followed: the engine also paints afresh when the camera has come to rest, the picture is older than 200 ms, the zoom has since doubled or halved, a pulse is on the map, or the canvas was resized or its theme or motion setting changed.`;
    const reuse =
      ran > 0
        ? ` While the camera moves the engine may move its last picture instead of painting, and it keeps a picture for that only after a frame that took more than 8 ms to plan and paint, a part of the script the same clock times: in the drives of the frame table it painted ${int(painted)} of ${int(ran)} frames afresh.${followed}`
        : '';
    lines.push(
      `- **The engine's frame clock stops before the browser draws.** One frame with titles and edges, the camera on the middle of the island: ${raster}. The frame probe (\`?perf\`) therefore reads far under what such a frame costs; the frame table's times to the browser's next frame hold the drawing too.${reuse} This browser draws in software, so a machine with a GPU will draw faster.`,
    );
  }
  return lines;
}

function header(results: Results): string[] {
  const { machine, options, binary } = results;
  const ui =
    binary?.servesCheckoutUi === true
      ? "the page it serves is the build in this checkout's `ui/dist`"
      : binary?.servesCheckoutUi === false
        ? "the page it serves is NOT the build in this checkout's `ui/dist`"
        : "whether the page it serves is the build in this checkout's `ui/dist` was not checked";
  return [
    '# Atlas benchmark results',
    '',
    'Written by `write-report.mjs` from `results.json`; `README.md` says what each number means and how to run it again. Times are in milliseconds, as p50 / p95 unless a column says otherwise. With fewer than 20 samples the p95 is the slowest sample.',
    '',
    `- Revision of the checkout the benchmark ran from: \`${results.revision.commit}\`${results.revision.dirty ? ', with uncommitted changes' : ''}`,
    binary
      ? `- Server: \`${binary.version}\`, the binary the run was given (sha256 \`${binary.sha256.slice(0, 16)}\`, built ${binary.built}); ${ui}. Neither the binary nor that build names the revision it was made from.`
      : '- Server: not recorded',
    `- Browser: ${results.browser}, ${options.viewport}`,
    `- Machine: ${machine.cpu}, ${String(machine.cores)} cores, ${String(machine.memoryGb)} GB memory, ${machine.os}`,
    `- Load average when the run began: ${machine.loadAverage.map((n) => n.toFixed(1)).join(', ')}. Other work on the machine slows every number here.`,
    `- Run: ${results.date}. A page load is timed on ${String(options.samples)} cold samples (a new server process and a new browser profile each) and ${String(options.warm)} warm samples (the same server and profile, reloaded). Other measures say how many samples they have; a figure that stands alone was measured once.`,
    `- Roots: ${results.sizes.map((size) => `${int(size.notes)} notes`).join(', ')}${results.sizes.some((size) => size.notes >= 100_000) ? '' : '. The opt-in root of 100,000 notes (`--with-100k`) was not part of this run'}`,
    `- The page keeps at most ${int(options.memoryCap)} notes in memory (\`MEMORY_CAP\`)`,
    '',
  ];
}

function seeds(results: Results): string[] {
  return [
    '## Seeded roots',
    '',
    "Synthetic, the same for a given size (`seed-plan.ts`): four vaults with notes and the assistant's own empty one, nine top folders in the largest, four lines to a note, every line sourced.",
    '',
    ...table(
      [
        'Notes',
        'Lines',
        'Largest vault',
        'Files',
        'Vault bytes',
        'Index bytes',
        'Files written',
        'Indexed (`sync`)',
      ],
      results.sizes.map((size) => [
        int(size.notes),
        int(size.lines),
        `${size.bigVault.id}, ${int(size.bigVault.notes)}`,
        int(size.seed.files),
        bytes(size.seed.vaultBytes),
        bytes(size.seed.indexBytes),
        `${ms(size.seed.writeMs)} ms`,
        `${ms(size.seed.syncMs)} ms`,
      ]),
    ),
  ];
}

function opening(results: Results): string[] {
  const rows: string[][] = [];
  for (const size of results.sizes) {
    for (const state of ['cold', 'warm'] as const) {
      const times = size.scenarios.open?.[state];
      if (!times) continue;
      rows.push([int(size.notes), state, pair(times.shell), pair(times.text), pair(times.fit)]);
    }
  }
  const links: string[][] = [];
  for (const size of results.sizes) {
    for (const state of ['cold', 'warm'] as const) {
      const times = size.scenarios.link?.[state];
      if (!times) continue;
      links.push([
        int(size.notes),
        state,
        pair(times.text),
        pair(times.panel),
        `${pair(times.answersBeforePanel)} (${steady(times.requestsBeforePanel)})`,
        pair(times.settled),
        steady(times.requests),
        steady(times.bytes, bytes),
        int(size.scenarios.link?.held ?? 0),
      ]);
    }
  }
  return [
    '## Opening the Atlas',
    '',
    'The fit view: every vault as an island, no notes asked for.',
    '',
    ...table(['Notes', 'State', 'Shell painted', 'Vaults listed as text', 'Map drawn'], rows),
    ...(rows.length
      ? [
          "“Map drawn” is the end of the script of the first frame the map painted with the vaults, the engine's clock. The two columns before it are times after the browser's paint, a later clock, so it can read lower than they do.",
          '',
        ]
      : []),
    "A link to a note (`/atlas?vault=…&note=…`): the vault's notes are listed, the map flies to the note, its panel opens. With the note framed the map then lists the other vaults in view, until it settles; the requests and bytes are those of the whole load, as the median of the samples with their range when they differ. “Note panel shown” is a time after the browser's paint; “Map settled” is the end of a frame's script, an earlier clock, so on a root where nothing else is listed it can read lower than the panel.",
    '',
    ...table(
      [
        'Notes',
        'State',
        'Vaults listed as text',
        'Note panel shown',
        'Of that, waiting for `/api/graph` (requests)',
        'Map settled',
        'Requests in all',
        'Transferred in all',
        'Notes held',
      ],
      links,
    ),
  ];
}

function switching(results: Results): string[] {
  const rows: string[][] = [];
  const said: string[] = [];
  for (const size of results.sizes) {
    const scenario = size.scenarios.switch;
    if (!scenario?.first || !scenario.repeat) continue;
    const first = (at: number) => {
      const step = scenario.first?.[at];
      if (!step) return 'n/a';
      return `${ms(step.ms)} (${String(step.requests)} ${step.requests === 1 ? 'request' : 'requests'})`;
    };
    rows.push([
      int(size.notes),
      first(0),
      first(1),
      pair(scenario.repeat.ms),
      pair(scenario.repeat.engineMs),
      String(scenario.repeat.ms?.n ?? 0),
      int(scenario.repeat.requests?.max ?? 0),
      int(scenario.heldAfter ?? 0),
    ]);
    for (const [vault, row] of Object.entries(scenario.rows ?? {})) {
      if (row !== null) said.push(`- ${int(size.notes)} notes, the row of \`${vault}\`: "${row}"`);
    }
    for (const notice of scenario.truncation?.notices ?? []) {
      said.push(`- ${int(size.notes)} notes, a notice: "${notice}"`);
    }
  }
  return [
    '## Repeated scope switches',
    '',
    `From the fit view, the largest vault's row in the tree is focused, then the second largest's, and so on in turn. A switch is timed from the input to the first frame that planned and painted the new focus and came after the last answer. Two clocks are given: the start of the browser's next frame after that one, by when its picture was made, which is what the spec's ${String(BUDGETS.interaction)} ms "to the next paint" is held against; and the end of the frame's script, the engine's own clock. The camera's flight to the vault goes on after that frame and is not timed. A first focus lists the vault and is measured once. A repeated switch asks for nothing, so it is the cost of one update of the map; where the cap left a vault no room, the switch to it shows its island and no notes.`,
    '',
    ...table(
      [
        'Notes',
        'First focus, largest vault',
        'First focus, second vault',
        'Repeated switch',
        "Repeated switch, engine's clock",
        'Switches',
        'Most requests in a repeat',
        'Notes held by the page at the end',
      ],
      rows,
    ),
    ...(said.length > 0
      ? ['What the page said after the switches, in the tree and in its notices:', '', ...said, '']
      : []),
  ];
}

function frames(results: Results): string[] {
  const rows: string[][] = [];
  for (const size of results.sizes) {
    for (const level of size.scenarios.frames?.levels ?? []) {
      rows.push([
        int(size.notes),
        level.label,
        `${level.swept[0].toFixed(2)} to ${level.swept[1].toFixed(2)}`,
        int(level.held),
        int(level.discs),
        pair(level.all),
        ms(level.all?.max),
        ms(level.crisp?.max),
        `${pair(level.dragInterval)} (${String(level.dragInterval?.n ?? 0)})`,
        `${pair(level.zoomInterval)} (${String(level.zoomInterval?.n ?? 0)})`,
        ms(level.interval?.max),
      ]);
    }
  }
  return [
    '## Frames while the camera moves',
    '',
    `Dragging and zooming at each level of detail. Each level starts from the fit view, wheeled to a zoom that leaves room inside the level (the first level stays as far out as the camera goes, or at 0.20 on a small world). The camera is dragged there and back, then zoomed in by a factor of 1.62 and back out; the run fails if the zoom leaves the level. The Zoom column gives the zooms it went between, and the next the most discs one frame painted. The zoom is driven from inside the page with a wheel step on every frame, so that a slow frame delays the next; the drag is driven from outside the page, about one step in three frames, so its frames do not follow each other so closely. The engine's clock is the time a frame's script took: planning and painting the scene, then copying the picture if the engine keeps it, and telling the page of a new view. The slowest script is beside it, and the slowest plan and paint alone, which is what the engine's rule for keeping a picture (more than 8 ms) goes by. A frame's whole cost is taken from its start to when the browser's next frame ran, for every frame the engine ran while the camera was driven (the engine's frames at rest after each leg, and browser frames in which the map did nothing, are not counted); the number of frames is in brackets. That holds the browser's drawing, and whatever else the page did between the two frames, such as its own render when the engine reports a new zoom: the benchmark does not tell these apart. The budget is ${String(BUDGETS.frame)} ms on the frames of both drives together, and a p95 within ${String(FRAME_SLACK)} ms of it is not listed as over.`,
    '',
    ...table(
      [
        'Notes',
        'Level',
        'Zoom',
        'Notes held',
        'Most discs in a frame',
        "Engine's clock: the script",
        'The script, slowest',
        'Its plan and paint, slowest',
        'A frame while dragging, to the next (frames)',
        'A frame while zooming, to the next (frames)',
        'Longest',
      ],
      rows,
    ),
  ];
}

function moves(d: Displacement): string {
  return `${int(d.moved)} of ${int(d.compared)} (p95 ${ms(d.p95)}, most ${ms(d.max)} px)`;
}

function writing(results: Results): string[] {
  const rows: string[][] = [];
  const layout: string[][] = [];
  const arrivals: string[][] = [];
  for (const size of results.sizes) {
    const write = size.scenarios.write;
    if (!write?.listing || !write.openPage) continue;
    const after = write.listing.afterWrite;
    rows.push([
      int(size.notes),
      pair(write.writeMs),
      pair(write.listing.pageMs),
      `${pair(write.listing.steadyMs)} (the overview and ${String(write.listing.pages)} pages)`,
      ms(after.firstPageMs),
      after.recoveredAfterMs === null ? 'not within 60 s' : `${ms(after.recoveredAfterMs)} ms`,
      write.openPage.shownWithoutReload ? 'yes' : 'no',
      ms(write.openPage.reloadPanelMs),
      write.prototype ? `${ms(write.prototype.shownAfterMs)} ms` : 'n/a',
      write.prototype ? moves(write.prototype.moved) : 'n/a',
    ]);
    for (const [name, moved] of [
      ['sorts first in its folder', write.moved?.sortsFirst],
      ['sorts last in the vault', write.moved?.sortsLast],
    ] as const) {
      if (!moved) continue;
      // A note past the cap is in neither listing: there is nothing to compare.
      const drawn = moved.production.added > 0;
      layout.push([
        int(size.notes),
        name,
        drawn ? moves(moved.production) : 'not drawn: the note is past the cap',
        drawn ? moves(moved.prototypeReloaded) : 'not drawn: the note is past the cap',
      ]);
    }
    for (const [name, arrival] of [
      ['production', write.pageByPage?.production],
      ['prototype', write.pageByPage?.prototype],
    ] as const) {
      if (!arrival) continue;
      arrivals.push([
        int(size.notes),
        name,
        String(arrival.steps + 1),
        `${int(arrival.movedAtLeastOnce)} of ${int(arrival.drawnBefore)}`,
        arrival.worstStep ? moves(arrival.worstStep) : 'none',
      ]);
    }
  }
  const limits: string[] = [];
  for (const size of results.sizes) {
    const grown = size.scenarios.write?.outgrown;
    if (!grown) continue;
    const what = `- ${int(size.notes)} notes: \`${grown.folder}\` had ${int(grown.notesBefore)} notes and room for ${int(grown.capacityBefore)}; ${grown.writes === 1 ? 'one more note takes' : `${int(grown.writes)} more notes take`} it to room for ${int(grown.capacityAfter)}.`;
    limits.push(
      grown.moved
        ? `${what} Once written, ${moves(grown.moved)} of the notes drawn before were somewhere else.`
        : `${what} That is more than the benchmark writes, so this root has no figure.`,
    );
  }
  return [
    '## One new write',
    '',
    `An assistant's persistent MCP session appends one new note to the largest vault while a page is open on it. The write column has two samples (two notes); the listing columns have ${String(results.options.samples)} listings from the benchmark's own process; the other columns were measured once. The prototype's columns are read from its open page: when the map held the new note, and how far the notes it had already drawn moved.`,
    '',
    ...table(
      [
        'Notes',
        'The write',
        'One page of the listing, before',
        'The vault listed up to the cap, before',
        'First page after the write',
        'As quick as before again after',
        'Open page shows the write unasked',
        'Reload until the note panel',
        'Prototype shows it after (2 s poll)',
        'Prototype: notes moved in the open page',
      ],
      rows,
    ),
    "Where the notes that were drawn before the write are once it is drawn: how many moved more than half a pixel, and how far. These two columns are computed from the server's listings before and after the write with each page's own layout code, not read from a page: the production page shows a write only after a reload, and a reloaded prototype starts with no memory of where its notes were. Each row is one write. The note that sorts last went to the vault's last folder. What the production layout moves for such a note depends on where its one new place falls: in another folder's part of the island it moves the folders after that one, as a note that sorts last in an earlier folder does.",
    '',
    ...table(
      [
        'Notes',
        'The new note',
        'Production layout, after a reload',
        'Prototype layout, after a reload',
      ],
      layout,
    ),
    "What drawing the listing page by page does to notes already drawn, in each layout, from the listing's own pages (the production page does not draw page by page; this is why). The notes of the last page are not counted: nothing came after them.",
    '',
    ...table(
      [
        'Notes',
        'Layout',
        'Pages',
        'Notes moved at least once, of those drawn before the last page',
        'The page that moved the most',
      ],
      arrivals,
    ),
    "The stable layout's limit: a folder that outgrows the room kept for it is laid out again, and its island with it. The benchmark writes to the folder nearest that point until it is past it. Computed from the listings before and after with the prototype's layout code, as a page left open (with its memory of where its notes were).",
    '',
    ...(limits.length > 0 ? limits : ['Not measured in this run.']),
    '',
  ];
}

function concurrent(results: Results): string[] {
  const rows: string[][] = [];
  const writers: string[][] = [];
  for (const size of results.sizes) {
    const scenario = size.scenarios.concurrent;
    if (!scenario?.readersOnly) continue;
    const phase = (name: string, p: Phase) => {
      rows.push([
        int(size.notes),
        name,
        'production',
        String(p.loads),
        outcomes(p.outcomes),
        pair(p.panel),
        pair(p.settled),
        counts(p.requests),
      ]);
    };
    phase('readers only', scenario.readersOnly);
    if (scenario.withWriter) phase('with the writer', scenario.withWriter);
    if (scenario.prototype) {
      rows.push([
        int(size.notes),
        'with the writer',
        'prototype, one page alone',
        String(scenario.prototype.loads),
        outcomes(scenario.prototype.outcomes),
        `first notes ${pair(scenario.prototype.firstNotes)}`,
        pair(scenario.prototype.ready),
        `started again ${counts(scenario.prototype.restarts)} times`,
      ]);
    }
    if (scenario.writer) {
      writers.push([
        int(size.notes),
        String(scenario.writer.writes),
        String(scenario.writer.refused),
        pair(scenario.writer.ms),
        ms(scenario.writer.ms?.max),
      ]);
    }
  }
  const some = results.sizes.find((size) => size.scenarios.concurrent?.clients !== undefined);
  const clients = some?.scenarios.concurrent?.clients ?? results.options.clients;
  return [
    '## Persistent clients and concurrent edits',
    '',
    `${String(clients)} pages stay open on a note of the largest vault and reload it ${String(results.options.samples)} times each, all at once; then again while an assistant's persistent session writes a new note to another vault every ${int(results.options.writeEveryMs)} ms. The prototype's row is not the same condition: one prototype page, loaded ${String(results.options.samples)} times after the production pages have finished, alone, under the same stream of writes. A load is complete when the vault was listed in one pass, restarted when the page listed it again from the start, failed when the page said the listing was refused, and stale when the prototype stopped listing and kept what it had.`,
    '',
    ...table(
      [
        'Notes',
        'Phase',
        'Page',
        'Loads',
        'Outcomes',
        'Note panel shown',
        'Settled',
        'Graph requests per load',
      ],
      rows,
    ),
    ...table(['Notes', 'Writes', 'Refused', 'Write time', 'Slowest'], writers),
  ];
}

function profile(results: Results): string[] {
  const out: string[] = [
    '## Rendering profile',
    '',
    "Read-only: the production functions, called in a browser on the largest vault's real listing (up to three times the cap, to show what lifting it would cost), with nothing else on the page and the camera on the middle of the island. Each figure is the mean, in milliseconds, of a stage's runs after one unmeasured run; it is run at least three times, and again until its runs have taken 40 ms together. Beside each frame is the number of notes it drew. “Planned and painted” stops the clock when the frame's script ends, as the engine's own clock does, and the browser is then made to finish the drawing off the clock, so no run pays for another's. “Drawn by the browser” reads one pixel back before the clock stops, which makes the browser finish drawing on the clock.",
    '',
  ];
  let any = false;
  for (const size of results.sizes) {
    const scenario = size.scenarios.profile;
    if (!scenario?.stages) continue;
    any = true;
    const sizes = [...new Set(scenario.stages.map((s) => s.notes))].sort((a, b) => a - b);
    const names = [...new Set(scenario.stages.map((s) => s.stage))];
    out.push(
      `Root of ${int(size.notes)} notes; \`${scenario.vault ?? ''}\`, ${int(scenario.notes ?? 0)} notes listed in ${String(scenario.pages ?? 0)} pages (${pair(scenario.pageMs)} ms a page).`,
      '',
      ...table(
        ['Stage', ...sizes.map((count) => `${int(count)} notes`)],
        names.map((name) => [
          name,
          ...sizes.map((count) => {
            const stage = scenario.stages?.find((s) => s.stage === name && s.notes === count);
            if (!stage) return 'n/a';
            return name.startsWith('frame')
              ? `${ms(stage.ms)} (${int(stage.out)} drawn)`
              : ms(stage.ms);
          }),
        ]),
      ),
    );
  }
  if (!any) out.push('Not measured in this run.', '');
  return out;
}

function prototype(results: Results): string[] {
  const rows: string[][] = [];
  for (const size of results.sizes) {
    for (const state of ['cold', 'warm'] as const) {
      const times = size.scenarios.prototype?.[state];
      if (!times) continue;
      rows.push([
        int(size.notes),
        state,
        pair(times.text),
        pair(times.firstHeld),
        `${pair(times.firstNotes)} (${steady(times.firstDiscs)})`,
        pair(times.allNotes),
        pair(times.drawnAfterText),
        pair(size.scenarios.link?.[state]?.drawnAfterText),
        steady(times.requests),
        int(size.scenarios.prototype?.held ?? 0),
        size.scenarios.prototype?.rows
          ? `${int(size.scenarios.prototype.rows.inDocument)} of ${int(size.scenarios.prototype.rows.listed)}`
          : 'n/a',
      ]);
    }
  }
  return [
    '## The progressive prototype',
    '',
    "The isolated page of `progressive/`, opened on the largest vault of the same root and the same server. Its times from the navigation are not comparable with the production page's: it has no app shell to load. “First notes held” is when the page first had notes, which its text list names from then on. “First notes painted” ends with the first frame that painted a note's disc, with the number of discs in that frame: the prototype flies to the vault and then zooms in until discs are drawn, so on a large island this comes well after the notes arrived. The two “after the text” columns are comparable: from the vaults being named as text to the first frame that painted a note's disc, in the prototype and in the production page opened on a note's link (which puts a vault on the map only when its listing is whole).",
    '',
    ...table(
      [
        'Notes',
        'State',
        'Vaults listed as text',
        'First notes held',
        'First notes painted (discs)',
        'Whole listing held',
        'First notes painted, after the text',
        'Production: first notes painted, after the text',
        'Requests',
        'Notes held',
        'Text rows in the document',
      ],
      rows,
    ),
  ];
}

/** The whole report, as Markdown. */
export function renderReport(results: Results, baseline?: Results): string {
  const found = regressions(results, baseline);
  const section = (title: string, intro: string, items: string[], none: string) => [
    `## ${title}`,
    '',
    intro,
    '',
    ...(items.length > 0 ? items : [none]),
    '',
  ];
  const kinds: Array<[Regression['kind'], string]> = [
    ['budget', 'Over a budget of the design spec (section 12)'],
    ['growth', 'Slower on a larger root than on the smallest'],
    ['baseline', 'Slower than the older run'],
  ];
  const regress: string[] = [];
  for (const [kind, title] of kinds) {
    const mine = found.filter((r) => r.kind === kind);
    if (kind === 'baseline' && !baseline) continue;
    regress.push(`### ${title}`, '');
    if (mine.length === 0) regress.push('None.', '');
    else regress.push(...mine.map((r) => `- ${int(r.notes)} notes. ${r.text}`), '');
  }
  if (!baseline) {
    regress.push(
      'No older run was given to compare with (`write-report.mjs --baseline <results.json>`): this is the first.',
      '',
    );
  }
  const failed = failures(results);
  return [
    ...header(results),
    ...(failed.length > 0 ? ['## Scenarios that did not finish', '', ...failed, ''] : []),
    '## Regressions',
    '',
    `The spec's budgets are stated for 1,000 notes; larger roots are held to the same figures here, because the page holds at most ${int(results.options.memoryCap)} notes whatever the root's size. A measure counts as grown when its p95 is more than ${String(GROWN)} times, and ${String(GROWN_BY_MS)} ms over, the smallest root's.`,
    '',
    ...regress,
    ...section(
      'Visible truncation',
      'What the page leaves out or leaves old, and what it says about it.',
      truncations(results),
      'None seen.',
    ),
    ...section(
      'Bottlenecks',
      'Where the time goes, from the tables below.',
      bottlenecks(results),
      'Not enough was measured in this run to say.',
    ),
    ...seeds(results),
    ...opening(results),
    ...switching(results),
    ...frames(results),
    ...writing(results),
    ...concurrent(results),
    ...profile(results),
    ...prototype(results),
  ].join('\n');
}
