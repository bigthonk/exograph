// @ts-check
// Draws a scene: cards that are real buttons, over lines in an SVG that is only
// decoration, because each card says in words what the lines show. Wide, it is a plane
// with a camera. Narrow, the same cards stack in reading order and the page scrolls.

import { h, keyed } from './dom.mjs';

import { COLUMN } from './scene.mjs';

/** @import { Node, Scene } from './scene.mjs' */

const SVG = 'http://www.w3.org/2000/svg';
/** The narrowest surface that has room for three columns of cards and the words between. */
const WIDE = 720;
const CARD = 184;
/** Each kind of line, said from its start and from its end. */
const SAYS = {
  replaced: ['Replaced by', 'Replaced'],
  cites: ['Cites', 'Cited by'],
  depends: ['Depends on', 'Needed by'],
  beside: ['In the same note as', 'In the same note as'],
};

export class GraphView {
  /**
   * @param {string} label The name of the list of cards.
   * @param {(item: string) => void} choose
   * @param {{ land: boolean, resized: () => void }} options `land`: draw the vault as an island
   *   behind the notes. `resized`: a new size was laid out, which can hide cards.
   */
  constructor(label, choose, { land, resized }) {
    this.land = land;
    this.choose = choose;
    this.edges = document.createElementNS(SVG, 'svg');
    this.edges.setAttribute('aria-hidden', 'true');
    this.edges.classList.add('edges');
    this.list = h('ul', { class: 'cards', role: 'list', 'aria-label': label });
    this.words = h('div', { class: 'edge-words', 'aria-hidden': 'true' });
    this.el = h('div', { class: 'graph' }, this.edges, this.words, this.list);
    /** @type {{ x: number, y: number, k: number } | null} */
    this.camera = null;
    /** @type {Scene} */
    this.scene = { nodes: [], edges: [], focus: [] };
    this.moving = 0;
    this.list.addEventListener('keydown', (event) => this.arrows(event));
    /** The size it was last laid out for. */
    this.size = '';
    /** @type {Map<string, number>} The height of each card, by key. */
    this.heights = new Map();
    // Its size decides the layout, so it is laid out again when that changes.
    new ResizeObserver(() => {
      if (this.measure() === this.size) return;
      this.layout(false);
      resized();
    }).observe(this.el);
  }

  measure() {
    return `${this.el.clientWidth} by ${this.el.clientHeight}`;
  }

  /** @param {Scene} scene @param {boolean} move Whether the camera may travel. */
  draw(scene, move) {
    this.scene = scene;
    keyed(
      this.list,
      scene.nodes,
      (n) => n.key,
      () =>
        h(
          'li',
          { class: 'card-slot' },
          h('span', { hidden: true }),
          h('button', { type: 'button', class: 'card' }),
        ),
      (li, n) => this.fill(li, n),
    );
    this.layout(move);
  }

  /** @param {HTMLElement} li @param {Node} n */
  fill(li, n) {
    const card = /** @type {HTMLButtonElement} */ (li.lastElementChild);
    card.dataset['item'] = n.item;
    card.dataset['kind'] = n.item.split(':')[0];
    card.className = `card${n.quiet ? ' quiet' : ''}${n.fresh ? ' fresh' : ''}`;
    card.setAttribute('aria-pressed', String(n.chosen));
    const gone = n.item.startsWith('gone:');
    if (gone) card.setAttribute('aria-disabled', 'true');
    else card.removeAttribute('aria-disabled');
    card.onclick = () => {
      if (!gone) this.choose(n.item);
    };
    // The drawn lines in words, for those who do not see them.
    const said = /** @type {HTMLElement} */ (li.firstElementChild);
    said.id = `lines-of-${n.key}`;
    said.textContent = this.scene.edges
      .filter((e) => e.from === n.key || e.to === n.key)
      .map((e) => {
        const [here, there] = e.from === n.key ? [0, e.to] : [1, e.from];
        const node = this.scene.nodes.find((o) => o.key === there);
        const text = node?.text ?? '';
        // A guess is never quoted without saying that it is one, and whose.
        const guess = node?.badge?.state === 'unconfirmed';
        const other = guess
          ? `“${text}” (${node.badge?.word}: ${node.meta}).`
          : `“${text}”${/[.!?…]$/.test(text) ? '' : '.'}`;
        const changes = e.changes ?? 1;
        // Not the next line, so neither replaced the other.
        if (changes > 1) return `${changes} changes ${here === 0 ? 'before' : 'after'} ${other}`;
        return `${SAYS[e.kind][here]} ${other}`;
      })
      .join(' ');
    if (said.textContent) card.setAttribute('aria-describedby', said.id);
    else card.removeAttribute('aria-describedby');
    card.replaceChildren(
      ...[
        n.badge && h('span', { class: `badge ${n.badge.state}` }, n.badge.word),
        n.fresh && h('span', { class: 'badge new' }, 'New'),
        h('span', { class: 'text' }, n.text),
        n.was !== null && h('span', { class: 'was' }, 'Was: ', h('s', {}, n.was)),
        h('span', { class: 'meta' }, n.meta),
      ].filter((c) => c instanceof HTMLElement),
    );
  }

  /** Arrow keys go through the cards in reading order; Tab does too. @param {KeyboardEvent} event */
  arrows(event) {
    // With a modifier the key is the browser's: Alt and Left is Back.
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const by = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[event.key];
    const cards = /** @type {HTMLElement[]} */ ([
      ...this.list.querySelectorAll('li:not([hidden]) > .card'),
    ]);
    const at = cards.indexOf(/** @type {HTMLElement} */ (document.activeElement));
    const to =
      event.key === 'Home' ? 0 : event.key === 'End' ? cards.length - 1 : by ? at + by : -1;
    if (at < 0 || !cards[to]) return;
    event.preventDefault();
    cards[to].focus();
  }

  /** @param {boolean} move */
  layout(move) {
    cancelAnimationFrame(this.moving);
    const width = this.el.clientWidth;
    if (width === 0 || this.scene.nodes.length === 0) {
      this.edges.replaceChildren();
      this.words.replaceChildren();
      return;
    }
    // Stacked cards have margins and the plane has none: count them, or the same window
    // would show one or the other by what it showed before.
    const { marginLeft, marginRight } = getComputedStyle(this.el);
    const room = width + Number.parseFloat(marginLeft) + Number.parseFloat(marginRight);
    const wide = room >= WIDE;
    this.el.classList.toggle('plane', wide);
    if (!wide) {
      this.camera = null;
      this.el.style.removeProperty('min-height');
      this.stack();
      this.size = this.measure();
      return;
    }
    this.el.style.removeProperty('height');
    this.el.style.removeProperty('min-height');
    this.scene.nodes.forEach((n, i) => {
      const li = /** @type {HTMLElement} */ (this.list.children[i]);
      li.hidden = false;
      this.heights.set(n.key, /** @type {HTMLElement} */ (li.lastElementChild).offsetHeight);
    });
    const to = this.fit(this.el.clientWidth, this.el.clientHeight);
    // Taller than its place, it scrolls there.
    if (to.need > this.el.clientHeight) this.el.style.minHeight = `${to.need}px`;
    this.size = this.measure();
    const from = this.camera;
    const ms = move && from ? duration('--duration-slow') : 0;
    if (!from || ms === 0) {
      this.place(to);
      return;
    }
    const start = performance.now();
    const tick = (/** @type {number} */ now) => {
      const t = Math.min(1, (now - start) / ms);
      const e = t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2;
      this.place({
        x: from.x + (to.x - from.x) * e,
        y: from.y + (to.y - from.y) * e,
        k: from.k + (to.k - from.k) * e,
      });
      if (t < 1) this.moving = requestAnimationFrame(tick);
    };
    this.moving = requestAnimationFrame(tick);
  }

  /** The camera that frames the decision and what it touches, or everything. @param {number} width @param {number} height */
  fit(width, height) {
    const { nodes, focus } = this.scene;
    const framed = focus.length > 0 ? nodes.filter((n) => focus.includes(n.key)) : nodes;
    const xs = framed.map((n) => n.x);
    const ys = framed.map((n) => n.y);
    const [left, right] = [Math.min(...xs), Math.max(...xs)];
    const [top, bottom] = [Math.min(...ys), Math.max(...ys)];
    const k = Math.min(
      1.35,
      (width - CARD - 24) / Math.max(1, right - left),
      // A low surface scrolls before the gaps between columns close: lines run there.
      Math.max(0.9, (height - 150) / Math.max(1, bottom - top)),
    );
    const at = this.arrange(k);
    const half = (/** @type {Node} */ n) => (this.heights.get(n.key) ?? 0) / 2;
    const first = Math.min(...framed.map((n) => (at.get(n.key) ?? 0) - half(n)));
    const last = Math.max(...framed.map((n) => (at.get(n.key) ?? 0) + half(n)));
    return { x: (left + right) / 2, y: (first + last) / 2 / k, k, need: last - first + 48 };
  }

  /**
   * How far down each card's middle is, in pixels from the plane's origin. A card keeps its
   * place unless a tall one in its column needs room. Then those above the open decision's
   * row move up, and those below it down, so the row itself stays straight.
   *
   * @param {number} k
   */
  arrange(k) {
    const { nodes, focus } = this.scene;
    const main = nodes.find((n) => n.key.startsWith('main:') && focus.includes(n.key));
    /** @type {Map<string, number>} */
    const at = new Map();
    for (const column of Map.groupBy(nodes, (n) => n.x).values()) {
      const sorted = column.toSorted((a, b) => a.y - b.y);
      const row = main?.y ?? sorted.reduce((sum, n) => sum + n.y, 0) / sorted.length;
      const off = sorted.map((n) => Math.abs(n.y - row));
      const anchor = off.indexOf(Math.min(...off));
      for (const [from, step] of [
        [anchor, 1],
        [anchor, -1],
      ]) {
        for (let i = from ?? 0; sorted[i]; i += step ?? 1) {
          const n = /** @type {Node} */ (sorted[i]);
          const before = i === from ? undefined : sorted[i - (step ?? 1)];
          let y = n.y * k;
          if (before) {
            const room =
              ((this.heights.get(n.key) ?? 0) + (this.heights.get(before.key) ?? 0)) / 2 +
              // Room for a word on the line to a source.
              (/^(source|gone):/.test(n.key) || /^(source|gone):/.test(before.key) ? 40 : 12);
            const next = at.get(before.key) ?? 0;
            y = step === 1 ? Math.max(y, next + room) : Math.min(y, next - room);
          }
          at.set(n.key, y);
        }
      }
    }
    return at;
  }

  /** @param {{ x: number, y: number, k: number }} camera */
  place(camera) {
    this.camera = camera;
    const width = this.el.clientWidth;
    const height = this.el.clientHeight;
    const at = this.arrange(camera.k);
    /** @type {Map<string, Box>} */
    const boxes = new Map();
    this.scene.nodes.forEach((n, i) => {
      const li = /** @type {HTMLElement} */ (this.list.children[i]);
      li.hidden = false;
      const card = /** @type {HTMLElement} */ (li.lastElementChild);
      const x = (n.x - camera.x) * camera.k + width / 2;
      const y = (at.get(n.key) ?? 0) - camera.y * camera.k + height / 2;
      const h2 = card.offsetHeight / 2;
      li.style.transform = `translate(${x - CARD / 2}px, ${y - h2}px)`;
      // A card that is not whole inside the surface is out of view, for every reader.
      li.hidden =
        !this.scene.focus.includes(n.key) &&
        (x - CARD / 2 < 0 || x + CARD / 2 > width || y - h2 < 0 || y + h2 > height);
      if (!li.hidden) boxes.set(n.key, { x, y, w: CARD / 2, h: h2 });
    });
    this.lines(boxes, width, height, camera);
  }

  /** The cards one under another. Of a chosen decision, the change alone: the panel follows. */
  stack() {
    let y = 0;
    const width = this.el.clientWidth;
    /** @type {Map<string, Box>} */
    const boxes = new Map();
    const arrow = this.scene.edges.find((e) => e.kind === 'replaced');
    this.scene.nodes.forEach((n, i) => {
      const li = /** @type {HTMLElement} */ (this.list.children[i]);
      li.hidden = !n.core && this.scene.focus.length > 0;
      if (li.hidden) return;
      li.style.transform = `translate(0, ${y}px)`;
      const card = /** @type {HTMLElement} */ (li.lastElementChild);
      boxes.set(n.key, {
        x: width / 2,
        y: y + card.offsetTop + card.offsetHeight / 2,
        w: card.offsetWidth / 2,
        h: card.offsetHeight / 2,
      });
      y += li.offsetHeight + (n.key === arrow?.from ? 44 : 12);
    });
    this.el.style.height = `${y}px`;
    this.lines(boxes, width, y, null);
  }

  /** @param {Map<string, Box>} boxes @param {number} width @param {number} height @param {{ x: number, y: number, k: number } | null} camera */
  lines(boxes, width, height, camera) {
    this.edges.setAttribute('viewBox', `0 0 ${width} ${height}`);
    /** @type {SVGElement[]} */
    const shapes = [svg('defs', {}, marker('replaced'), marker('depends'))];
    /** @type {HTMLElement[]} */
    const words = [];
    // The gap between two columns holds the words of the lines that cross it.
    const room = camera ? COLUMN * camera.k - CARD : Infinity;
    const write = (
      /** @type {import('./scene.mjs').Edge} */ e,
      /** @type {number} */ x,
      /** @type {number} */ y,
      above = false,
    ) => {
      const word = h('span', { class: `edge-word ${e.kind}` }, e.label);
      word.style.left = `${x}px`;
      word.style.top = `${y}px`;
      if (camera) word.style.maxWidth = `${room - 6}px`;
      // On a level line there is no room for a word but over it.
      word.classList.toggle('above', above);
      words.push(word);
    };
    if (camera && this.land) {
      const xs = this.scene.nodes.map((n) => n.x);
      const ys = this.scene.nodes.map((n) => n.y);
      const at = (/** @type {number} */ v, /** @type {'x' | 'y'} */ axis) =>
        (v - camera[axis]) * camera.k + (axis === 'x' ? width : height) / 2;
      const [x, y] = [at(Math.min(...xs, -265) - 130, 'x'), at(Math.min(...ys, -150) - 80, 'y')];
      const [x2, y2] = [at(Math.max(...xs) + 130, 'x'), at(Math.max(...ys, 215) + 80, 'y')];
      shapes.push(svg('rect', { class: 'land', x, y, width: x2 - x, height: y2 - y, rx: 48 }));
    }
    for (const e of this.scene.edges) {
      const a = boxes.get(e.from);
      const b = boxes.get(e.to);
      if (!a || !b || (!camera && e.kind !== 'replaced')) continue;
      const ends = e.kind === 'replaced' || e.kind === 'depends';
      /** @type {Record<string, string>} */
      const tip = ends ? { 'marker-end': `url(#arrow-${e.kind})` } : {};
      const [p, q] = [border(a, b, 4), border(b, a, 8)];
      const others = [...boxes.values()].filter((c) => c !== a && c !== b);
      if (others.some((c) => crosses(p, q, c))) {
        // Another card is in the way: down the gap beside the column, and in from there.
        const side = b.x < a.x ? -1 : 1;
        const gap = a.x + side * (a.w + room / 2);
        const facing = b.x === a.x ? side : -side;
        const x1 = a.x + side * (a.w + 4);
        const x2 = b.x + facing * (b.w + 8);
        // Off the middle of a card in the next column, where the straight lines arrive.
        const y2 = b.x === a.x ? b.y : b.y + Math.sign(a.y - b.y) * b.h * 0.5;
        const turn = Math.sign(y2 - a.y) * Math.min(20, Math.abs(y2 - a.y) / 2);
        const d = `M${x1} ${a.y}Q${gap} ${a.y} ${gap} ${a.y + turn}V${y2 - turn}Q${gap} ${y2} ${x2} ${y2}`;
        shapes.push(svg('path', { class: `edge ${e.kind}`, d, ...tip }));
        if (this.scene.focus.length === 0) continue;
        write(e, gap, y2 - (y2 - a.y) * 0.2);
        continue;
      }
      shapes.push(
        svg('line', { class: `edge ${e.kind}`, x1: p.x, y1: p.y, x2: q.x, y2: q.y, ...tip }),
      );
      // Beside the line where there is no room on it.
      const flat = Math.abs(p.y - q.y) < 12;
      const tight = !flat && Math.abs(p.x - q.x) > 0 && Math.abs(p.x - q.x) < 110;
      if (this.scene.focus.length === 0) continue;
      write(
        e,
        (p.x + q.x) / 2 + (flat ? 0 : camera ? 0 : 48),
        (p.y + q.y) / 2 - (flat ? 4 : tight ? 20 : 0),
        flat,
      );
    }
    this.edges.replaceChildren(...shapes);
    this.words.replaceChildren(...words);
    this.spread(words, [...boxes.values()]);
  }

  /** Moves a word off the cards and the other words, as little as it can. @param {HTMLElement[]} words @param {Box[]} cards */
  spread(words, cards) {
    /** @type {Box[]} */
    const taken = [...cards];
    for (const word of words) {
      const [w, half] = [word.offsetWidth / 2, word.offsetHeight / 2];
      const x = Number.parseFloat(word.style.left);
      const y = Number.parseFloat(word.style.top) - (word.classList.contains('above') ? half : 0);
      const free = (/** @type {number} */ at) =>
        taken.every((c) => Math.abs(c.x - x) >= c.w + w || Math.abs(c.y - at) >= c.h + half);
      let at = y;
      for (let step = 0; step <= 160 && !free(at); step += 4) {
        at = [y - step, y + step].find(free) ?? y;
      }
      word.style.top = `${at}px`;
      taken.push({ x, y: at, w, h: half });
    }
  }
}

/** @typedef {{ x: number, y: number, w: number, h: number }} Box The centre and half sizes. */

/** Whether the line from `p` to `q` goes through a card. @param {{ x: number, y: number }} p @param {{ x: number, y: number }} q @param {Box} box */
function crosses(p, q, box) {
  const steps = Math.ceil(Math.hypot(q.x - p.x, q.y - p.y) / 3);
  for (let i = 0; i <= steps; i++) {
    const [x, y] = [p.x + ((q.x - p.x) * i) / steps, p.y + ((q.y - p.y) * i) / steps];
    if (Math.abs(x - box.x) < box.w + 2 && Math.abs(y - box.y) < box.h + 2) return true;
  }
  return false;
}

/** Where the line from the middle of `a` to the middle of `b` leaves `a`. @param {Box} a @param {Box} b @param {number} gap */
function border(a, b, gap) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const t = Math.min(
    dx === 0 ? Infinity : (a.w + gap) / Math.abs(dx),
    dy === 0 ? Infinity : (a.h + gap) / Math.abs(dy),
  );
  return { x: a.x + dx * t, y: a.y + dy * t };
}

/** @param {string} name @param {Record<string, string | number>} attributes @param {...SVGElement} children */
function svg(name, attributes, ...children) {
  const el = document.createElementNS(SVG, name);
  for (const [k, v] of Object.entries(attributes)) el.setAttribute(k, String(v));
  el.append(...children);
  return el;
}

/** @param {string} kind */
const marker = (kind) =>
  svg(
    'marker',
    {
      id: `arrow-${kind}`,
      class: kind,
      viewBox: '0 0 8 8',
      refX: 7,
      refY: 4,
      markerWidth: 8,
      markerHeight: 8,
      markerUnits: 'userSpaceOnUse',
      orient: 'auto',
    },
    svg('path', { d: 'M0 0 8 4 0 8z' }),
  );

/** A duration token in milliseconds: 0 when motion is reduced. @param {string} token */
export function duration(token) {
  const text = getComputedStyle(document.documentElement).getPropertyValue(token).trim();
  const value = Number.parseFloat(text) || 0;
  return text.endsWith('ms') ? value : value * 1000;
}
