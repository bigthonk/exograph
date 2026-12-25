// One hosted server, as a team would share it: alice and bob each signed in with a
// credential of their own, and alice's assistant writing through MCP over HTTP with a
// third. Alice's browser reaches the server over a wire that can be cut; the assistant
// and the reader that asks the index do not.

import { existsSync, rmSync } from 'node:fs';
import { join } from 'node:path';

import { type BrowserContext, type Page, type Request, expect } from '@playwright/test';

import {
  HttpAgent,
  UiServer,
  answered,
  issue,
  makeFixtureRoot,
  removeRoot,
  startHosted,
} from '../support/exograph.ts';
import { open, test } from '../support/test.ts';
import { Recorder } from './recorder.ts';
import { Wire } from './wire.ts';

export const VAULT = 'person/alice';
export const AGENT = 'agent:alice-assistant';
/** The chain of every write here: the assistant, for alice. */
export const CHAIN = ['person:alice', AGENT];
/** A note of the vault fixture (support/vaults.ts), and the source its line cites. */
export const EXISTING = { note: 'vendors.md', title: 'Alice vendors' } as const;
export const SOURCE = 'Vendor call 2026-12-04';

/** How long a write may take to show: the page reads for 15 seconds after one. */
export const SHOWN = { timeout: 30_000 };
/** Between two askings of the index. */
const ASK_MS = 10;
/** What stands for the error code of a route the server does not have. */
const UNSUPPORTED = 'unsupported';

interface Refusal {
  error?: { code?: string; message?: string };
}

/**
 * The error code of a refused call. A tool that finds nothing says `not_found`, as a route
 * that is not there does, so those are told apart by the words, or by there being no code.
 */
function refusal(status: number, body?: Refusal): string {
  const { code, message } = body?.error ?? {};
  const absent = status === 404 && (!code || message?.startsWith('no API route'));
  return absent || status === 405 || status === 501 ? UNSUPPORTED : (code ?? 'no code');
}

/** The page reads again for this long after a write's event (ui/src/live/changes.ts). */
const READINGS_MS = 15_000;
/** With no call open for so long, a reading is over, and shown. */
const QUIET_MS = 500;

/** What came of a `note_append`, in ms on this machine's clock. */
export interface Written {
  sentAt: number;
  answeredAt: number;
  /** When a reader of `GET /api/activity` was first answered with the write. */
  indexedAt: number;
  /** When that reader last asked without being answered with it, or `sentAt`. */
  notBefore: number;
  write: string;
  lines: string[];
}

export interface ActivityWrite {
  write_id: string;
  note: string;
  vault: string;
  author: { actor: string; chain: string[]; id: string; identity_trust: string };
  lines: Array<{ line_id: string; text: string }>;
}

export interface RecordedCall {
  seq: number;
  tool: string;
}

/** A person's two open views. Neither may be loaded again while a journey watches it. */
export interface Views {
  activity: Recorder;
  atlas: Recorder;
  /** Waits until each view was answered in the last reading that follows a write it was told of. */
  read: () => Promise<void>;
  /** Fails when a view was loaded again since it was opened. */
  stayed: () => void;
}

function result(message: unknown): Record<string, unknown> {
  expect(answered(message), JSON.stringify(message)).toBe(true);
  return (message as { result: { structuredContent: Record<string, unknown> } }).result
    .structuredContent;
}

export class HostedMemory {
  readonly root: string;
  private readonly tokens: { alice: string; bob: string; agent: string };
  /** The server itself, for the reader that asks the index. */
  alice!: UiServer;
  bob!: UiServer;
  private agent!: HttpAgent;
  wire!: Wire;
  /** The writes the index had listed before the next one. */
  private known = new Set<string>();
  private readonly routes: Array<Promise<string>> = [];

  private constructor(root: string) {
    this.root = root;
    this.tokens = {
      alice: issue(root, 'person:alice'),
      bob: issue(root, 'person:bob'),
      agent: issue(root, AGENT, 'person:alice'),
    };
  }

  /** Runs `journey` on a root and a server of its own, and takes both away after it. */
  static async run(
    name: string,
    journey: (memory: HostedMemory) => Promise<void>,
    atlasNotes = 24,
  ): Promise<void> {
    const root = makeFixtureRoot(name, { atlasNotes });
    let memory: HostedMemory | undefined;
    try {
      memory = new HostedMemory(root);
      await memory.serve();
      memory.wire = await Wire.to(memory.alice.origin);
      memory.known = new Set((await memory.activity()).map((write) => write.write_id));
      await journey(memory);
      const unsupported = (await memory.answers()).filter((route) => route.endsWith(UNSUPPORTED));
      expect(unsupported, 'routes a hosted server does not have').toEqual([]);
    } finally {
      // Said on a failure too, when it matters which route answered what.
      const answers = (await memory?.answers()) ?? [];
      test.info().annotations.push({ type: 'routes', description: answers.join('; ') });
      await memory?.stop();
      removeRoot(root);
    }
  }

  private async serve(): Promise<void> {
    const { child, origin } = await startHosted(this.root);
    this.alice = new UiServer(child, origin, this.tokens.alice, 'person:alice');
    this.bob = new UiServer(child, origin, this.tokens.bob, 'person:bob');
    this.agent = new HttpAgent(origin, this.tokens.agent);
    await this.agent.initialize();
  }

  private async stop(): Promise<void> {
    // A field is unset when starting failed before it.
    await (this.wire as Wire | undefined)?.close();
    await (this.alice as UiServer | undefined)?.stop();
  }

  /**
   * Stops the server, deletes its index, and starts another on the same root, with a new
   * MCP session. The wire has to be cut first and mended to `alice.origin` after. Returns
   * when the new server was started.
   */
  async restartCold(): Promise<number> {
    await this.alice.stop();
    const index = join(this.root, 'index');
    rmSync(index, { recursive: true });
    expect(existsSync(index), 'nothing is left of the index').toBe(false);
    const startedAt = Date.now();
    await this.serve();
    return startedAt;
  }

  /** Bob's own assistant, in an HTTP session of its own. */
  async bobsAgent(): Promise<HttpAgent> {
    const agent = new HttpAgent(this.bob.origin, issue(this.root, 'agent:bob-assistant'));
    await agent.initialize();
    return agent;
  }

  /** `GET /api/<route>` for `person`; what came of it is among the `answers`. */
  async get(
    route: string,
    { person = this.alice, query = {} }: { person?: UiServer; query?: Record<string, string> } = {},
  ): Promise<{ status: number; body: unknown }> {
    const path = `/api/${route}`;
    const response = await fetch(
      `${person.origin}${path}?${new URLSearchParams(query).toString()}`,
      {
        headers: { authorization: `Bearer ${person.token}` },
      },
    );
    const { status } = response;
    const text = await response.text();
    let body: unknown;
    try {
      body = JSON.parse(text);
    } catch {
      body = undefined;
    }
    const said = `GET ${path} ${status}${response.ok ? '' : ` ${refusal(status, body as Refusal)}`}`;
    this.routes.push(Promise.resolve(said));
    if (response.ok) expect(body, `${said}: ${text}`).toBeDefined();
    return { status, body };
  }

  /** Alice's assistant calls `tool` in its own HTTP session; the answer has to be good. */
  async call(tool: string, args: object): Promise<Record<string, unknown>> {
    return result(await this.agent.call(tool, args));
  }

  /**
   * Alice's assistant appends to a note of `vault`, while a reader asks the index for it:
   * the index may have the write before the writer has its answer.
   */
  async append(args: object): Promise<Written> {
    const sentAt = Date.now();
    const [answer, seen] = await Promise.all([
      this.call('note_append', { vault: VAULT, ...args }).then((written) => ({
        ...(written as { write_id: string; written: Array<{ line_id: string }> }),
        at: Date.now(),
      })),
      this.nextWrite(sentAt),
    ]);
    expect(seen.write, 'the index listed this write').toBe(answer.write_id);
    this.known.add(seen.write);
    return {
      sentAt,
      answeredAt: answer.at,
      indexedAt: seen.at,
      notBefore: seen.notBefore,
      write: answer.write_id,
      lines: answer.written.map((line) => line.line_id),
    };
  }

  /** Asks the index until it lists a write it did not list before. */
  private async nextWrite(from: number) {
    for (let notBefore = from; ;) {
      const askedAt = Date.now();
      // While an index is being built, the original says so and the rewrite answers later.
      const { status, body } = await this.get('activity');
      const building = (body as { error?: { code: string } }).error?.code === 'not_indexed';
      if (!building) expect(status, `GET /api/activity: ${JSON.stringify(body)}`).toBe(200);
      const { writes: listed = [] } = body as { writes?: ActivityWrite[] };
      const fresh = listed.find((write) => !this.known.has(write.write_id));
      if (fresh) return { write: fresh.write_id, at: Date.now(), notBefore };
      if (Date.now() > from + SHOWN.timeout) throw new Error('the index never listed the write');
      notBefore = askedAt;
      await new Promise((resolve) => setTimeout(resolve, ASK_MS));
    }
  }

  /** The checksum of a note, as the assistant reads it before it appends to one. */
  async checksum(note: string, vault = VAULT): Promise<string> {
    const { loc } = (await this.call('read', { vault, note })) as { loc: { checksum: string } };
    return loc.checksum;
  }

  /** The whole answer of `GET /api/<route>`, which has to be a good one. */
  async answer(route: string, person: UiServer, query: Record<string, string> = {}) {
    const { status, body } = await this.get(route, { person, query });
    expect(status, `GET /api/${route}: ${JSON.stringify(body)}`).toBe(200);
    return body;
  }

  /** The writes `GET /api/activity` lists for a person, newest first. */
  async activity(person = this.alice): Promise<ActivityWrite[]> {
    return ((await this.answer('activity', person)) as { writes: ActivityWrite[] }).writes;
  }

  /** Every kind of `/api` answer the views and the readers here got: route, status, error code. */
  async answers(): Promise<string[]> {
    return [...new Set(await Promise.all(this.routes))].sort();
  }

  /** Every call the server recorded that alice may see, her own included, newest first. */
  async calls(): Promise<RecordedCall[]> {
    const body = await this.answer('trace', this.alice, { own: '1', limit: '1000' });
    return (body as { events: RecordedCall[] }).events;
  }

  /** Puts every `/api` answer that `page` gets from now on among the `answers`. */
  account(page: Page): void {
    page.on('response', (response) => {
      const { pathname } = new URL(response.url());
      if (!pathname.startsWith('/api/')) return;
      const route = `${response.request().method()} ${pathname} ${response.status()}`;
      this.routes.push(
        response.ok()
          ? Promise.resolve(route)
          : response.json().then(
              (body: Refusal) => `${route} ${refusal(response.status(), body)}`,
              () => `${route} ${refusal(response.status())}`,
            ),
      );
    });
  }

  /** Alice, in a browser at the far end of the wire. */
  aliceByWire(): UiServer {
    return new UiServer(this.alice.child, this.wire.origin, this.tokens.alice, 'person:alice');
  }

  /**
   * Opens Activity and Atlas for `person` in two tabs of `context`, the vaults of `expand`
   * open on the map, and waits for both live streams.
   */
  async openViews(
    context: BrowserContext,
    person: UiServer,
    { live = true, expand = [VAULT] }: { live?: boolean; expand?: string[] } = {},
  ): Promise<Views> {
    let loads = 0;
    const read: Array<() => Promise<void>> = [];
    const view = async (path: string, route: string) => {
      const page = await context.newPage();
      // The page's requests that are under way, and when the answered readings were asked for.
      const underWay = new Map<Request, number>();
      const readings: number[] = [];
      let last = 0;
      const pathOf = (request: Request) => new URL(request.url()).pathname;
      page.on('request', (request) => {
        const path = pathOf(request);
        if (path.startsWith('/api/') && path !== '/api/events') underWay.set(request, Date.now());
      });
      page.on('requestfailed', (request) => {
        if (underWay.delete(request)) last = Date.now();
      });
      page.on('requestfinished', (request) => {
        const at = underWay.get(request);
        if (underWay.delete(request)) last = Date.now();
        if (at !== undefined && pathOf(request) === route) readings.push(at);
      });
      this.account(page);
      const recorder = await Recorder.on(page);
      await open(page, person, path);
      read.push(async () => {
        // The first telling of each write counts: a repeated one changes nothing.
        const told = new Map<string, number>();
        for (const { at, id, data } of (await recorder.read()).frames)
          if (data.includes('"write":{') && !told.has(id)) told.set(id, at);
        expect(told.size, 'writes this view was told of').toBeGreaterThan(0);
        const due = Math.max(...told.values()) + READINGS_MS;
        await expect
          .poll(
            () => {
              // One reading may take several requests, and what came is on the page a little
              // after it.
              const quiet = underWay.size === 0 && Date.now() - last > QUIET_MS;
              return [readings.some((at) => at >= due), quiet];
            },
            { ...SHOWN, message: `the last reading of ${route} was answered, and no call is open` },
          )
          .toEqual([true, true]);
      });
      return recorder;
    };
    const activity = await view('/activity', '/api/activity');
    const atlas = await view(live ? '/atlas?live=1' : '/atlas', '/api/graph');
    for (const vault of expand) {
      const row = tree(atlas.page)
        .getByRole('treeitem', { name: `${vault}, ` })
        .first();
      // By keyboard: the page may still be settling, and a row that moves between the press and
      // the release of a mouse button is focused and not opened.
      await row.press('ArrowRight');
      await expect(row).toHaveAttribute('aria-expanded', 'true');
      // Its first folder or note is listed right under it.
      await expect(row.locator('xpath=following-sibling::*[1]')).toHaveAttribute('aria-level', '2');
    }
    for (const recorder of [activity, atlas]) {
      const { page } = recorder;
      await expect(page.locator('[data-trace-drawer]')).not.toContainText('Connecting');
      // The drawer is ready once the history is there; the stream itself comes after it.
      await expect
        .poll(async () => (await recorder.read()).streams.length, SHOWN)
        .toBeGreaterThan(0);
      page.on('load', () => {
        loads += 1;
      });
    }
    return {
      activity,
      atlas,
      read: async () => {
        await Promise.all(read.map((wait) => wait()));
      },
      stayed: () => {
        expect(loads, 'a view was loaded again').toBe(0);
      },
    };
  }
}

/** The map's list of what it holds. */
export function tree(page: Page) {
  return page.getByRole('tree', { name: 'Vaults you can read' });
}

/** The rows of Activity. */
export function writes(page: Page) {
  return page.getByRole('list', { name: 'Agent writes' }).getByRole('article');
}

/**
 * Activity's row of the assistant's write to `note`. It names the assistant and the person it
 * wrote for, and nobody else: each as a whole name, where a longer one would hold it as well.
 */
export async function assistantsRow(page: Page, note: string) {
  const row = page.getByRole('article', { name: `${AGENT} wrote to ${note}`, exact: true });
  await expect(row).toHaveCount(1);
  await expect(row.getByText('alice-assistant', { exact: true })).toBeVisible();
  const beneficiary = row.getByText(/^for /);
  await expect(beneficiary).toHaveText(['for alice']);
  await expect(beneficiary).toBeVisible();
  return row;
}

/** The open trace drawer's steps that appended to a note. */
export function appendSteps(page: Page) {
  return page.getByRole('log', { name: 'Live trace' }).getByRole('button', { name: 'note_append' });
}

/** Opens the trace drawer, which says when the live connection is lost. */
export async function openDrawer(page: Page): Promise<void> {
  await page.locator('[data-trace-drawer] button').first().click();
  await expect(page.locator('[data-trace-drawer="open"]')).toBeVisible();
}

/**
 * Waits until the map has painted no pulse and no growth for a second, and the server has
 * recorded no call for as long. What is painted after that is the next event's.
 */
export async function atRest(memory: HostedMemory, atlas: Recorder): Promise<void> {
  let calls: unknown[] = [];
  await expect(async () => {
    const before = calls;
    const { pulses, growth } = await atlas.read(Date.now() - 1000);
    calls = await memory.calls();
    expect([pulses.length, growth.length, calls]).toEqual([0, 0, before]);
  }).toPass({ ...SHOWN, intervals: [1000] });
}

/**
 * Waits until both views were answered in every reading that follows the writes they were told
 * of, and the map is at rest. A reading still due from an earlier write would show a later one
 * as well, is a call that nobody made now, and may take away what an earlier one brought.
 */
export async function readingsOver(memory: HostedMemory, views: Views): Promise<void> {
  await views.read();
  await atRest(memory, views.atlas);
  await views.read();
}
