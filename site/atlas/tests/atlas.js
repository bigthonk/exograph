'use strict';

const { nodes, edges, events } = kestrel;
const byId = id => document.getElementById(id);
const world = byId('world');
const viewport = byId('viewport');
const steps = [...byId('steps').children];
const play = byId('play');
const motion = matchMedia('(prefers-reduced-motion: reduce)');
const overview = {
  meeting: [16, 8], thu: [34, 26], alice: [15, 44], fri: [34, 63], update: [16, 82],
  project: [51, 44], scout: [78, 12], review: [84, 44], check: [78, 79],
};
// Frame the smaller clusters before the second date joins the graph.
const layouts = {
  plan: { ...overview, alice: [21, 69], meeting: [25, 15], thu: [45, 42], project: [79, 53] },
  growth: { ...overview, alice: [21, 78], meeting: [21, 12], thu: [17, 44] },
  correction: overview,
};
const points = {};
const labels = {};
let step = events.length - 1;
let selected = null;
let origin;
let timer;
let frame;
let positions = overview;
let zoom = 1;

for (const { id, label, kind } of nodes) {
  const point = document.createElement('button');
  point.className = 'node';
  point.dataset.kind = kind;
  const text = document.createElement('span');
  text.textContent = label;
  point.append(text);
  point.onclick = () => focusPoint(id);
  world.append(point);
  labels[id] = label;
  points[id] = point;
}
const paths = edges.map(edge => {
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.dataset.kind = edge.kind;
  world.querySelector('svg').append(path);
  return path;
});

// Like the portable Atlas SelectionGraph, move from the current positions to a
// central point with its direct neighbours on either side. Keep the same DOM
// buttons for touch, focus and keyboard access throughout the flight.
function layout(neighbours) {
  const stage = layouts[events[step].kind];
  if (!selected) return stage;
  const target = { ...stage, [selected]: [50, 45] };
  const slots = [[23, 21], [77, 68], [77, 21], [23, 68]];
  neighbours.forEach((id, i) => { target[id] = slots[i]; });
  // Leave the centre clear of the project's faint ring and incoming paths.
  if (selected !== 'project' && !neighbours.includes('project')) target.project = [50, 10];
  return target;
}

function draw(at) {
  positions = at;
  for (const { id } of nodes) {
    points[id].style.left = at[id][0] + '%';
    points[id].style.top = at[id][1] + '%';
  }
  edges.forEach(({ source, target }, i) => {
    const [x, y] = at[source];
    const [u, v] = at[target];
    const cx = (x + u) / 2 + (v - y) * .14;
    const cy = (y + v) / 2 - (u - x) * .14;
    paths[i].setAttribute('d', `M${x} ${y} Q${cx} ${cy} ${u} ${v}`);
  });
}

function travel(target) {
  cancelAnimationFrame(frame);
  if (motion.matches || target === positions) return draw(target);
  const start = performance.now();
  const from = positions;
  function tick(now) {
    const t = Math.max(0, (now - start) / 440);
    if (t >= 1 || motion.matches) return draw(target);
    const progress = t * t * (3 - 2 * t);
    const at = {};
    for (const { id } of nodes) {
      at[id] = from[id].map((value, i) => value + progress * (target[id][i] - value));
    }
    draw(at);
    frame = requestAnimationFrame(tick);
  }
  frame = requestAnimationFrame(tick);
}

function describe(relations) {
  const event = events[step];
  const first = events.find(e => e.nodeIds.includes(selected));
  const corrected = event.kind === 'correction';
  let record = sources[first?.id ?? event.id];
  if (selected === 'check') record = sources.check;
  if (corrected && (selected === 'project' || selected === 'alice')) record = sources[event.id];
  const node = nodes.find(n => n.id === selected);
  byId('kind').textContent = node ? node.kind : `0${step + 1} / 0${events.length} · ${event.kind}`;
  byId('title').textContent = node ? node.label : record.title;
  let summary = record.summary;
  if (corrected && selected === 'thu') summary = 'Replaced by Alice’s Friday update.';
  if (corrected && selected === 'meeting') {
    summary = 'Alice set the date here. Her Friday update replaced the Thursday decision.';
  }
  byId('summary').textContent = summary;
  byId('excerpt').textContent = '“' + record.excerpt + '”';
  byId('source').textContent = record.source;
  byId('relations').replaceChildren(...relations.map(({ source, target, kind }) => {
    const li = document.createElement('li');
    const verb = corrected && source === 'thu' && target === 'project' ? 'was the date for' : kind;
    li.textContent = `${labels[source]} ${verb} ${labels[target]}`;
    return li;
  }));
}

function render() {
  const visible = new Set(events.slice(0, step + 1).flatMap(e => e.nodeIds));
  const relations = [];
  let count = 0;
  edges.forEach((edge, i) => {
    const { source, target } = edge;
    const shown = visible.has(source) && visible.has(target);
    const related = source === selected || target === selected;
    paths[i].style.display = shown ? '' : 'none';
    paths[i].classList.toggle('faint', !!selected && !related);
    if (shown) count++;
    if (shown && related) relations.push(edge);
  });
  const neighbours = relations.map(e => e.source === selected ? e.target : e.source);
  for (const { id } of nodes) {
    const point = points[id];
    point.classList.toggle('new', point.hidden && visible.has(id));
    point.hidden = !visible.has(id);
    point.inert = !!selected && id !== selected && !neighbours.includes(id);
    point.setAttribute('aria-pressed', String(id === selected));
    point.classList.toggle('current', !selected && id === (visible.has('fri') ? 'fri' : 'thu'));
  }
  points.thu.classList.toggle('old', visible.has('fri'));
  byId('counts').textContent = `${visible.size} nodes · ${count} links`;
  byId('counts').hidden = !!selected;
  byId('back').hidden = !selected;
  steps.forEach((button, i) => button.setAttribute('aria-current', i === step ? 'step' : 'false'));
  describe(relations);
  travel(layout(neighbours));
}

// Same 1.25 zoom step as ui/src/atlas/camera.ts. Native scrolling pans the
// enlarged map. Preserve the viewport centre on each step.
function scale(value) {
  if (value < 1 || value > 1.25 ** 4) return;
  const ratio = value / zoom;
  const left = (viewport.scrollLeft + viewport.clientWidth / 2) * ratio - viewport.clientWidth / 2;
  const top = (viewport.scrollTop + viewport.clientHeight / 2) * ratio - viewport.clientHeight / 2;
  zoom = value;
  world.style.width = world.style.height = zoom * 100 + '%';
  viewport.scrollTo(left, top);
  byId('fit').textContent = Math.round(zoom * 100) + '%';
  byId('fit').setAttribute('aria-label', byId('fit').textContent + ' · Fit atlas');
  byId('out').setAttribute('aria-disabled', String(zoom === 1));
  byId('in').setAttribute('aria-disabled', String(zoom === 1.25 ** 4));
}

function focusPoint(id) {
  if (selected === id) return back();
  pause();
  if (!selected) origin = { id, zoom, left: viewport.scrollLeft, top: viewport.scrollTop };
  selected = id;
  scale(1);
  render();
  points[id].focus({ preventScroll: true });
}

function restoreView() {
  selected = null;
  render();
  scale(origin.zoom);
  viewport.scrollTo(origin.left, origin.top);
}

function back() {
  restoreView();
  points[origin.id].focus({ preventScroll: true });
}

function pause() {
  clearTimeout(timer);
  timer = null;
  play.classList.remove('playing');
  play.textContent = step === events.length - 1 ? 'Replay' : 'Resume';
}

function seek(index) {
  step = index;
  selected = null;
  pause();
  scale(1);
  render();
}

function advance() {
  if (step === events.length - 1) return pause();
  play.textContent = 'Pause';
  play.classList.add('playing');
  timer = setTimeout(() => {
    step++;
    render();
    advance();
  }, 5000);
}

play.onclick = () => {
  if (timer) return pause();
  if (step === events.length - 1) seek(0);
  else if (selected) restoreView();
  advance();
};
steps.forEach((button, i) => { button.onclick = () => seek(i); });
byId('back').onclick = back;
byId('in').onclick = () => scale(zoom * 1.25);
byId('out').onclick = () => scale(zoom / 1.25);
byId('fit').onclick = () => scale(1);
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && selected) back();
});

seek(step);
byId('fallback').hidden = true;
byId('atlas').hidden = false;
