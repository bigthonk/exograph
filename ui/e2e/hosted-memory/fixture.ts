// One hosted server, as a team would share it: alice and bob each signed in with a
// credential of their own, and alice's assistant writing through MCP over HTTP with a
// third. Alice's browser reaches the server over a wire that can be cut; the assistant
// and the reader that asks the index do not.

import { existsSync, rmSync } from 'node:fs';
import { join } from 'node:path';

import { type BrowserContext, type Page, expect } from '@playwright/test';

import {
  HttpAgent,
  UiServer,
  answered,
  issue,
  makeFixtureRoot,
  removeRoot,
  startHosted,
} from '../support/exograph.ts';
import { open } from '../support/test.ts';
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

/** The answer to a `note_append`, and when the writer had read it. */
export interface Written {
  answeredAt: number;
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

/** A person's two open views. Neither may be loaded again while a journey watches it. */
export interface Views {
  activity: Recorder;
  atlas: Recorder;
  /** Fails when a view was loaded again since it was opened. */
  stayed: () => void;
  /** Every `/api` answer the two views received: `<method> <route> <status>`. */
  routes: () => string[];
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
      await journey(memory);
    } finally {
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

  /** Alice's assistant calls `tool` in its own HTTP session; the answer has to be good. */
  async call(tool: string, args: object): Promise<Record<string, unknown>> {
    return result(await this.agent.call(tool, args));
  }

  /** Alice's assistant appends to a note of `vault`. */
  async append(args: object): Promise<Written> {
    const answer = await this.agent.call('note_append', { vault: VAULT, ...args });
    const answeredAt = Date.now();
    const { write_id, written } = result(answer) as {
      write_id: string;
      written: Array<{ line_id: string }>;
    };
    return { answeredAt, write: write_id, lines: written.map((line) => line.line_id) };
  }

  /** The checksum of a note, as the assistant reads it before it appends to one. */
  async checksum(note: string, vault = VAULT): Promise<string> {
    const { loc } = (await this.call('read', { vault, note })) as { loc: { checksum: string } };
    return loc.checksum;
  }

  /** The writes `GET /api/activity` lists for a person, newest first. */
  async activity(person = this.alice): Promise<ActivityWrite[]> {
    const { status, body } = await person.get('activity');
    expect(status, JSON.stringify(body)).toBe(200);
    return (body as { writes: ActivityWrite[] }).writes;
  }

  /** Asks the index until it lists `written`, and returns when it first did. */
  async indexedAt(written: Written, person = this.alice): Promise<number> {
    const until = Date.now() + SHOWN.timeout;
    for (;;) {
      const writes = await this.activity(person);
      if (writes.some((write) => write.write_id === written.write)) return Date.now();
      if (Date.now() > until) throw new Error('the index never listed the write');
      await new Promise((resolve) => setTimeout(resolve, ASK_MS));
    }
  }

  /**
   * Every call the server recorded that alice may see, her own included, as `<seq> <tool>`,
   * but for the map's own `status`: it asks which repositories there are each time it reads
   * again, up to 15 seconds after a write.
   */
  async calls(): Promise<string[]> {
    const { status, body } = await this.alice.get('trace', { own: '1', limit: '1000' });
    expect(status, JSON.stringify(body)).toBe(200);
    const { events } = body as { events: Array<{ seq: number; tool: string; via?: string }> };
    return events
      .filter(({ tool, via }) => !(tool === 'status' && via === 'ui'))
      .map(({ seq, tool }) => `${seq} ${tool}`);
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
    const routes = new Set<string>();
    const view = async (path: string) => {
      const page = await context.newPage();
      page.on('response', (response) => {
        const { pathname } = new URL(response.url());
        if (!pathname.startsWith('/api/')) return;
        routes.add(`${response.request().method()} ${pathname} ${response.status()}`);
      });
      const recorder = await Recorder.on(page);
      await open(page, person, path);
      return recorder;
    };
    const activity = await view('/activity');
    const atlas = await view(live ? '/atlas?live=1' : '/atlas');
    for (const vault of expand) {
      const row = tree(atlas.page)
        .getByRole('treeitem', { name: `${vault}, ` })
        .first();
      await row.click();
      await expect(row).toHaveAttribute('aria-expanded', 'true');
      // Its first folder or note is listed right under it.
      await expect(row.locator('xpath=following-sibling::*[1]')).toHaveAttribute('aria-level', '2');
    }
    for (const { page } of [activity, atlas]) {
      await expect(page.locator('[data-trace-drawer]')).not.toContainText('Connecting');
      page.on('load', () => {
        loads += 1;
      });
    }
    return {
      activity,
      atlas,
      stayed: () => {
        expect(loads, 'a view was loaded again').toBe(0);
      },
      routes: () => [...routes].sort(),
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
  let calls: string[] = [];
  await expect(async () => {
    const before = calls;
    const { pulses, growth } = await atlas.read(Date.now() - 1000);
    calls = await memory.calls();
    expect([pulses.length, growth.length, calls]).toEqual([0, 0, before]);
  }).toPass({ ...SHOWN, intervals: [1000] });
}
