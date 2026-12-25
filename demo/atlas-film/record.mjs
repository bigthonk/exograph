// Records the Atlas film: the real UI on a disposable copy of an invented root, stepped
// frame by frame. See README.md.
//
//   node demo/atlas-film/record.mjs --binary PATH [--out DIR] [--fps N] [--framing NAME]...
//                                   [--from DIR] [--ffmpeg PATH]

import { execFileSync, spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { createRequire } from 'node:module';
import { join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';

import { captions, still, timeline, transcript } from './story.mjs';

const HERE = import.meta.dirname;
const REPO = resolve(HERE, '../..');

/** What each framing shows: the film's size, the picture's part of it, and the app behind it. */
export const FRAMINGS = {
  landscape: {
    size: { width: 1920, height: 1080 },
    picture: { width: 1360, height: 1080 },
    view: { width: 756, height: 600 },
    map: 756,
    lines: 560,
    scale: 2,
  },
  vertical: {
    size: { width: 1080, height: 1920 },
    picture: { width: 1080, height: 1200 },
    // The film starts in a narrow window. Before the note opens, the window grows to the
    // width where the note leaves the map room beside it. The camera shows part of that.
    opens: { window: { width: 584, height: 1000 }, view: { width: 552, height: 613 } },
    view: { width: 872, height: 660 },
    map: 552,
    lines: 344,
    scale: 3,
  },
};
/** Where the window starts, before it is fitted to the view. */
const WINDOW = { width: 1400, height: 1000 };
/** How fast the camera closes in on what it should show: most of the way in half a second. */
const CAMERA_RATE = 5;
const POINTER_S = 0.7;
/** Closer than this, the map leaves out links between groups (drawFrame in ui/src/atlas/render.ts). */
const LINKS_ZOOM = 1.15;

const ease = (t) => t * t * (3 - 2 * t);
const clamp = (t) => Math.max(0, Math.min(1, t));
const mix = (a, b, t) => a + (b - a) * t;
const sha256 = (data) => createHash('sha256').update(data).digest('hex');

/** The film of one framing: the app's page, the page that sets it beside its caption, and the clock. */
class Film {
  constructor({ browser, support, story, scenes, framing, fps, reduced, sink }) {
    Object.assign(this, { browser, support, story, scenes, framing, fps, reduced, sink });
    this.shape = FRAMINGS[framing];
    this.pending = new Set();
    this.problems = [];
    this.clock = 0;
    this.pointer = null;
  }

  async open(root) {
    const { support, story, shape } = this;
    this.server = await support.startUi(root, story.viewer);
    this.agent = await support.StdioAgent.start(root, story.write.as, story.viewer);
    this.context = await this.browser.newContext({
      viewport: shape.opens?.window ?? WINDOW,
      deviceScaleFactor: shape.scale,
      reducedMotion: this.reduced ? 'reduce' : 'no-preference',
      colorScheme: 'light',
      locale: 'en-US',
      timezoneId: 'UTC',
      serviceWorkers: 'block',
    });
    // What the film needs is on the page by then, or never: the film's clock stands.
    this.context.setDefaultTimeout(10_000);
    const app = (this.app = await this.context.newPage());
    app.on('request', (request) => {
      const { origin, pathname } = new URL(request.url());
      if (origin !== this.server.origin) this.problems.push(`a request to ${origin}`);
      if (pathname.startsWith('/api/') && pathname !== '/api/events') this.pending.add(request);
    });
    for (const done of ['requestfinished', 'requestfailed']) {
      app.on(done, (request) => this.pending.delete(request));
    }
    app.on('pageerror', (error) => this.problems.push(`page error: ${error.message}`));

    await app.clock.install();
    await app.goto(this.server.link('/atlas?live=1'));
    await app
      .getByText(`${story.notes} of ${story.notes} notes loaded`)
      .waitFor({ state: 'attached' });
    // The trace bar says so once the stream of calls is open: a call before then is not painted.
    await app.getByText('No calls yet').first().waitFor({ state: 'attached' });
    await this.fitView(shape.opens?.view ?? shape.view);
    await app.clock.pauseAt(await app.evaluate(() => Date.now() + 1000));
    await app.getByRole('button', { name: 'Fit the atlas' }).click();
    for (let i = 0; i < 30; i++) await this.step(50);
    await app.evaluate(() =>
      document.querySelector('.atlas-stage').scrollIntoView({ block: 'center', inline: 'center' }),
    );

    this.stage = await this.browser.newPage({ viewport: shape.size });
    await this.stage.setContent(readFileSync(join(HERE, 'stage.html'), 'utf8'));
    await this.stage.evaluate(
      ([framing, label]) => {
        document.body.className = framing;
        document.getElementById('label').textContent = label;
      },
      [this.framing, story.label],
    );
  }

  /** Sizes the window until the map and the note beside it take exactly the view. */
  async fitView(wanted) {
    const { app } = this;
    for (let i = 0; i < 20; i++) {
      // The page hears of its new size with the browser's next frame, which keeps real time.
      await new Promise((done) => setTimeout(done, 50));
      await this.settle();
      const { view } = await this.measure();
      const { width, height } = app.viewportSize();
      const next = {
        width: Math.round(width + wanted.width - view.width),
        height: Math.round(height + wanted.height - view.height),
      };
      if (next.width === width && next.height === height) return;
      await app.setViewportSize(next);
    }
    throw new Error(`${this.framing}: the window does not settle on the view's size`);
  }

  /** Widens the window, and keeps the map where it is in the picture. */
  async widen() {
    const before = (await this.measure()).map;
    await this.app.setViewportSize(WINDOW);
    await this.fitView(this.shape.view);
    const { map } = await this.measure();
    if (!this.camera) return;
    this.camera.x += map.x + map.width / 2 - (before.x + before.width / 2);
    this.camera.y += map.y + map.height / 2 - (before.y + before.height / 2);
  }

  /** Where the map, the note beside it and the lines in focus are, in the window. */
  async measure(target) {
    const seen = await this.app.evaluate(() => {
      const box = (element) => {
        if (!element) return null;
        const { x, y, width, height } = element.getBoundingClientRect();
        return { x, y, width, height };
      };
      const stage = box(document.querySelector('.atlas-stage'));
      const side = box(document.getElementById('atlas-side-panel'));
      // The note's own graph takes the part of the map that the note leaves free.
      const graph = document.querySelector('.local-graph');
      const map = box(document.querySelector('[data-testid="atlas-canvas"]').parentElement);
      if (graph) map.width -= parseFloat(getComputedStyle(graph).paddingRight);
      const view = { ...stage, x: stage.x + side.width, width: stage.width - side.width };
      const scroller = document.querySelector(
        'aside[aria-labelledby="atlas-note-title"] .overflow-y-auto',
      );
      return { view, map, lines: box(scroller) };
    });
    return { ...seen, target: target ? await target.first().boundingBox() : null };
  }

  /**
   * Where the map draws each note, and which notes it joins. The canvas has no other names
   * for them, so this asks the map's engine through React's own record of the component.
   */
  async drawn() {
    const map = await this.app.evaluate((closest) => {
      const canvas = document.querySelector('[data-testid="atlas-canvas"]');
      const { x, y } = canvas.getBoundingClientRect();
      const key = Object.keys(canvas).find((name) => name.startsWith('__reactFiber$'));
      for (let fiber = canvas[key]; fiber; fiber = fiber.return) {
        for (let hook = fiber.memoizedState; hook?.next !== undefined; hook = hook.next) {
          const engine = hook.memoizedState?.current;
          if (typeof engine?.project !== 'function') continue;
          const { notes, edges } = engine.inputs.scene;
          return {
            notes: [...notes.values()].map((note) => {
              const at = engine.project(note);
              return { title: note.note.title, at: { x: x + at.x, y: y + at.y } };
            }),
            links: edges
              .filter((edge) => edge.toNote)
              .map(({ from, toNote }) => ({
                name: `${from.note.title} > ${toNote.note.title}`,
                drawn: from.folder === toNote.folder || engine.camera.zoom <= closest,
              })),
          };
        }
      }
      return null;
    }, LINKS_ZOOM);
    if (!map) throw new Error('the map has no engine to ask: has AtlasCanvas changed?');
    return map;
  }

  async onMap(title) {
    const note = (await this.drawn()).notes.find((n) => n.title === title);
    if (!note) throw new Error(`the map does not draw ${title}`);
    return note.at;
  }

  async centre(locator) {
    const box = await locator.boundingBox();
    if (!box) throw new Error(`${this.framing}: nothing to press for ${locator}`);
    return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  }

  /** Presses what is on screen at the action's place, and nothing that covers it. */
  async press(action) {
    const at = await this.placeOf(action);
    if (action.on) {
      const reached = await action.on.evaluate(
        (element, { x, y }) => element.contains(document.elementFromPoint(x, y)),
        at,
      );
      if (!reached) throw new Error(`something covers ${action.on}`);
    }
    await this.app.mouse.move(at.x, at.y);
    await this.app.mouse.down();
    await this.app.mouse.up();
  }

  placeOf(action) {
    return action.on ? this.centre(action.on) : this.onMap(action.note);
  }

  /** Scrolls the note's lines, a little each frame, until the one to read is in their middle. */
  async scroll(target) {
    const { lines, target: box } = await this.measure(target);
    if (!lines || !box) return;
    // A tall one from its top.
    const height = Math.min(box.height, lines.height - 32);
    const away = box.y + height / 2 - (lines.y + lines.height / 2);
    if (Math.abs(away) < 1) return;
    if (!this.pointer) await this.app.mouse.move(lines.x + 8, lines.y + lines.height / 2);
    const part = this.reduced ? 1 : 1 - Math.exp(-CAMERA_RATE / this.fps);
    await this.app.mouse.wheel(0, away * part);
  }

  /** Waits, in real time, until every answer the page asked for is in and drawn. */
  async settle() {
    for (let quiet = 0; quiet < 2;) {
      const until = Date.now() + 30_000;
      while (this.pending.size > 0) {
        if (Date.now() > until) throw new Error(`${this.framing}: the server does not answer`);
        await new Promise((done) => setImmediate(done));
        quiet = 0;
      }
      await this.app.evaluate(
        () =>
          new Promise((done) => {
            const channel = new MessageChannel();
            channel.port1.onmessage = () => done();
            channel.port2.postMessage(0);
          }),
      );
      quiet = this.pending.size > 0 ? 0 : quiet + 1;
    }
  }

  /** Moves the page's time on: its clock, and the CSS animations, which have their own. */
  async step(ms) {
    await this.settle();
    await this.app.clock.runFor(ms);
    await this.app.evaluate((passed) => {
      const held = (window.__film ??= new WeakSet());
      for (const animation of document.getAnimations()) {
        if (!held.has(animation)) {
          held.add(animation);
          animation.pause();
          animation.currentTime = 0;
        }
        const end = animation.effect?.getComputedTiming().endTime ?? 0;
        const next = Number(animation.currentTime ?? 0) + passed;
        if (next >= Number(end)) animation.finish();
        else animation.currentTime = next;
      }
    }, ms);
    await this.settle();
  }

  /**
   * The assistant reads, then writes through its own MCP server. The film's clock stands
   * until the index holds the new link, so that wait is not in the film.
   */
  async write() {
    const { story, support, server, agent } = this;
    const call = async (tool, args) => {
      const answer = await agent.call(tool, args);
      if (!support.answered(answer)) throw new Error(`${tool} failed: ${JSON.stringify(answer)}`);
      return JSON.parse(answer.result.content[0].text);
    };
    for (const note of story.write.reads) await call('read', { vault: story.vault, note });
    const to = { vault: story.vault, note: story.write.to };
    const { loc } = await call('read', to);
    await call('note_append', { ...to, expected_checksum: loc.checksum, ...story.write.adds });
    const until = Date.now() + 20_000;
    const links = { ...to, kind: ['relation'], direction: 'out' };
    for (;;) {
      const { status, body } = await server.api('links', links);
      if (status === 200 && body.edges.some((edge) => edge.to.note === story.decision.path)) break;
      if (Date.now() > until) throw new Error('the index did not take the new link in');
      await new Promise((done) => setTimeout(done, 200));
    }
    // The events of these calls reach the page over its open stream.
    await this.app.getByText('note_append').first().waitFor({ state: 'attached' });
  }

  /** What happens in each scene, `at` seconds into it, and what must be on screen at its end. */
  script() {
    const { app, story } = this;
    const { decision } = story;
    const panel = app.locator('aside[aria-labelledby="atlas-note-title"]');
    const focus = app.getByRole('region', { name: 'Decision focus' });
    const graph = app.getByRole('region', { name: 'Selected note connections' });
    const thursday = panel.getByRole('option').filter({ hasText: decision.replaced });
    const facts = focus.locator('.bg-surface-2 > .bg-surface');
    const source = focus.getByRole('button', { name: decision.source });
    const link = `${story.write.title} > ${decision.note}`;
    return {
      overview: { shot: 'map', does: [], apart: link },
      link: {
        shot: 'map',
        does: [{ at: 0.4, run: () => this.write() }],
        joined: link,
        // While the map still names who added it.
        still: 2,
      },
      focus: {
        shot: 'map',
        does: [
          ...(this.shape.opens ? [{ at: 0, run: () => this.widen() }] : []),
          { at: 1.1, note: decision.note },
        ],
        shown: [graph.getByText(story.write.title, { exact: true })],
        is: [panel.getByRole('heading', { name: decision.note })],
      },
      evidence: {
        shot: 'lines',
        does: [
          { at: 1.7, on: thursday },
          { at: 4, on: source.last() },
        ],
        // What is read: the old line, then the one that replaced it with its source.
        reads: (seconds) => (seconds < 2.1 ? thursday : facts.last()),
        shown: [facts.last().getByText(decision.current), focus.getByText(decision.evidence)],
        is: [facts.first().getByText(decision.replaced), focus.getByText('Replaced by')],
      },
      return: {
        shot: 'map',
        does: [{ at: 1.3, on: app.getByRole('button', { name: 'All groups' }) }],
        is: [app.getByText(`${story.vault} · ${story.notes} notes`, { exact: true })],
        joined: link,
        gone: [panel, graph],
      },
    };
  }

  /** The part of the window a shot shows: `width` of it, around the map or the lines read. */
  frameOf(seen) {
    const { shape, shot } = this;
    const { view, map, lines, target } = seen;
    const width = Math.min(shot === 'map' ? shape.map : shape.lines, view.width);
    const height = (width * shape.picture.height) / shape.picture.width;
    const middle = (box) => ({ x: box.x + box.width / 2, y: box.y + box.height / 2 });
    let centre = middle(width === view.width ? view : map);
    // The bar over the map is in the picture when its whole width is.
    const top = shot === 'map' && map.width > width + 1 ? map.y : view.y;
    if (shot === 'lines' && lines) {
      centre = { x: middle(lines).x, y: middle(target ?? lines).y };
    }
    // Never past the edges of the picture taken.
    const within = (at, half, from, to) => Math.max(from + half, Math.min(at, to - half));
    return {
      x: within(centre.x, width / 2, view.x, view.x + view.width),
      y: within(centre.y, height / 2, top, view.y + view.height),
      width,
    };
  }

  /** The app as it is now, and what goes round it. Only this holds up the film's clock. */
  async shoot(scene, seen) {
    const aim = this.frameOf(seen);
    const part = this.camera && !this.reduced ? 1 - Math.exp(-CAMERA_RATE / this.fps) : 1;
    const camera = Object.fromEntries(
      Object.keys(aim).map((k) => [k, part === 1 ? aim[k] : mix(this.camera[k], aim[k], part)]),
    );
    this.camera = camera;
    const { view } = seen;
    const { width, height } = this.app.viewportSize();
    if (view.x < 0 || view.y < 0 || view.x + view.width > width || view.y + view.height > height) {
      throw new Error(`the window cuts the view: ${JSON.stringify({ view, width, height })}`);
    }
    const shot = await this.app.screenshot({ type: 'jpeg', quality: 95, clip: view });
    const { picture } = this.shape;
    return {
      shot,
      around: { view, camera, pointer: this.pointer, picture, caption: scene.caption },
    };
  }

  /** The picture of the film: the shot, framed, with the pointer and the caption. */
  async compose({ shot, around }, type) {
    const same = JSON.stringify(around);
    if (
      this.composed?.type === type &&
      this.composed.same === same &&
      this.composed.shot.equals(shot)
    ) {
      return this.composed.picture;
    }
    await this.stage.evaluate(
      async ({ url, view, camera, picture, pointer, caption }) => {
        const image = document.querySelector('#app img');
        image.src = url;
        await image.decode();
        const zoom = picture.width / camera.width;
        const place = (x, y) => [
          picture.width / 2 + (x - camera.x) * zoom,
          picture.height / 2 + (y - camera.y) * zoom,
        ];
        const [left, top] = place(view.x, view.y);
        image.style.width = `${view.width}px`;
        image.style.transform = `translate(${left}px, ${top}px) scale(${zoom})`;
        const dot = document.getElementById('pointer');
        dot.style.opacity = pointer?.opacity ?? 0;
        if (pointer) {
          const [x, y] = place(pointer.x, pointer.y);
          dot.style.left = `${x}px`;
          dot.style.top = `${y}px`;
          dot.style.transform = `scale(${pointer.size})`;
        }
        document.getElementById('caption').textContent = caption;
      },
      { url: `data:image/jpeg;base64,${shot.toString('base64')}`, ...around },
    );
    const picture = await this.stage.screenshot(type === 'png' ? { type } : { type, quality: 100 });
    this.composed = { shot, same, type, picture };
    return picture;
  }

  /** Moves the pointer towards the next press, and lets it fade after one. */
  async point(does, seconds) {
    const next = does.find((d) => !d.run && !d.done && seconds >= d.at - POINTER_S);
    if (next) {
      const to = await this.placeOf(next);
      next.from ??= this.pointer ?? { x: to.x + 70, y: to.y + 90 };
      const t = ease(clamp((seconds - (next.at - POINTER_S)) / POINTER_S));
      this.pointer = {
        x: mix(next.from.x, to.x, t),
        y: mix(next.from.y, to.y, t),
        opacity: Math.min(1, t * 2),
        size: 1,
      };
      await this.app.mouse.move(this.pointer.x, this.pointer.y);
      return;
    }
    const pressed = does.findLast((d) => !d.run && d.done);
    if (!this.pointer || !pressed) return;
    const since = seconds - pressed.at;
    if (since > 0.6) {
      this.pointer = null;
      return;
    }
    this.pointer = {
      ...this.pointer,
      size: 1 - 0.3 * Math.sin(Math.PI * clamp(since / 0.3)),
      opacity: clamp((0.6 - since) / 0.3),
    };
  }

  frames() {
    return Math.round(this.scenes.at(-1).end * this.fps);
  }

  async run() {
    const script = this.script();
    const total = this.frames();
    for (let f = 0, i = 0; f < total; f++) {
      const now = f / this.fps;
      if (now >= this.scenes[i].end - 1e-9) i += 1;
      const scene = this.scenes[i];
      const { shot, does, reads, still, ...ends } = script[scene.id];
      this.shot = shot;
      const seconds = now - scene.start;
      const due = does.filter((action) => !action.done && seconds >= action.at - 1e-9);
      for (const action of due) {
        if (!action.run) continue;
        action.done = true;
        await action.run();
      }
      await this.point(does, seconds);
      for (const action of due) {
        if (action.run) continue;
        action.done = true;
        await this.press(action);
      }
      const target = reads?.(seconds);
      if (target) await this.scroll(target);
      const until = Math.round(((f + 1) * 1000) / this.fps);
      await this.step(until - this.clock);
      this.clock = until;
      const last = f + 1 === total || (f + 1) / this.fps >= scene.end - 1e-9;
      const pose = still === undefined ? last : Math.round((scene.start + still) * this.fps) === f;
      const seen = await this.measure(target);
      await this.sink({ film: this, scene, index: i, seen, last, pose });
      if (last) {
        if (!does.every((action) => action.done)) throw new Error(`${scene.id} is cut short`);
        await this.check(scene, seen, ends);
      }
    }
    if (this.problems.length > 0) throw new Error(`${this.framing}: ${this.problems.join('; ')}`);
  }

  /**
   * A scene is only in the film when the app shows what its caption says: `shown` is whole
   * in the picture, `is` is on the page, and `gone` is not. The map draws the link `joined`,
   * and does not yet draw `apart`.
   */
  async check(scene, seen, { shown = [], is = [], gone = [], joined, apart }) {
    // Where the camera is, or in stills would be, at the scene's end.
    const { x, y, width } = this.reduced ? this.frameOf(seen) : this.camera;
    const height = (width * this.shape.picture.height) / this.shape.picture.width;
    for (const locator of shown) {
      // The words themselves: the element may be as wide as its column.
      const box = await locator.first().evaluate((element) => {
        const range = document.createRange();
        range.selectNodeContents(element);
        const { x, y, width, height } = range.getBoundingClientRect();
        return { x, y, width, height };
      });
      const holds = (part) =>
        box.width > 0 &&
        box.x >= part.x - 1 &&
        box.y >= part.y - 1 &&
        box.x + box.width <= part.x + part.width + 1 &&
        box.y + box.height <= part.y + part.height + 1;
      const camera = { x: x - width / 2, y: y - height / 2, width, height };
      // Lines scrolled out of the note are in the camera's part of the window, but not drawn.
      const inside = holds(camera) && (this.shot !== 'lines' || (seen.lines && holds(seen.lines)));
      if (!inside) {
        const places = JSON.stringify({ box, camera, lines: seen.lines });
        throw new Error(`${scene.id}: not in the picture: ${locator} ${places}`);
      }
    }
    for (const locator of is) {
      if (!(await locator.count())) throw new Error(`${scene.id}: not on the page: ${locator}`);
    }
    for (const locator of gone) {
      if (await locator.count()) throw new Error(`${scene.id}: still on the page: ${locator}`);
    }
    const { links } = await this.drawn();
    const link = (name) => links.find((l) => l.name === name);
    if (joined && !link(joined)?.drawn) throw new Error(`${scene.id}: does not draw ${joined}`);
    if (apart && link(apart)) throw new Error(`${scene.id}: already linked: ${apart}`);
    const spill = await this.stage.evaluate(() => {
      const box = document.getElementById('words');
      return box.scrollHeight > box.clientHeight || box.scrollWidth > box.clientWidth;
    });
    if (spill) throw new Error(`${scene.id}: the caption does not fit`);
  }

  /** Closes everything, also when a part of it does not close well, and returns the first error. */
  async close() {
    const closed = await Promise.allSettled([
      this.context?.close(),
      this.stage?.close(),
      this.agent?.stop(),
      this.server?.stop(),
    ]);
    return closed.find(({ status }) => status === 'rejected')?.reason;
  }
}

/** Playwright's own small FFmpeg, which writes WebM, beside the browser it installed. */
function bundledFfmpeg(chromium) {
  const cache = /^(.*)[\\/]chromium[^\\/]*-\d+[\\/]/.exec(chromium.executablePath())?.[1];
  const revision = (folder) => Number(folder.split('-')[1]);
  const [newest] = (cache && existsSync(cache) ? readdirSync(cache) : [])
    .filter((folder) => /^ffmpeg-\d+$/.test(folder))
    .sort((a, b) => revision(b) - revision(a));
  const file =
    newest && readdirSync(join(cache, newest)).find((name) => name.startsWith('ffmpeg-'));
  if (file) return join(cache, newest, file);
  throw new Error(
    'no FFmpeg beside Playwright’s browsers: run `npx playwright install ffmpeg` in ui/',
  );
}

function encoder(ffmpeg, bundled, fps, file) {
  const codec = bundled
    ? '-c:v libvpx-vp9 -deadline good -cpu-used 4 -row-mt 1 -crf 24 -b:v 0'
    : '-c:v libx264 -preset medium -crf 18 -movflags +faststart';
  // The pictures are JPEG, with their own range and matrix. Players expect those of video.
  // Without the flags the conversion rounds white to a pale green.
  const colors =
    '-vf scale=in_range=pc:out_range=tv:in_color_matrix=bt601:out_color_matrix=bt709' +
    ':flags=accurate_rnd+full_chroma_int+full_chroma_inp -pix_fmt yuv420p ' +
    '-color_range tv -colorspace bt709 -color_primaries bt709 -color_trc bt709';
  const args =
    `-v error -y -f image2pipe -c:v mjpeg -framerate ${fps} -i pipe:0 ` +
    `-an -threads 4 ${codec} ${colors}`;
  const child = spawn(ffmpeg, [...args.split(' '), file], { stdio: ['pipe', 'ignore', 'pipe'] });
  let said = '';
  child.stderr.on('data', (data) => (said += data));
  const ended = new Promise((done, fail) => {
    child.on('error', fail);
    child.on('close', (code, signal) =>
      code === 0 ? done() : fail(new Error(`ffmpeg: ${said.trim() || (signal ?? code)}`)),
    );
  });
  ended.catch(() => {});
  child.stdin.on('error', () => {});
  return {
    add: (picture) =>
      child.stdin.write(picture)
        ? undefined
        : Promise.race([new Promise((done) => child.stdin.once('drain', done)), ended]),
    end: () => (child.stdin.end(), ended),
    stop: () => child.kill('SIGKILL'),
  };
}

/** Holds the finished file to what was asked for: its size, its length, and no sound. */
function probe(tool, file, size, seconds) {
  const said = spawnSync(tool, ['-hide_banner', '-i', file], { encoding: 'utf8' }).stderr;
  const [, h, m, s] = /Duration: (\d+):(\d+):([\d.]+)/.exec(said) ?? [];
  const [, width, height] = /Video: .*?\b(\d{3,5})x(\d{3,5})\b/.exec(said) ?? [];
  const lasts = Number(h) * 3600 + Number(m) * 60 + Number(s);
  if (
    Number(width) !== size.width ||
    Number(height) !== size.height ||
    !(Math.abs(lasts - seconds) < 0.1)
  ) {
    throw new Error(
      `${file} is ${width}x${height} for ${lasts} s, not ${size.width}x${size.height} for ${seconds} s`,
    );
  }
  if (/Stream .*Audio:/.test(said)) throw new Error(`${file} has a sound track`);
}

/** The commit this checkout is at, and whether anything in it differs from that commit. */
function revision() {
  const git = (...args) =>
    execFileSync('git', args, {
      cwd: REPO,
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim();
  try {
    return { commit: git('rev-parse', 'HEAD'), changed: git('status', '--porcelain') !== '' };
  } catch {
    return null; // Not a git checkout.
  }
}

/** Films the story in `from`, a folder with a story.json and its root/, and returns film.json. */
export async function record({
  binary,
  out,
  from = HERE,
  fps = 30,
  framings = Object.keys(FRAMINGS),
  ffmpeg,
}) {
  if (!(Number.isInteger(fps) && fps >= 1 && fps <= 60))
    throw new Error('--fps is a whole number, 1 to 60');
  const known = framings.every((framing) => Object.hasOwn(FRAMINGS, framing));
  if (!known || framings.length === 0 || new Set(framings).size < framings.length) {
    throw new Error(`--framing is one of ${Object.keys(FRAMINGS).join(', ')}, each at most once`);
  }
  const story = JSON.parse(readFileSync(join(from, 'story.json'), 'utf8'));
  const scenes = timeline(story);
  if (!statSync(binary, { throwIfNoEntry: false })?.isFile())
    throw new Error(`no binary at ${binary}`);
  const version = execFileSync(binary, ['--version'], { encoding: 'utf8' }).trim();
  const checkout = revision();
  process.env.EXOGRAPH_BIN = resolve(binary);
  // The journeys' own way to start the binary and an assistant (ui/e2e).
  const support = await import(pathToFileURL(join(REPO, 'ui/e2e/support/exograph.ts')).href);
  const { chromium } = createRequire(join(REPO, 'ui/package.json'))('@playwright/test');
  const tool = ffmpeg ?? bundledFfmpeg(chromium);
  if (spawnSync(tool, ['-version']).status !== 0) throw new Error(`${tool} does not run`);
  mkdirSync(out, { recursive: true });
  // Written last: a folder without it holds no finished film.
  for (const name of readdirSync(out)) {
    if (name === 'film.json' || /^failed-.*\.png$/.test(name)) rmSync(join(out, name));
  }
  const browser = await chromium.launch();
  const made = [];
  const save = (name, data) => {
    writeFileSync(join(out, name), data);
    made.push(name);
  };

  const run = async (framing, reduced) => {
    const root = support.tempRoot('atlas-film');
    const remove = () => support.removeRoot(root);
    process.once('exit', remove);
    const video = `atlas-${framing}.${ffmpeg ? 'mp4' : 'webm'}`;
    const encode = reduced ? null : encoder(tool, !ffmpeg, fps, join(out, video));
    // One picture is put together and encoded while the app moves on to the next.
    let busy = Promise.resolve();
    const sink = async ({ film, scene, index, seen, last, pose }) => {
      if (encode) {
        const taken = await film.shoot(scene, seen);
        await busy;
        busy = film.compose(taken, 'jpeg').then(encode.add);
        busy.catch(() => {});
        if (last) await busy;
      } else if (pose) {
        const picture = await film.compose(await film.shoot(scene, seen), 'png');
        save(still(framing, scene, index), picture);
        if (scene.id === story.poster) save(`atlas-${framing}-poster.png`, picture);
      }
    };
    const one = new Film({
      browser,
      support,
      story,
      scenes,
      framing,
      fps: reduced ? 10 : fps,
      reduced,
      sink,
    });
    let error;
    try {
      cpSync(join(from, 'root'), root, { recursive: true });
      support.sync(root);
      await one.open(root);
      try {
        await one.run();
      } catch (error) {
        const at = `${new URL(one.app.url()).pathname}, ${one.clock / 1000} s`;
        const name = `failed-${framing}${reduced ? '-still' : ''}.png`;
        await one.app.screenshot({ path: join(out, name) }).catch(() => {});
        throw new Error(`${framing} (${at}; see ${name}): ${error.message}`);
      }
      if (encode) {
        await encode.end();
        probe(tool, join(out, video), FRAMINGS[framing].size, one.frames() / fps);
        made.push(video);
      }
    } catch (first) {
      error = first;
    }
    encode?.stop();
    const unclosed = await one.close();
    process.removeListener('exit', remove);
    remove();
    if (error ?? unclosed) throw error ?? unclosed;
  };

  try {
    const runs = framings.flatMap((framing) => [run(framing, false), run(framing, true)]);
    const failed = (await Promise.allSettled(runs)).find(({ status }) => status === 'rejected');
    if (failed) throw failed.reason;
    for (const framing of framings) save(`atlas-${framing}.md`, transcript(story, scenes, framing));
    save('atlas.vtt', captions(scenes));
    const files = Object.fromEntries(
      made.sort().map((name) => {
        const data = readFileSync(join(out, name));
        return [name, { bytes: data.length, sha256: sha256(data) }];
      }),
    );
    const film = {
      seconds: scenes.at(-1).end,
      fps,
      sizes: Object.fromEntries(framings.map((framing) => [framing, FRAMINGS[framing].size])),
      checkout,
      binary: { version, sha256: sha256(readFileSync(binary)) },
      browser: browser.version(),
      files,
    };
    writeFileSync(join(out, 'film.json'), `${JSON.stringify(film, null, 2)}\n`);
    return film;
  } finally {
    await browser.close();
  }
}

async function main() {
  const { values } = parseArgs({
    options: {
      binary: { type: 'string' },
      out: { type: 'string', default: join(REPO, 'target/atlas-film') },
      fps: { type: 'string', default: '30' },
      framing: { type: 'string', multiple: true },
      from: { type: 'string', default: HERE },
      ffmpeg: { type: 'string' },
    },
  });
  if (values.ffmpeg === '') throw new Error('--ffmpeg names a program');
  if (!values.binary) throw new Error('--binary names an exograph built with --features ui');
  const started = Date.now();
  const film = await record({
    binary: values.binary,
    out: values.out,
    from: values.from,
    fps: Number(values.fps),
    ...(values.framing && { framings: values.framing }),
    ffmpeg: values.ffmpeg,
  });
  for (const [name, { bytes }] of Object.entries(film.files))
    console.log(`${name}  ${bytes} bytes`);
  console.log(`${film.seconds} s of film in ${Math.round((Date.now() - started) / 1000)} s`);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  // An interrupted run ends through `exit`, which stops its servers and removes its roots.
  for (const [signal, code] of [
    ['SIGINT', 130],
    ['SIGTERM', 143],
  ]) {
    process.once(signal, () => process.exit(code));
  }
  main().catch((error) => {
    console.error(`record.mjs: ${error.message}`);
    process.exitCode = 1;
  });
}
